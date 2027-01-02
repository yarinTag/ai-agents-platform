"""Hosted SDK policy/budget cases using real SQLite, no SDK/Docker/provider execution."""
import base64
import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_workflow_chat import setup
from runtime.models import AgentRun, TaskStatus
from runtime.mcp_bridge import MCPBridge
from runtime.claude_hosted.policy import context_for_task, require_read_workspace, read_tools
from runtime.claude_hosted.broker import CredentialBroker, response_usage, validate_request
from runtime.claude_hosted.broker_stream import forward_stream
from runtime.claude_hosted.worker import CLI_VERSION, SDK_VERSION, session_evidence
from storage.runtime_settings import OrganizationRuntimeSettings
from storage.hosted_budget import reserve, settle, task_usage
from workflows.parser import WorkflowParser
from workflows.settings import validate_settings


def test_hosted_session_requires_exact_cli_evidence_and_repository():
    data = {'claude_code_version': CLI_VERSION, 'cwd': '/workspace/repo', 'session_id': 'session'}
    assert session_evidence(data) == {
        'type': 'system', 'subtype': 'hosted_session_started', 'session_id': 'sdk_session',
        'sdk_version': SDK_VERSION, 'cli_version': CLI_VERSION,
    }
    for field, value in [('claude_code_version', '0.0.0'), ('cwd', '/tmp'), ('session_id', None)]:
        with pytest.raises(ValueError):
            session_evidence({**data, field: value})


def test_hosted_write_tools_require_explicit_editor_grants():
    wildcard = SimpleNamespace(allowed_tools=['*'])
    editor = SimpleNamespace(allowed_tools=['Read', 'Edit', 'Bash'])
    assert read_tools(wildcard) == ('Read', 'Glob', 'Grep')
    with pytest.raises(ValueError, match='explicit Write or Edit'):
        read_tools(wildcard, editing=True)
    assert read_tools(editor) == ('Read',)
    assert read_tools(editor, editing=True) == ('Read', 'Edit')


@pytest.fixture
def hosted(setup, monkeypatch, tmp_path):
    db, identity, _ = setup
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'a' * 32).decode())
    credentials = OrganizationRuntimeSettings(db, 'org-chat')
    credentials.save({}, {'direct_anthropic': 'never-in-container'}, 'chat-user')
    agent = db.get_agent('chat-agent')
    agent.allowed_tools = ['Read', 'Glob', 'Grep']
    db.save_agent(agent)
    db.grant_department_mcp_access('dept-chat', 'github', allowed_tools=['clone_repository'], organization_id='org-chat')
    definition = {'name': 'Read only', 'settings': {'execution_backend': 'claude_code'}, 'steps': [{
        'key': 'inspect', 'agent_id': 'chat-agent', 'prompt_template': 'Analyze files.', 'params': {
        'workspace': {'connector_id': 'github', 'repository': 'team/allowed', 'mode': 'read'}}}]}
    db.create_workflow(id='sdk-wf', name='Read only', definition_json=json.dumps(definition),
                       organization_id='org-chat', department_id='dept-chat')
    db.create_workflow_execution(execution_id='sdk-exec', workflow_id='sdk-wf',
                                trigger_type='MANUAL', department_id='dept-chat')
    run = AgentRun(run_id='wf_task_sdk', agent_id=agent.id, project_id=None, prompt='Analyze files.',
                   status=TaskStatus.RUNNING, organization_id='org-chat', created_at=datetime.now())
    db.save_task_run(run)
    db.save_workflow_step_run(dict(id='sdk-step', execution_id='sdk-exec', step_key='inspect',
        agent_id=agent.id, status='RUNNING', task_run_id=run.run_id, input_data='', output_data=None,
        input_tokens=0, output_tokens=0, cost_usd=0, started_at=None, completed_at=None))
    with db._get_connection() as conn:
        conn.execute('INSERT INTO workflow_execution_tool_contexts(execution_id,context_json) VALUES(?,?)',
            ('sdk-exec', json.dumps({'initiator_id': 'chat-user', 'organization_id': 'org-chat', 'department_id': 'dept-chat'})))
        conn.execute('INSERT INTO workflow_repo_workspaces(task_id,execution_id,workspace_json) VALUES(?,?,?)',
            (run.run_id, 'sdk-exec', json.dumps({'state': 'ACTIVE', 'repository': 'team/allowed',
                'connector_id': 'github', 'execution_id': 'sdk-exec', 'mode': 'read', 'worktree': str(tmp_path)})))
    context = context_for_task(db, run, agent, 'claude-sonnet-4-20250514')
    return db, run, agent, context, credentials, tmp_path


