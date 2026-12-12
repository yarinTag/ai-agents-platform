"""Resume a paused Direct task through Chat and verify the worker's process lease."""
import asyncio
import time
from threading import Event

import httpx
import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, listen_on_loopback, sse, tool_request,
)
from runtime.file_lock import LeaseBusyError, file_lease
from runtime.models import TaskStatus


QUESTION = 'Which environment should I use?'
ANSWER = 'Use the isolated staging environment.'
RESULT = 'Staging selected.'


def _model(app, requested, release):
    transcript = []

    @app.post('/fixture-provider/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        assert {tool['name'] for tool in body['tools']} == {'AskUserQuestion'}
        transcript.append(body['messages'])
        turn = len(transcript)
        assert turn in (1, 2)
        requested[turn - 1].set()

        async def respond():
            yield sse('message_start', message={'role': 'assistant', 'id': f'msg_{turn}', 'content': [],
                                              'usage': {'input_tokens': 3, 'output_tokens': 0}})
            assert await asyncio.to_thread(release[turn - 1].wait, 20)
            if turn == 1:
                for frame in tool_request(0, 'AskUserQuestion', {'question': QUESTION}):
                    yield frame
            else:
                yield sse('content_block_start', index=0, content_block={'type': 'text', 'text': RESULT})
                yield sse('content_block_stop', index=0)
            yield sse('message_delta', delta={'stop_reason': 'tool_use' if turn == 1 else 'end_turn'},
                      usage={'output_tokens': 2})
            yield sse('message_stop')

        return StreamingResponse(respond(), media_type='text/event-stream')

    return transcript


def _wait_for_run(db, task_id, target):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        run = db.get_task_run(task_id)
        assert run.status not in (TaskStatus.FAILED, TaskStatus.CANCELLED), run.error
        if run.status == target and db.has_chat_message_for_task(run.agent_id, task_id, 'ASSISTANT', content=run.result):
            return run
        time.sleep(0.05)
    raise AssertionError(f'Task {task_id} did not reach {target} with a saved chat response.')


def test_chat_resume_preserves_transcript_and_owning_conversation(access_lab, monkeypatch):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    agent.allowed_tools = ['AskUserQuestion']
    db.save_agent(agent)
    requested, release = [Event(), Event()], [Event(), Event()]
    transcript = _model(api.app, requested, release)
    route = f'/api/v1/chat/{agent.id}'
    auth = headers(operator, department=agent.department_id)

    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        config = api.app.dependency_overrides[get_config_manager]()
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, headers=auth, timeout=12, trust_env=False) as client:
                owning = client.post(route + '/sessions', json={'title': 'Original'})
                assert owning.status_code == 200, owning.text
                conversation_id = owning.json()['session']['id']
                initial = client.post(route + '/messages', json={'conversation_id': conversation_id,
                                                                'content': 'Prepare a release.'})
                assert initial.status_code == 200, initial.text
                task_id = initial.json()['task_id']
                assert requested[0].wait(12)
                created = client.post(route + '/sessions', json={'title': 'Other conversation'})
                assert created.status_code == 200, created.text
                other = created.json()['session']
                release[0].set()
                paused = _wait_for_run(db, task_id, TaskStatus.WAITING_INPUT)
                assert QUESTION in paused.result and paused.session_id.startswith('api_')
                unrelated = db.get_conversation(other['id'])
                assert unrelated['claude_session_id'] == other['claude_session_id']
                assert unrelated['runtime_session_id'] == other['runtime_session_id']
                assert db.get_chat_history(agent.id, conversation_id=other['id']) == []

                resumed = client.post(route + '/messages', json={'conversation_id': conversation_id, 'content': ANSWER})
                assert resumed.status_code == 200, resumed.text
                assert resumed.json()['task_id'] == task_id
                assert requested[1].wait(12)
                lock_path, = db.db_path.parent.glob(f'runtime_sessions/*/{paused.session_id}.lock')
                with pytest.raises(LeaseBusyError), file_lease(lock_path):
                    pytest.fail('A second process acquired the active resumed session.')
                release[1].set()
                completed = _wait_for_run(db, task_id, TaskStatus.COMPLETED)
                assert completed.result == RESULT and completed.session_id == paused.session_id
                assert db.get_conversation(conversation_id)['runtime_session_id'] == completed.session_id
                own_history = db.get_chat_history(agent.id, conversation_id=conversation_id)
                assert [entry['content'] for entry in own_history if entry['sender_type'] == 'ASSISTANT'] == [
                    paused.result, RESULT,
                ]
        finally:
            for gate in release:
                gate.set()
            runtime.shutdown()

    replay = transcript[1]
    assert replay[0] == transcript[0][0]
    assert any(block.get('input') == {'question': QUESTION}
               for message in replay if message['role'] == 'assistant'
               for block in message['content'])
    assert ANSWER in replay[-1]['content']
