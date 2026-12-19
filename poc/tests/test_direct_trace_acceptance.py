"""Accept task trace recovery over sockets with a scripted local model endpoint."""
import asyncio
import base64
import json
import socket
import time
from contextlib import contextmanager
from threading import Event, Thread

import httpx
import pytest
import uvicorn
from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend.dependencies import get_config_manager, get_optional_runtime_adapter, get_runtime_adapter, get_workflow_engine
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from runtime.direct_config import ANTHROPIC_SONNET
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace
from runtime_adapter import ClaudeCodeRuntimeAdapter
from storage.runtime_settings import OrganizationRuntimeSettings
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager
from poc.tests.test_access_policy import access_lab, headers


@contextmanager
def listen_on_loopback(app, *, tls=None, lifespan='off'):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        scheme = 'https' if tls else 'http'
        endpoint = f'{scheme}://127.0.0.1:{listener.getsockname()[1]}'
        options = {'ssl_certfile': tls[0], 'ssl_keyfile': tls[1]} if tls else {}
        server = uvicorn.Server(uvicorn.Config(app, lifespan=lifespan, log_level='error', ws='none',
                                              timeout_graceful_shutdown=3, **options))
        worker = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started, 'The disposable loopback API never started.'
            yield endpoint
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            assert not worker.is_alive()


class LoopbackDirectRuntime(ClaudeCodeRuntimeAdapter):
    """Keep normal worker arguments and credentials, replace only this test's destination."""
    def __init__(self, endpoint, provider='direct_anthropic'):
        super().__init__()
        self.endpoint = endpoint
        self.provider = provider

    def _build_claude_command(self, *args, **kwargs):
        command = super()._build_claude_command(*args, **kwargs)
        assert command[1:3] == ['-m', 'runtime.direct_worker']
        source = (
            'from runtime.direct_config import DIRECT_PROVIDERS\n'
            f'name, key, _ = DIRECT_PROVIDERS[{self.provider!r}]\n'
            f'DIRECT_PROVIDERS[{self.provider!r}] = (name, key, {self.endpoint!r})\n'
            'from runtime.direct_worker import main\n'
            'main()\n'
        )
        return [command[0], '-c', source, *command[3:]]


def sse(event_type, **payload):
    return f'event: {event_type}\ndata: {json.dumps(dict(type=event_type, **payload), ensure_ascii=False)}\n\n'


def tool_request(index, name, arguments):
    yield sse('content_block_start', index=index,
              content_block=dict(type='tool_use', id=f'tool_{name.lower()}', name=name, input={}))
    yield sse('content_block_delta', index=index,
              delta=dict(type='input_json_delta', partial_json=json.dumps(arguments)))
    yield sse('content_block_stop', index=index)