def test_broker_revocation_is_immediate_and_attempt_local(hosted):
    from backend.security.attempt_capabilities import revoke_attempt_tokens
    db, _, _, context, _, path = hosted
    first, second = (CredentialBroker(db, context, path) for _ in range(2))
    with db._get_connection() as conn:
        assert revoke_attempt_tokens(conn, org_id=context.organization_id, attempt_id=first.attempt_id) == 1
        conn.commit()
    for route in ('/authorize', '/v1/messages'):
        with pytest.raises(ValueError, match='authorization denied'):
            first.dispatch(route, first.token, {'tool': 'Read'})
    assert second.dispatch('/authorize', second.token, {'tool': 'Read'})[0] == b'{"allowed":true}'
    second.__exit__()
    with db._get_connection() as conn:
        assert conn.execute('SELECT revoked_at FROM attempt_capability_tokens WHERE attempt_id=?',
                            (second.attempt_id,)).fetchone()[0]


def test_broker_authorizes_only_bound_capability_routes_and_grants(hosted):
    db, _, _, context, _, path = hosted
    broker = CredentialBroker(db, context, path)
    with pytest.raises(ValueError):
        broker.dispatch('/authorize', 'wrong-token', {'tool': 'Read'})
    assert broker.dispatch('/authorize', broker.token, {'tool': 'Read'})[0] == b'{"allowed":true}'
    for route in ('https://example.test/v1/messages', '/v1/models', '/v1/messages?url=evil'):
        with pytest.raises(ValueError):
            broker.dispatch(route, broker.token, {})
    with pytest.raises(ValueError):
        broker.dispatch('/authorize', broker.token, {'tool': 'Bash'})


