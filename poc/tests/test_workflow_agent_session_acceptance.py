"""Resume an actual interactive Direct worker using a signed thread reply."""
import base64
import json
import time

import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

from backend.dependencies import get_config_manager, get_workflow_engine
from backend.runtime_wiring import configure_runtime
from backend.workflow_session_worker import consume
from events import EventBus, EventService
from poc.tests.test_channel_ingress_api import slack_headers
from poc.tests.test_direct_trace_acceptance import LoopbackDirectRuntime, listen_on_loopback, sse
from poc.tests.test_generic_governance_api import auth, baseline
from poc.tests.test_workflow_agent_sessions import ACTOR, GITHUB_SOURCE, _github_comment, _link_github, _link_slack, _reply
from storage.runtime_settings import OrganizationRuntimeSettings
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager


REPLY = 'Use the revised verification notes.'
FIRST = 'The initial notes are ready.'
FINAL = 'The revised notes are ready.'


def _wait_until(engine, predicate):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        consume(engine)
        if value := predicate():
            return value
        time.sleep(0.1)
    pytest.fail('The interactive workflow did not settle.')


@pytest.mark.parametrize('provider', ['slack', 'github'])
def test_signed_thread_resumes_real_worker_and_restores_its_dag(baseline, monkeypatch, tmp_path, provider):
    db, client = baseline
    if provider == 'slack':
        path, binding = _link_slack(baseline)

        def deliver(number, message):
            body = _reply(number, message)
            return client.post(path, content=body, headers=slack_headers(body))
    else:
        _link_github(baseline, monkeypatch)
        binding = GITHUB_SOURCE

        def deliver(number, message):
            return _github_comment(client, number, message)

    monkeypatch.setenv('PLATFORM_WORKFLOW_AGENT_SESSIONS', '1')
    monkeypatch.setenv('PLATFORM_DISABLED_CAPABILITIES', 'scheduler-worker,intelligence,notifications')
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b't' * 32).decode())
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'true')
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    OrganizationRuntimeSettings(db, 'atlas').save(
        {'runtime_provider': 'direct_anthropic'}, {'direct_anthropic': 'interactive-fixture'}, ACTOR,
    )
    agent = db.get_agent('atlas_engineering')
    agent.runtime_provider, agent.model = 'direct_anthropic', 'claude-sonnet-4-6'
    db.save_agent(agent)
    requests = []

    @client.app.post('/fixture-provider/v1/messages')
    async def model(request: Request):
        payload = await request.json()
        assert request.headers['x-api-key'] == 'interactive-fixture'
        assert not payload.get('tools')
        requests.append(payload['messages'])
        ordinal = len(requests)
        assert ordinal in (1, 2)
        return StreamingResponse(iter([
            sse('message_start', message={'role': 'assistant', 'id': f'msg_{ordinal}', 'content': [],
                                          'usage': {'input_tokens': 4, 'output_tokens': 0}}),
            sse('content_block_start', index=0, content_block={'type': 'text', 'text': FIRST if ordinal == 1 else FINAL}),
            sse('content_block_stop', index=0),
            sse('message_delta', delta={'stop_reason': 'end_turn'}, usage={'output_tokens': 3}),
            sse('message_stop'),
        ]), media_type='text/event-stream')

    definition = {'steps': [
        {'key': 'interactive', 'type': 'agent.session', 'agent_id': agent.id,
         'prompt_template': 'Prepare verification notes.', 'timeout_seconds': 20, 'params': {'session': binding}},
        {'key': 'after', 'agent_id': agent.id, 'depends_on': ['interactive'], 'condition': 'false'},
    ]}
    workflow = db.create_workflow(id='session-acceptance', name='Interactive acceptance', organization_id='atlas',
        department_id='atlas_engineering', is_active=True, definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    with listen_on_loopback(client.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, client.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
        engine = WorkflowEngine(db, runtime_adapter=runtime, sandbox_manager=sandbox)
        client.app.dependency_overrides[get_workflow_engine] = lambda: engine
        try:
            started = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', json={}, headers=auth())
            assert started.status_code == 200, started.text
            execution = started.json()
            assert execution['status'] == 'WAITING_INPUT', execution
            detail_path = f"/api/v1/workflows/executions/{execution['id']}"
            step, = client.get(detail_path, headers=auth()).json()['step_runs']
            task = db.get_task_run(step['task_run_id'])
            assert task.session_id.startswith('api_') and task.result == FIRST
            if provider == 'github':
                # GitHub timestamps have one-second precision. The reply must be newer than the binding.
                with db._get_connection() as connection:
                    opened = connection.execute('SELECT opened_at FROM workflow_agent_sessions WHERE task_id=?',
                                                (task.run_id,)).fetchone()['opened_at']
                time.sleep(max(0, opened + 1.05 - time.time()))

            accepted = deliver(200, REPLY)
            assert accepted.status_code == 202, accepted.text
            assert deliver(200, REPLY).status_code == 200

            def settled_reply():
                resumed = db.get_task_run(task.run_id)
                if resumed.result == FINAL:
                    with db._get_connection() as connection:
                        row = connection.execute('SELECT state FROM workflow_agent_sessions WHERE task_id=?',
                                                 (task.run_id,)).fetchone()
                    if row['state'] == 'WAITING':
                        return resumed

            resumed = _wait_until(engine, settled_reply)
            assert resumed.session_id == task.session_id
            done = deliver(201, '/done')
            assert done.status_code == 202, done.text
            _wait_until(engine, lambda: db.get_workflow_execution(execution['id']).status == 'COMPLETED')
            final = client.get(detail_path, headers=auth()).json()
        finally:
            runtime.shutdown()

    steps = {row['step_key']: row for row in final['step_runs']}
    assert steps['interactive']['output_data'] == FINAL and steps['interactive']['task_run_id'] == task.run_id
    assert steps['after']['status'] == 'SKIPPED'
    assert len(requests) == 2 and FIRST in str(requests[1][1]) and REPLY in requests[1][-1]['content']