def register_provider(app, gates, prompts, reasoning_gate, *, after_replay=None, final_text='הקובץ עודכן.'):
    @app.post('/fixture-provider/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        assert request.headers.get('x-api-key') == 'isolated-provider-fixture'
        assert body['stream'] is True
        assert body['model'] == ANTHROPIC_SONNET
        assert body['thinking'] == {'type': 'adaptive', 'display': 'summarized'}
        assert {tool['name'] for tool in body['tools']} == {'Read', 'Edit'}
        ordinal = len(prompts)
        if ordinal == 3 and after_replay is not None:
            return after_replay(body['messages'])
        assert ordinal < 3
        prompts.append(body['messages'])

        async def respond():
            yield sse('message_start', message=dict(role='assistant', id=f'msg_{ordinal}', content=[],
                                                   usage=dict(input_tokens=10, output_tokens=1)))
            if ordinal == 0:
                yield sse('content_block_start', index=0, content_block=dict(type='text', text=''))
                yield sse('content_block_delta', index=0, delta=dict(type='text_delta', text='קורא את הקובץ.\n'))
                yield sse('content_block_stop', index=0)
            assert await asyncio.to_thread(gates[ordinal].wait, 20)
            if ordinal == 0:
                yield sse('content_block_start', index=1, content_block=dict(type='thinking', thinking=''))
                yield sse('content_block_delta', index=1, delta=dict(type='thinking_delta', thinking='בודק את הקובץ\n'))
                assert await asyncio.to_thread(reasoning_gate.wait, 20)
                yield sse('content_block_delta', index=1, delta=dict(type='signature_delta', signature='fixture-private-signature'))
                yield sse('content_block_stop', index=1)
                for frame in tool_request(2, 'Read', {'file_path': 'notes.txt'}):
                    yield frame
            elif ordinal == 1:
                for frame in tool_request(0, 'Edit', {'file_path': 'notes.txt', 'old_string': 'לפני', 'new_string': 'אחרי'}):
                    yield frame
            else:
                yield sse('content_block_start', index=0, content_block=dict(type='text', text=''))
                yield sse('content_block_delta', index=0, delta=dict(type='text_delta', text=final_text))
                yield sse('content_block_stop', index=0)
            yield sse('message_delta', delta=dict(stop_reason='tool_use' if ordinal < 2 else 'end_turn'),
                      usage=dict(output_tokens=5))
            yield sse('message_stop')

        return StreamingResponse(respond(), media_type='text/event-stream')


def frames(response):
    fields = {}
    for line in response.iter_lines():
        if not line and fields:
            yield fields.get('id'), fields['event'], json.loads(fields['data'])
            fields = {}
        elif ': ' in line:
            key, value = line.split(': ', 1)
            fields[key] = value


def through(iterator, predicate):
    captured = []
    for frame in iterator:
        captured.append(frame)
        if predicate(frame):
            return captured
    raise AssertionError(f'Stream closed before the expected event: {captured!r}')


def configure_workflow_engine(db, runtime, app):
    sandbox = SandboxManager(str(db.db_path.parent / 'workflow-sandboxes'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, runtime_adapter=runtime, sandbox_manager=sandbox)
    app.dependency_overrides[get_workflow_engine] = lambda: engine


def start_workflow(client, db, runtime, app, agent, member_headers):
    configure_workflow_engine(db, runtime, app)
    db.create_workflow(
        id='trace-acceptance', name='Trace acceptance', organization_id=agent.organization_id,
        department_id=agent.department_id, is_active=True,
        definition_json=json.dumps({'steps': [{'key': 'edit', 'name': 'Edit notes', 'agent_id': agent.id,
                                               'prompt_template': 'Read and edit notes.txt.', 'timeout_seconds': 45}]}),
    )
    response = client.post('/api/v1/workflows/trace-acceptance/execute?use_queue=false&background=true',
                           json={}, headers=member_headers)
    assert response.status_code == 200, response.text
    execution_path = f'/api/v1/workflows/executions/{response.json()["id"]}'
    with client.stream('GET', execution_path + '/stream', headers=member_headers) as stream:
        assert stream.status_code == 200
        _, _, activity = next(frames(stream))
        assert activity['active'] is True
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        detail = client.get(execution_path, headers=member_headers)
        assert detail.status_code == 200
        data = detail.json()
        assert data['status'] != 'FAILED', data
        if data['step_runs']:
            return execution_path, activity['cursor'], data['step_runs'][0]['task_run_id']
        time.sleep(0.1)
    raise AssertionError('The workflow did not publish a task-backed step.')


def configure_direct_provider(db, operator, monkeypatch):
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b't' * 32).decode())
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'true')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    OrganizationRuntimeSettings(db, operator.organization_id).save(
        {'runtime_provider': 'direct_anthropic'}, {'direct_anthropic': 'isolated-provider-fixture'}, operator.id,
    )
    agent = db.get_agent('atlas_engineering_agent')
    agent.runtime_provider = 'direct_anthropic'
    agent.model = 'claude-sonnet-4-6'
    agent.allowed_tools = ['Read', 'Edit']
    db.save_agent(agent)
    return agent