@pytest.mark.asyncio
async def test_hosted_mcp_shares_direct_scope_and_rejects_revocation(setup, monkeypatch, tmp_path):
    from integrations.tool_scopes import prepare_execution_context, prepare_scope
    from integrations.tool_definitions import ToolAccessError
    from runtime.direct_tools import DirectTools

    db, _, _ = setup
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'a' * 32).decode())
    credentials = OrganizationRuntimeSettings(db, 'org-chat')
    credentials.save({}, {'direct_anthropic': 'never-in-container'}, 'chat-user')
    step_def = {'key': 'inspect', 'agent_id': 'chat-agent', 'prompt_template': 'Analyze repository activity.',
                'mcp_servers': ['github'], 'params': {'authorized_resources': [{
                    'connector_id': 'github', 'repository': 'team/allowed', 'tool_name': 'get_repository_activity'}]}}
    raw = {'name': 'Connector read', 'settings': {'execution_backend': 'claude_code'}, 'steps': [step_def]}
    workflow = db.create_workflow(id='sdk-mcp', name=raw['name'], definition_json=json.dumps(raw),
                                  organization_id='org-chat', department_id='dept-chat')
    execution = db.create_workflow_execution('sdk-mcp-exec', workflow.id, 'MANUAL', department_id='dept-chat')
    definition = WorkflowParser.from_dict(raw)
    prepare_execution_context(db, execution, workflow, definition, {'sub': 'chat-user', 'org_id': 'org-chat'})
    agent = db.get_agent('chat-agent')
    run = AgentRun('wf_task_sdk_mcp', agent.id, None, 'Read activity', TaskStatus.RUNNING, datetime.now(),
                   organization_id='org-chat')
    db.save_task_run(run)
    db.save_workflow_step_run(dict(id='sdk-mcp-step', execution_id=execution.id, step_key='inspect',
        agent_id=agent.id, status='RUNNING', task_run_id=run.run_id, input_data='', output_data=None,
        input_tokens=0, output_tokens=0, cost_usd=0, started_at=None, completed_at=None))
    prepare_scope(db, run.run_id, execution.id, definition.steps[0])
    direct = MCPBridge(db, run.run_id)
    direct_tool, = direct.inventory()
    context = context_for_task(db, run, agent, 'claude-sonnet-4-20250514')
    hosted_tool, = context.connector_inventory(db)
    assert hosted_tool['name'].startswith('mcp__platform__get_repository_activity_')
    assert hosted_tool['input_schema'] == direct_tool['input_schema']
    assert context.authorize(db)[0] is None
    broker = CredentialBroker(db, context, tmp_path)
    assert broker.dispatch('/authorize', broker.token, {'tool': hosted_tool['name']})[0] == b'{"allowed":true}'

    with pytest.raises(ValueError, match='denied'):
        broker.dispatch('/tools/call', broker.token, {'name': direct_tool['name'], 'arguments': {}})
    with pytest.raises(ToolAccessError, match='outside the authorized'):
        broker.dispatch('/tools/call', broker.token, {'name': hosted_tool['name'], 'arguments': {'repository': 'team/other'}})

    # Resume a persisted completed read to exercise the real broker and executor without external I/O.
    entry = direct.executor.entries[direct_tool['name']]
    arguments = {'repository': 'team/allowed', 'days': 7}
    receipt, previous = direct.executor._claim(entry, arguments)
    assert previous is None
    db.update_mcp_tool_call(receipt, status='COMPLETED', result=json.dumps({
        'title': 'Release never-return-this-secret', 'nested': {'token': 'another-secret'}}))
    monkeypatch.setenv('PLATFORM_CONNECTOR_DB', str(db.db_path))
    monkeypatch.setenv('PLATFORM_CONNECTOR_TASK', run.run_id)
    async with DirectTools(SimpleNamespace(add_dir=None, connector_only=True)) as tools:
        assert tools.inventory == [direct_tool]
        output = await tools.call(direct_tool['name'], arguments)
    assert json.loads(output) == {'title': 'Release [REDACTED]', 'nested': {'token': '[REDACTED]'}}
    assert broker.dispatch('/tools/call', broker.token, {'name': hosted_tool['name'], 'arguments': arguments})[0].decode() == output
    assert broker.completed_connector_tools == {hosted_tool['name']}
    direct.verify_completion()
    db.revoke_department_mcp_access('dept-chat', 'github')
    with pytest.raises(ToolAccessError):
        broker.dispatch('/tools/call', broker.token, {'name': hosted_tool['name'], 'arguments': arguments})
    with pytest.raises(ToolAccessError):
        await direct.call_direct(direct_tool['name'], arguments)


def test_revocation_cancellation_and_user_demotion_fail_live_policy(hosted):
    db, run, agent, context, credentials, _ = hosted
    context.authorize(db)
    credentials.revoke('direct_anthropic', 'chat-user')
    with pytest.raises(ValueError, match='revoked'):
        context.authorize(db)
    credentials.save({}, {'direct_anthropic': 'replacement'}, 'chat-user')
    with pytest.raises(ValueError, match='replaced'):
        context.authorize(db)


def test_current_user_and_tool_grants_are_rechecked(hosted):
    db, run, agent, context, _, _ = hosted
    agent.allowed_tools = ['Read']
    db.save_agent(agent)
    with pytest.raises(ValueError, match='grants'):
        context.authorize(db)
    agent.allowed_tools = ['Read', 'Glob', 'Grep']
    db.save_agent(agent)
    db.update_user('chat-user', status='INACTIVE')
    with pytest.raises(ValueError):
        context.authorize(db)


