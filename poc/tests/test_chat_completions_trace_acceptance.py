"""Verify Chat Completions SSE through the worker, workflow and scoped APIs."""
import asyncio
import json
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
    LoopbackDirectRuntime, configure_direct_provider, frames, listen_on_loopback, start_workflow, through,
)
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace
from storage.runtime_settings import OrganizationRuntimeSettings


@pytest.mark.parametrize('interrupted', [False, True], ids=['complete', 'interrupted'])
def test_chat_completions_replays_and_keeps_incomplete_usage_unknown(access_lab, monkeypatch, interrupted):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    monkeypatch.setenv('PLATFORM_STREAM_CHAT_COMPLETIONS', 'true')
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', '{"direct_openai":{"gpt-4o":{"input":2,"output":3}}}')
    OrganizationRuntimeSettings(db, 'atlas').save({'runtime_provider': 'direct_openai'},
                                                 {'direct_openai': 'isolated-openai-fixture'}, operator.id)
    agent.runtime_provider, agent.model, agent.allowed_tools = 'direct_openai', 'gpt-4o', ['Read']
    db.save_agent(agent)
    workspace = tenant_workspace('atlas', agent.department_id, create=True)
    (workspace / 'notes.txt').write_text('exact read result\n', encoding='utf-8')
    resume = Event()
    reasoning_resume = Event()
    calls = []

    @api.app.post('/fixture-provider/v1/chat/completions')
    async def completions(request: Request):
        body = await request.json()
        assert request.headers['authorization'] == 'Bearer isolated-openai-fixture'
        assert body['model'] == 'gpt-4o' and body['stream'] is True
        assert body['stream_options'] == {'include_usage': True}
        assert [tool['function']['name'] for tool in body['tools']] == ['Read']
        ordinal = len(calls)
        calls.append(body['messages'])

        def frame(delta=None, reason=None, *, usage=None):
            choices = [] if usage else [{'index': 0, 'delta': delta, 'finish_reason': reason}]
            return 'data: ' + json.dumps({'id': f'completion-{ordinal}', 'choices': choices, 'usage': usage}) + '\n\n'

        async def respond():
            if ordinal == 0:
                yield frame({'role': 'assistant', 'content': 'I will read the notes.\n'})
                assert await asyncio.to_thread(resume.wait, 15)
                yield frame({'reasoning_content': 'Checking the owned workspace.\n'})
                assert await asyncio.to_thread(reasoning_resume.wait, 15)
                yield frame({'reasoning_content': 'Confirmed.'})
                yield frame({'tool_calls': [{'index': 0, 'id': 'read-notes', 'type': 'function',
                                             'function': {'name': 'Read', 'arguments': '{"file_path":'}}]})
                yield frame({'tool_calls': [{'index': 0, 'function': {'arguments': '"notes.txt"}'}}]})
                yield frame({}, 'tool_calls')
            else:
                assert ordinal == 1 and body['messages'][-1]['tool_call_id'] == 'read-notes'
                assert body['messages'][-1]['content'] == 'exact read result\n'
                if interrupted:
                    yield frame({'tool_calls': [{'index': 0, 'id': 'read-again', 'type': 'function',
                                                 'function': {'name': 'Read', 'arguments': '{"file_path":"notes.txt"}'}}]},
                                'tool_calls')
                    return
                yield frame({'content': 'Notes checked.'}, 'stop')
            yield frame(usage={'prompt_tokens': 12, 'completion_tokens': 5})
            yield 'data: [DONE]\n\n'

        return StreamingResponse(respond(), media_type='text/event-stream')

    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1', 'direct_openai')
        config = api.app.dependency_overrides[get_config_manager]()
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, timeout=12, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                execution, _, task_id = start_workflow(client, db, runtime, api.app, agent, auth)
                path = f'/api/v1/tasks/{task_id}/events'
                with client.stream('GET', path, headers=auth) as stream:
                    first = through(frames(stream), lambda frame: frame[2].get('type') == 'assistant_preview')
                assert first[-1][2]['text'] == 'I will read the notes.\n'
                resume.set()
                with client.stream('GET', path, headers={**auth, 'Last-Event-ID': first[-1][0]}) as stream:
                    reader = frames(stream)
                    replay = through(reader, lambda frame: frame[2].get('type') == 'reasoning_summary'
                                     and frame[2].get('status') == 'streaming')
                    time.sleep(0.03)
                    reasoning_resume.set()
                    replay += list(reader)
                assert replay[-1][1] == 'close'
                thinking = [frame[2] for frame in replay if frame[2].get('type') == 'reasoning_summary'
                            and frame[2].get('content', '').startswith('Checking the owned workspace.\n')]
                assert [event['status'] for event in thinking] == ['streaming', 'available']
                assert thinking[0]['preview_id'] == thinking[1]['preview_id']
                assert 'duration_ms' not in thinking[0]
                assert thinking[1]['content'] == 'Checking the owned workspace.\nConfirmed.'
                assert thinking[1]['duration_source'] == 'observed_deltas'
                assert thinking[1]['duration_ms'] >= 20
                reads = [frame[2] for frame in replay if frame[2].get('type') == 'tool_finished']
                assert [(call['name'], call['output_preview']) for call in reads] == [('Read', 'exact read result\n')]
                assert sum(frame[2].get('type') == 'tool_started' for frame in replay) == 1
                assert len(calls) == 2
                run = db.get_task_run(task_id)
                with client.stream('GET', execution + '/stream', headers=auth) as stream:
                    through(frames(stream), lambda frame: frame[2].get('active') is False)
                detail = client.get(execution, headers=auth).json()
                step, = detail['step_runs']
                history = client.get('/api/v1/workflows/executions', headers=auth,
                                     params={'workflow_id': detail['workflow_id']})
                assert history.status_code == 200, history.text
                listing = next(item for item in history.json() if item['id'] == detail['id'])
                for costs in (detail['cost_summary'], step['cost_summary'], listing['cost_summary']):
                    assert costs['complete'] is not interrupted
                    assert costs['known_cost_usd'] == pytest.approx(0.000039 if interrupted else 0.000078)
                    assert costs['cost_usd'] == (None if interrupted else pytest.approx(0.000078))
                if interrupted:
                    assert run.status == TaskStatus.FAILED and detail['status'] == 'FAILED'
                    assert (run.input_tokens, run.output_tokens) == (12, 5)
                else:
                    assert run.status == TaskStatus.COMPLETED and run.result == 'Notes checked.'
                    assert (run.input_tokens, run.output_tokens) == (24, 10)
        finally:
            resume.set()
            reasoning_resume.set()
            runtime.shutdown()