@pytest.mark.parametrize('entrypoint', ['chat', 'workflow'])
def test_direct_read_edit_replays_after_a_real_disconnect(access_lab, monkeypatch, entrypoint):
    db, api, actors = access_lab
    config = api.app.dependency_overrides[get_config_manager]()
    org, department = 'atlas', 'atlas_engineering'
    operator = actors[org, 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    monkeypatch.delenv('PLATFORM_STREAM_ANTHROPIC', raising=False)
    agent.model = 'default'
    db.save_agent(agent)
    conversation = db.create_agent_session(agent.id)
    workspace = tenant_workspace(org, department, create=True)
    document = workspace / 'notes.txt'
    suffix = 'x' * 40_000 + '\npage-only-marker\npassword=fixture-private-password\n' if entrypoint == 'workflow' else ''
    document.write_text('מצב לפני\n' + suffix, encoding='utf-8')
    gates = [Event(), Event(), Event()]
    reasoning_gate = Event()
    prompts = []
    register_provider(api.app, gates, prompts, reasoning_gate)
    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        member_headers = headers(operator, department=department)
        try:
            with httpx.Client(base_url=endpoint, timeout=12, trust_env=False) as client:
                execution_path = None
                if entrypoint == 'workflow':
                    execution_path, workflow_cursor, task_id = start_workflow(
                        client, db, runtime, api.app, agent, member_headers,
                    )
                    params = {}
                else:
                    started = client.post(f'/api/v1/chat/{agent.id}/messages', headers=member_headers,
                                          json={'content': 'Read and edit notes.txt.', 'conversation_id': conversation['id']})
                    assert started.status_code == 200, started.text
                    task_id = started.json()['task_id']
                    params = {'conversation_id': conversation['id']}
                path = f'/api/v1/tasks/{task_id}/events'
                with client.stream('GET', path, params=params, headers=member_headers) as stream:
                    assert stream.status_code == 200
                    events = frames(stream)
                    first = through(events, lambda frame: frame[2].get('type') == 'model_progress')
                    first += through(events, lambda frame: frame[2].get('type') == 'assistant_preview')
                    assert first[-1][2]['text'] == 'קורא את הקובץ.\n' and first[-1][2]['complete'] is False
                    gates[0].set()
                    first += through(events, lambda frame: frame[2].get('type') == 'reasoning_summary'
                                     and frame[2].get('status') == 'streaming')
                    assert first[-1][2]['content'] == 'בודק את הקובץ\n'
                    preview_id = first[-1][2]['preview_id']
                    assert 'duration_ms' not in first[-1][2]
                    assert db.get_task_run(task_id).status == TaskStatus.RUNNING
                    time.sleep(0.03)
                    reasoning_gate.set()
                    first += through(events, lambda frame: frame[2].get('type') == 'tool_finished')
                cursor, _, read = first[-1]
                assert read['name'] == 'Read' and read['output_preview'].startswith('מצב לפני\n')
                assert document.read_text(encoding='utf-8') == 'מצב לפני\n' + suffix
                assert (read.get('output_available') is True) == bool(suffix)
                assert 'page-only-marker' not in str(first) and '_tool_output_snapshot' not in str(first)
                if execution_path:
                    step = client.get(execution_path, headers=member_headers).json()['step_runs'][0]
                    route = f"{execution_path}/steps/{step['id']}/tool-output/{read['tool_call_id']}"
                    output = []
                    page = 0
                    while page is not None:
                        reply = client.get(route, params={'page': page}, headers=member_headers)
                        assert reply.status_code == 200 and reply.headers['cache-control'] == 'no-store'
                        chunk = reply.json()
                        assert chunk['page'] == page and len(chunk['text']) <= 8192 and not chunk['truncated']
                        output.append(chunk['text'])
                        page = chunk['next_page']
                    assert ''.join(output) == 'מצב לפני\n' + suffix.replace('fixture-private-password', '[REDACTED]')
                    assert client.get(route, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404
                    assert client.get(route.replace(step['id'], 'other-step'), headers=member_headers).status_code == 404
                    assert client.get(route, params={'page': len(output)}, headers=member_headers).status_code == 404
                assert db.get_task_run(task_id).status == TaskStatus.RUNNING
                final_reasoning, = [frame[2] for frame in first if frame[2].get('status') == 'available'
                                    and frame[2].get('preview_id') == preview_id]
                assert final_reasoning['duration_source'] == 'observed_blocks'
                assert final_reasoning['duration_ms'] >= 20
                assert 'fixture-private-signature' not in str(first)

                with client.stream('GET', path, params=params,
                                   headers={**member_headers, 'Last-Event-ID': cursor}) as stream:
                    assert stream.status_code == 200
                    events = frames(stream)
                    gates[1].set()
                    replayed = through(events, lambda frame: frame[2].get('type') == 'tool_finished')
                    _, _, edit = replayed[-1]
                    assert edit['name'] == 'Edit'
                    assert '-מצב לפני' in edit['diff']['patch'] and '+מצב אחרי' in edit['diff']['patch']
                    assert document.read_text(encoding='utf-8') == 'מצב אחרי\n' + suffix
                    assert db.get_task_run(task_id).status == TaskStatus.RUNNING
                    if execution_path:
                        with client.stream('GET', execution_path + '/stream',
                                           headers={**member_headers, 'Last-Event-ID': workflow_cursor}) as activity_stream:
                            _, _, snapshot = next(frames(activity_stream))
                        assert snapshot['active'] is True and snapshot['cursor'] != workflow_cursor
                        workflow_cursor = snapshot['cursor']
                        live_step = client.get(execution_path, headers=member_headers).json()['step_runs'][0]
                        assert live_step['status'] == 'RUNNING'
                        assert any(event.get('diff') == edit['diff'] for event in live_step['events'])
                    gates[2].set()
                    replayed += list(events)
                assert replayed[-1][1] == 'close'
                reconnect_positions = [int(frame[0].split(':', 1)[0]) for frame in replayed if frame[0]]
                assert reconnect_positions == list(range(int(cursor.split(':', 1)[0]) + 1,
                                                         reconnect_positions[-1] + 1))
                assert [frame[2]['name'] for frame in replayed if frame[2].get('type') == 'tool_finished'] == ['Edit']
                assert not any('fixture-private-signature' in str(frame) for frame in replayed)
                assert db.get_task_run(task_id).result == 'הקובץ עודכן.'
                assert db.get_task_run(task_id).status == TaskStatus.COMPLETED
                with db._get_connection() as conn:
                    charges = conn.execute('SELECT * FROM hosted_model_requests WHERE task_id=?', (task_id,)).fetchall()
                assert len(charges) == 3 and all(row['state'] == 'SETTLED' for row in charges)
                assert all(row['charged_micros'] > 0 and row['reserved_micros'] >= row['charged_micros'] for row in charges)
                assert all(row['execution_id'] == (execution_path.rsplit('/', 1)[-1] if execution_path else 'direct_personal:' + task_id) for row in charges)
                model_read = prompts[1][-1]['content'][0]['content']
                assert model_read == ('מצב לפני\n' + suffix)[:30_000]
                assert prompts[2][-1]['content'][0]['content'] == 'File edited.'
                if execution_path:
                    with client.stream('GET', execution_path + '/stream',
                                       headers={**member_headers, 'Last-Event-ID': workflow_cursor}) as stream:
                        assert stream.status_code == 200
                        terminal = through(frames(stream), lambda frame: frame[2].get('active') is False)[-1][2]
                    assert terminal['cursor'] != workflow_cursor
                    detail = client.get(execution_path, headers=member_headers).json()
                    assert detail['status'] == 'COMPLETED', detail
                    step = detail['step_runs'][0]
                    assert step['status'] == 'COMPLETED'
                    assert step['task_run_id'] == task_id and step['output_data'] == 'הקובץ עודכן.'
                    assert [event['name'] for event in step['events'] if event['type'] == 'tool_finished'] == ['Read', 'Edit']
                    saved_reasoning, = [event for event in step['events'] if event.get('preview_id') == preview_id
                                        and event.get('status') == 'available']
                    assert saved_reasoning['duration_ms'] == final_reasoning['duration_ms']
                    assert saved_reasoning['duration_source'] == final_reasoning['duration_source']
                assert db.get_department_monthly_spend(department) == pytest.approx(
                    sum(row['charged_micros'] for row in charges) / 1_000_000, abs=1e-6)
        finally:
            reasoning_gate.set()
            for gate in gates:
                gate.set()
            runtime.shutdown()


def test_workflow_retries_a_rejected_first_request_and_skips_optional_dependents(access_lab, monkeypatch):
    from collections import Counter
    from storage.workflow_online_evaluations import candidates
    from workflows.evaluator import evidence
    from workflows.parser import WorkflowParser, validate_workflow_definition

    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    config = api.app.dependency_overrides[get_config_manager]()
    counts = Counter()
    judged = []
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', '{}')
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    steps = [
        {'key': 'retry', 'prompt_template': 'Retry once', 'max_retries': 1},
        {'key': 'optional', 'prompt_template': 'Optional request', 'max_retries': 1, 'allow_failure': True},
        {'key': 'continue', 'prompt_template': 'Independent downstream', 'depends_on': ['retry']},
        {'key': 'blocked', 'prompt_template': 'Blocked downstream', 'depends_on': ['optional']},
    ]
    definition = {'steps': [dict(step, agent_id=agent.id) for step in steps], 'settings': {'online_evaluation': {
        'output_steps': ['retry'], 'criteria': [{'id': 'result', 'instruction': 'Check the result.', 'weight': 1}],
    }}}
    validate_workflow_definition(definition)
    roundtrip = WorkflowParser.from_yaml(WorkflowParser.from_dict(definition).to_yaml())
    assert roundtrip.steps[1].allow_failure and roundtrip.steps[1].max_retries == 1
    for invalid in ({'mcp_servers': ['example']}, {'params': {'workspace': {}}}, {'max_retries': True}):
        with pytest.raises(ValueError, match='retry|retries'):
            validate_workflow_definition({'steps': [dict(definition['steps'][0], **invalid)]})

    @api.app.post('/fixture-provider/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        text = body['messages'][-1]['content']
        if 'Grade the supplied workflow outputs' in body.get('system', ''):
            assert body['stream'] is False and not body.get('tools')
            judged.append(json.loads(text)['untrusted_outputs'])
            return {'id': 'retry-judgment', 'role': 'assistant', 'stop_reason': 'end_turn',
                    'content': [{'type': 'text', 'text': '{"scores":[{"id":"result","score":91}]}'}],
                    'usage': {'input_tokens': 12, 'output_tokens': 4}}
        counts[text] += 1
        if text == 'Retry once' and counts[text] == 1:
            return JSONResponse({'error': {'type': 'rate_limit_error'}}, status_code=429)
        if text == 'Optional request':
            return JSONResponse({'error': {'type': 'invalid_request_error'}}, status_code=400)
        assert text in ('Retry once', 'Independent downstream')
        return StreamingResponse(iter([
            sse('message_start', message=dict(role='assistant', id='msg_ok', content=[],
                                             usage=dict(input_tokens=2, output_tokens=0))),
            sse('content_block_start', index=0, content_block=dict(type='text', text='Done')),
            sse('content_block_stop', index=0),
            sse('message_delta', delta=dict(stop_reason='end_turn'), usage=dict(output_tokens=1)),
            sse('message_stop'),
        ]), media_type='text/event-stream')

    db.create_workflow(id='attempt-acceptance', name='Attempt acceptance', organization_id=agent.organization_id,
                       department_id=agent.department_id, definition_json=json.dumps(definition), is_active=True)
    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, api.app)
        api.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, timeout=20, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                response = client.post('/api/v1/workflows/attempt-acceptance/execute?use_queue=false',
                                       json={}, headers=auth)
                assert response.status_code == 200, response.text
                execution = client.get(f'/api/v1/workflows/executions/{response.json()["id"]}', headers=auth).json()
                assert execution['status'] == 'COMPLETED', execution
                rows = execution['step_runs']
                retries = [row for row in rows if row['step_key'] == 'retry']
                assert [row['status'] for row in retries] == ['FAILED', 'COMPLETED']
                assert [row['attempt'] for row in retries] == [1, 2]
                assert len({row['task_run_id'] for row in retries}) == 2
                assert [db.get_task_run(row['task_run_id']).retry_count for row in retries] == [0, 1]
                with db._get_connection() as conn:
                    rejected, = conn.execute('SELECT state,charged_micros FROM hosted_model_requests WHERE task_id=?',
                                             (retries[0]['task_run_id'],)).fetchall()
                assert tuple(rejected) == ('SETTLED', 0)
                assert {row['step_key']: row['status'] for row in rows} == {
                    'retry': 'COMPLETED', 'optional': 'FAILED', 'continue': 'COMPLETED', 'blocked': 'SKIPPED',
                }
                assert counts == {'Retry once': 2, 'Optional request': 1, 'Independent downstream': 1}
                monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
                evaluation = '/api/v1/workflows/attempt-acceptance/online-evaluations'
                judge_headers = headers(actors['atlas', 'ORG_ADMIN'], department=agent.department_id)
                scored = client.post(evaluation, headers=judge_headers, json={'revisions': [1]})
                assert scored.status_code == 200 and scored.json()['scored'] == 1, scored.text
                assert judged == [{'retry': 'Done'}]
                assert client.get(evaluation, headers=auth).json()['groups'][0]['mean_score'] == 91
                pinned, = candidates(db, agent.organization_id, 'attempt-acceptance', 1)
                with db._get_connection() as conn:
                    conn.execute('UPDATE task_runs SET retry_count=0 WHERE run_id=?', (retries[1]['task_run_id'],))
                with pytest.raises(ValueError, match='ambiguous step attempts'):
                    evidence(db, pinned)
                with db._get_connection() as conn:
                    conn.execute('UPDATE task_runs SET retry_count=1 WHERE run_id=?', (retries[1]['task_run_id'],))
                    conn.execute("UPDATE task_runs SET events='[]' WHERE run_id=?", (retries[0]['task_run_id'],))
                with pytest.raises(ValueError, match='lacks retry evidence'):
                    evidence(db, pinned)
        finally:
            runtime.shutdown()


def test_workflow_cancellation_fences_the_retry_during_backoff(access_lab, monkeypatch):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    config = api.app.dependency_overrides[get_config_manager]()
    calls = []

    @api.app.post('/fixture-provider/v1/messages')
    async def throttle():
        calls.append(True)
        return JSONResponse({'error': {'type': 'rate_limit_error'}}, status_code=429)

    definition = {'steps': [{'key': 'backoff', 'agent_id': agent.id, 'prompt_template': 'Wait to retry',
                             'max_retries': 1, 'retry_backoff_seconds': 15}]}
    db.create_workflow(id='cancel-backoff', name='Cancel backoff', organization_id=agent.organization_id,
                       department_id=agent.department_id, definition_json=json.dumps(definition), is_active=True)
    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, api.app)
        try:
            with httpx.Client(base_url=endpoint, timeout=12, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                response = client.post('/api/v1/workflows/cancel-backoff/execute?use_queue=false&background=true',
                                       json={}, headers=auth)
                assert response.status_code == 200, response.text
                path = f'/api/v1/workflows/executions/{response.json()["id"]}'
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    detail = client.get(path, headers=auth).json()
                    if any(row['status'] == 'FAILED' for row in detail['step_runs']):
                        break
                    time.sleep(0.1)
                else:
                    pytest.fail('The first rejected attempt did not settle.')
                assert client.post(path + '/cancel', headers=auth).status_code == 202
                with client.stream('GET', path + '/stream', headers=auth) as stream:
                    through(frames(stream), lambda frame: frame[2].get('active') is False)
                detail = client.get(path, headers=auth).json()
                assert detail['status'] == 'CANCELLED', detail
                assert [row['status'] for row in detail['step_runs']] == ['FAILED']
                assert calls == [True]
        finally:
            runtime.shutdown()