def test_task_cancellation_denies_the_broker(hosted):
    db, run, _, context, _, path = hosted
    run.status = TaskStatus.CANCELLED
    db.save_task_run(run)
    broker = CredentialBroker(db, context, path)
    with pytest.raises(ValueError):
        broker.dispatch('/authorize', broker.token, {'tool': 'Read'})


def test_model_and_multimodal_or_external_tools_are_rejected_before_dispatch(hosted):
    _, _, _, context, _, _ = hosted
    body = {'model': context.model, 'max_tokens': 100, 'messages': [{'role': 'user', 'content': 'Inspect.'}]}
    assert validate_request(body, context) == body
    for patch in ({'model': 'other'}, {'max_tokens': 999999}, {'mcp_servers': []},
                  {'tools': [{'name': 'Bash'}]}, {'messages': [{'content': [{'type': 'image'}]}]}):
        with pytest.raises(ValueError):
            validate_request({**body, **patch}, context)


def test_atomic_budget_reservation_unknown_outcomes_and_no_double_booking(hosted):
    db, run, _, context, _, _ = hosted
    db.update_department('dept-chat', monthly_budget_usd=1)
    barrier = Barrier(2)
    def attempt():
        barrier.wait()
        try:
            return reserve(db, context, 0.6, {'source': 'CONFIGURED_ESTIMATE'})
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    identities = [identity for identity in results if identity]
    assert len(identities) == 1
    assert db.get_department_monthly_spend('dept-chat') == 0
    assert db.check_department_budget('dept-chat')['reserved_usd'] == pytest.approx(0.6)
    settle(db, identities[0], 0.2, {'input_tokens': 10, 'output_tokens': 10})
    assert db.get_department_monthly_spend('dept-chat') == pytest.approx(0.2)
    db.update_workflow_execution('sdk-exec', total_cost_usd=0.2)
    assert db.get_department_monthly_spend('dept-chat') == pytest.approx(0.2)
    unknown = reserve(db, context, 0.3, {})
    settle(db, unknown)
    assert db.get_department_monthly_spend('dept-chat') == pytest.approx(0.2)
    assert db.check_department_budget('dept-chat')['reserved_usd'] == pytest.approx(0.3)
    assert not db.check_department_budget('dept-chat', requested_cost=0.6)['allowed']
    usage = task_usage(db, run.run_id)
    assert usage['uncertain'] and usage['reserved_usd'] == pytest.approx(0.3)
    assert usage['cost_usd'] == pytest.approx(0.2)


def test_stream_usage_requires_terminal_event_and_complete_counts():
    def wire(events):
        return ''.join('data: ' + json.dumps(event) + '\n\n' for event in events).encode()
    events = [{'type': 'message_start', 'message': {'usage': {'input_tokens': 100, 'output_tokens': 0}}},
              {'type': 'message_delta', 'usage': {'output_tokens': 25}}, {'type': 'message_stop'}]
    assert response_usage(wire(events), True)['output_tokens'] == 25
    assert response_usage(wire(events[:-1]), True) is None
    assert response_usage(wire([*events, {'type': 'error'}]), True) is None
    assert response_usage(b'{"usage":{"input_tokens":1}}', False) is None


def _hosted_stream_wire(*events):
    return ''.join(f"event: {event['type']}\r\ndata: {json.dumps(event, ensure_ascii=False)}\r\n\r\n"
                   for event in events).encode()


def test_hosted_provisional_stream_withholds_stop_until_real_sqlite_settlement(hosted):
    db, run, _, context, _, path = hosted
    broker = CredentialBroker(db, context, path)
    identity = reserve(db, context, 0.5, {'source': 'CONFIGURED_ESTIMATE'})
    events = [
        {'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'output_tokens': 0}}},
        {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'תוכן'}},
        {'type': 'message_delta', 'usage': {'output_tokens': 5}},
        {'type': 'message_stop'},
    ]
    wire = _hosted_stream_wire(*events)
    delivered = []
    phases = []

    def send(frame):
        usage = task_usage(db, run.run_id)
        assert usage['uncertain'] is (b'message_stop' not in frame)
        delivered.append(frame)

    forward_stream((wire[index:index + 3] for index in range(0, len(wire), 3)), send,
                   lambda usage: broker._record_usage(identity, usage, 0.5, 1, 1), phases.append)
    assert b''.join(delivered) == wire
    assert phases == ['responding', 'generating']
    assert task_usage(db, run.run_id)['cost_usd'] == pytest.approx(0.000015)


def test_hosted_stream_with_trailing_error_never_releases_terminal_event():
    messages = _hosted_stream_wire(
        {'type': 'message_start', 'message': {'usage': {'input_tokens': 1, 'output_tokens': 0}}},
        {'type': 'message_delta', 'usage': {'output_tokens': 1}},
        {'type': 'message_stop'},
        {'type': 'error', 'error': {'message': 'private provider body'}},
    )
    sent, settled = [], []
    with pytest.raises(ValueError, match='after its terminal'):
        forward_stream([messages], sent.append, settled.append)
    assert not settled
    assert b'message_stop' not in b''.join(sent)
    assert b'private provider body' not in b''.join(sent)


@pytest.mark.parametrize('summarized,connector,complete', [
    (True, False, True), (True, False, False), (True, True, True), (False, False, True),
], ids=['live-and-final', 'interrupted', 'connector-final-only', 'display-not-requested'])
def test_hosted_stream_projects_only_requested_reasoning(hosted, summarized, connector, complete):
    db, run, _, context, _, path = hosted
    broker = CredentialBroker(db, replace(context, connector_only=connector), path)
    identity = reserve(db, context, 0.5, {'source': 'CONFIGURED_ESTIMATE'})
    events = []
    broker.on_progress = events.append
    credential = 'raw-provider-fixture-value'
    prefix = _hosted_stream_wire(
        {'type': 'message_start', 'message': {'usage': {'input_tokens': 1, 'output_tokens': 0}}},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': 'Checking '}},
        {'type': 'content_block_delta', 'index': 0,
         'delta': {'type': 'thinking_delta', 'thinking': 'raw-provider-'}},
        {'type': 'content_block_delta', 'index': 0,
         'delta': {'type': 'thinking_delta', 'thinking': f'fixture-value and {broker.token}\n'}},
    )
    tail = _hosted_stream_wire(
        {'type': 'content_block_delta', 'index': 0,
         'delta': {'type': 'signature_delta', 'signature': 'private-signature'}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {
            'type': 'thinking_delta', 'thinking': 'Summary complete.'}},
        {'type': 'content_block_stop', 'index': 0},
        {'type': 'message_delta', 'usage': {'output_tokens': 1}},
        {'type': 'message_stop'},
    )
    delivered = []

    def reasoning_events():
        return [event for event in events if event['type'] == 'reasoning_summary']

    def chunks():
        yield prefix
        assert task_usage(db, run.run_id)['uncertain']
        assert [event['status'] for event in reasoning_events()] == (
            ['streaming'] if summarized and not connector else [])
        if complete:
            time.sleep(0.03)
            yield tail

    def send(frame):
        if b'message_stop' in frame:
            assert not task_usage(db, run.run_id)['uncertain']
            assert [event['status'] for event in reasoning_events()][-1:] == (['available'] if summarized else [])
        delivered.append(frame)

    def forward():
        broker._forward_model_stream(
            chunks(), send, lambda usage: broker._record_usage(identity, usage, 0.5, 1, 1),
            summarized=summarized, credential=credential,
        )

    if complete:
        forward()
        assert b''.join(delivered) == prefix + tail
    else:
        with pytest.raises(ValueError, match='before terminal usage'):
            forward()
        assert b''.join(delivered) == prefix
        assert task_usage(db, run.run_id)['uncertain']

    public = reasoning_events()
    assert not any(secret in str(public) for secret in (credential, broker.token, 'private-signature'))
    if summarized:
        assert all(event['turn'] == 1 for event in public)
        assert all(event['content'].startswith('Checking [REDACTED] and [REDACTED]\n') for event in public)
    assert all('duration_ms' not in event for event in public if event['status'] == 'streaming')
    if summarized and complete:
        assert public[-1]['duration_source'] == 'observed_blocks'
        assert public[-1]['duration_ms'] >= 20
    if summarized and complete and not connector:
        streaming, final = public
        assert streaming['preview_id'] == final['preview_id']
        assert final['content'].endswith('Summary complete.')


def test_hosted_requests_summary_only_for_requested_supported_adaptive_thinking(hosted):
    _, _, _, context, _, _ = hosted
    context = replace(context, model='claude-sonnet-5-5')
    body = {'model': context.model, 'max_tokens': 24, 'messages': [{'role': 'user', 'content': 'Inspect.'}]}
    assert 'thinking' not in validate_request(body, context)
    thinking = {'type': 'adaptive'}
    submitted = {**body, 'thinking': thinking}
    assert validate_request(submitted, context)['thinking'] == {'type': 'adaptive', 'display': 'summarized'}
    assert thinking == {'type': 'adaptive'}
    omitted = {**thinking, 'display': 'omitted'}
    assert validate_request({**body, 'thinking': omitted}, context)['thinking'] == omitted
    unknown = replace(context, model='unknown-provider-model')
    assert validate_request({**submitted, 'model': unknown.model}, unknown)['thinking'] == thinking


def test_broker_failed_start_revokes_grant(hosted):
    db, _, _, context, _, path = hosted
    broker = CredentialBroker(db, context, path / 'absent')
    with pytest.raises((OSError, ValueError)):
        with broker:
            pytest.fail('Socket startup unexpectedly succeeded')
    with db._get_connection() as conn:
        assert conn.execute('SELECT revoked_at FROM attempt_capability_tokens WHERE attempt_id=?',
                            (broker.attempt_id,)).fetchone()[0]


@pytest.mark.skipif(not hasattr(socket, 'AF_UNIX'), reason='Hosted relay requires Unix sockets')
def test_private_unix_http_transport_checks_real_authorization(hosted):
    from runtime.claude_hosted.relay import UnixConnection
    db, _, _, context, _, path = hosted
    import tempfile
    with tempfile.TemporaryDirectory(prefix='sdk_test_', dir='/tmp') as directory, CredentialBroker(db, context, Path(directory)) as broker:
        class LocalUnixConnection(UnixConnection):
            def connect(self):
                import socket
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(5)
                self.sock.connect(broker.path)
        connection = LocalUnixConnection('broker')
        try:
            connection.request('POST', '/authorize', json.dumps({'tool': 'Read'}),
                headers={'x-api-key': broker.token, 'Content-Type': 'application/json'})
            response = connection.getresponse()
            assert response.status == 200 and json.loads(response.read())['allowed']
        finally:
            connection.close()


def test_shared_hosted_mounts_require_current_lease_or_exact_frozen_receipt(hosted):
    from dataclasses import replace

    from integrations.tool_definitions import ToolAccessError
    from integrations.tool_scopes import prepare_execution_context
    from runtime.claude_hosted.shared_policy import SharedHostedBinding
    from storage.shared_workspace import install_shared_workspace_schema
    from tests.test_shared_workspace_contract import shared_definition

    db, _, agent, _, _, tmp_path = hosted
    agent.allowed_tools = ['Read', 'Edit']
    db.save_agent(agent)
    db.grant_department_mcp_access('dept-chat', 'github',
        allowed_tools=['clone_repository', 'open_pull_request'], organization_id='org-chat')
    definition = shared_definition()
    definition['shared_workspace'].update(connector_id='github', repository='team/allowed')
    for step in definition['steps']:
        step['agent_id'] = agent.id
        if step['key'] == 'verify':
            step['params']['execution_backend'] = 'claude_code'
    workflow = db.create_workflow(id='hosted-shared-wf', name='Shared', definition_json=json.dumps(definition),
                                  organization_id='org-chat', department_id='dept-chat')
    execution = db.create_workflow_execution('hosted-shared-exec', workflow.id, 'MANUAL',
                                               department_id='dept-chat')
    prepare_execution_context(db, execution, workflow, WorkflowParser.from_dict(definition), {'sub': 'chat-user'})

    root = tmp_path / 'shared'
    (root / 'repo').mkdir(parents=True)
    (root / 'verify-1').mkdir()
    attempts = {}
    for key in ('edit', 'verify'):
        task = AgentRun(run_id=f'wf_task_hosted_{key}', agent_id=agent.id, project_id=None, prompt='Review files.',
                        status=TaskStatus.RUNNING, organization_id='org-chat', created_at=datetime.now())
        db.save_task_run(task)
        db.save_workflow_step_run(dict(id=f'shared-{key}', execution_id=execution.id, step_key=key,
            agent_id=agent.id, status='RUNNING', task_run_id=task.run_id, input_data='', output_data=None,
            input_tokens=0, output_tokens=0, cost_usd=0, started_at=None, completed_at=None))
        attempts[key] = task
    with db._get_connection() as conn:
        install_shared_workspace_schema(conn)
        conn.execute("""
            INSERT INTO shared_run_workspaces (
                execution_id, organization_id, department_id, workflow_id, workflow_revision,
                connector_id, repository, requested_ref, host_id, local_root, editor_step, editor_agent_id,
                state, base_commit, base_branch, generation, writer_attempt
            ) VALUES (?, 'org-chat', 'dept-chat', ?, ?, 'github', 'team/allowed', 'main', 'host', ?,
                      'edit', ?, 'READY', 'base', 'main', 1, ?)
        """, (execution.id, workflow.id, workflow.revision, str(root), agent.id, attempts['edit'].run_id))

    model = 'claude-sonnet-4-20250514'
    editor = context_for_task(db, attempts['edit'], agent, model, shared=SharedHostedBinding('edit', 1))
    assert editor.authorize(db)[0] == {'worktree': str(root / 'repo'), 'mode': 'write', 'shared_mode': True}
    assert 'Edit' in editor.tools
    with pytest.raises(ValueError, match='generation changed'):
        replace(editor, shared=SharedHostedBinding('edit', 2)).authorize(db)

    with db._get_connection() as conn:
        conn.execute("UPDATE shared_run_workspaces SET writer_attempt=NULL, frozen_digest='frozen' WHERE execution_id=?",
                     (execution.id,))
        conn.execute("""
            INSERT INTO shared_workspace_verifications (id, execution_id, generation, base_commit, frozen_digest,
                step_key, attempt, state)
            VALUES (1, ?, 1, 'base', 'frozen', 'verify', ?, 'PENDING')
        """, (execution.id, attempts['verify'].run_id))
    with pytest.raises(ValueError, match='no current writer lease'):
        editor.authorize(db)
    verifier = context_for_task(db, attempts['verify'], agent, model, shared=SharedHostedBinding('verify', 1, 1))
    assert verifier.authorize(db)[0] == {'worktree': str(root / 'verify-1'), 'mode': 'read', 'shared_mode': True}
    assert 'Edit' not in verifier.tools
    with pytest.raises(ValueError, match='no current frozen revision reservation'):
        replace(verifier, shared=SharedHostedBinding('verify', 1, 2)).authorize(db)

    db.revoke_department_mcp_access('dept-chat', 'github')
    with pytest.raises(ToolAccessError, match='no active grant'):
        verifier.authorize(db)
