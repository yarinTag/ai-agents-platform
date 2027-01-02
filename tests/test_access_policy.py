"""Real SQLite/FastAPI permission boundaries; no workers, providers or live sends."""
import asyncio
import json
import sys
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from config import AgentConfig, ConfigManager
from persistence import DatabaseManager
from backend.dependencies import get_db_manager, get_config_manager
from backend.router_registry import register_routers
from backend.security.tokens import create_access_token
from backend.security.identity import load_actor
from backend.security.resource_access import Resources
from backend.security.response_policy import filter_payload
from runtime.direct_tools import DirectTools
from runtime.models import AgentRun, TaskStatus
from runtime.tenant_workspace import tenant_workspace
from runtime.tool_activity import observe_tool_call


@pytest.fixture
def access_lab(tmp_path, monkeypatch):
    monkeypatch.setenv('JWT_SECRET_KEY', 'isolated-access-policy-contract-key-000000000')
    monkeypatch.setenv('PLATFORM_TENANT_STORAGE_ROOT', str(tmp_path / 'files'))
    db = DatabaseManager(str(tmp_path / 'policy.db'))
    actors = {}
    for org in ('atlas', 'boreal'):
        db.create_organization(id=org, name=org, slug=org)
        for department in ('engineering', 'finance', 'operations'):
            db.create_department(id=f'{org}_{department}', name=department, organization_id=org)
            db.save_agent(AgentConfig(id=f'{org}_{department}_agent', name=department,
                description='Isolated policy fixture', system_prompt='Read only.', model='default',
                organization_id=org, department_id=f'{org}_{department}', allowed_tools=['Read']))
            db.create_workflow(id=f'{org}_{department}_workflow', name=department,
                department_id=f'{org}_{department}', organization_id=org,
                definition_json=json.dumps({'steps': []}), is_active=False)
        for role in ('ORG_ADMIN', 'MANAGER', 'OPERATOR', 'MEMBER'):
            user = db.create_user(id=f'{org}_{role}', organization_id=org,
                email=f'{role.lower()}@{org}.example.test', full_name=role, role=role, status='ACTIVE')
            if role != 'ORG_ADMIN':
                db.add_user_to_department(department_id=f'{org}_engineering', user_id=user.id, role=role)
            actors[(org, role)] = user
    app = FastAPI()
    app.dependency_overrides[get_db_manager] = lambda: db
    config = ConfigManager(str(tmp_path / 'config'))
    app.dependency_overrides[get_config_manager] = lambda: config
    register_routers(app)
    with TestClient(app) as client:
        yield db, client, actors


def headers(user, role=None, department=None):
    result = {'Authorization': 'Bearer ' + create_access_token({'sub': user.id,
        'org_id': user.organization_id, 'role': role or user.role})}
    if department:
        result['X-Department-ID'] = department
    return result


def test_lists_details_and_selected_department_are_scoped(access_lab):
    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    response = client.get('/api/v1/agents/', headers=headers(member))
    assert response.status_code == 200
    assert {row['id'] for row in response.json()} == {'atlas_engineering_agent'}
    for identifier in ('atlas_finance_agent', 'boreal_engineering_agent', 'missing'):
        assert client.get(f'/api/v1/agents/{identifier}', headers=headers(member)).status_code == 404
    admin = actors['atlas', 'ORG_ADMIN']
    workflows = client.get('/api/v1/workflows/', headers=headers(admin, department='atlas_finance'))
    assert workflows.status_code == 200
    assert {row['id'] for row in workflows.json()} == {'atlas_finance_workflow'}
    assert client.get('/api/v1/workflows/', headers=headers(admin, department='boreal_finance')).status_code == 403


def test_stale_admin_claims_and_disabled_users_cannot_restore_rights(access_lab):
    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    forged_role = headers(member, role='ORG_ADMIN')
    assert client.post('/api/v1/departments', json={'name': 'Forbidden'}, headers=forged_role).status_code == 403
    admin = actors['atlas', 'ORG_ADMIN']
    token = headers(admin)
    db.update_user(admin.id, status='DISABLED')
    assert client.get('/api/v1/auth/me', headers=token).status_code == 401


def test_workflow_activity_cursor_recovers_latest_state_and_requires_current_scope(access_lab):
    db, client, actors = access_lab
    execution = db.create_workflow_execution(
        'activity-run', 'atlas_engineering_workflow', 'MANUAL',
        trigger_payload='private-input', department_id='atlas_engineering',
    )
    path = f'/api/v1/workflows/executions/{execution.id}/activity'
    member_headers = headers(actors['atlas', 'MEMBER'])
    first = client.get(path, headers=member_headers)
    assert first.status_code == 200
    assert first.headers['cache-control'] == 'no-store'
    assert set(first.json()) == {'cursor', 'active'}
    assert first.json()['active'] is True
    cursor = first.json()['cursor']
    assert client.get(path, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404
    assert client.get(path, headers=member_headers, params={'after': 'invalid'}).status_code == 422

    db.save_workflow_step_run({
        'id': 'activity-step', 'execution_id': execution.id, 'step_key': 'review',
        'agent_id': 'atlas_engineering_agent', 'status': 'COMPLETED', 'task_run_id': None,
        'input_data': 'private-step-input', 'output_data': 'private-step-output',
        'input_tokens': 4, 'output_tokens': 8, 'cost_usd': 0.01,
        'started_at': execution.started_at, 'completed_at': execution.started_at,
    })
    changed = client.get(path, headers=member_headers, params={'after': cursor})
    assert changed.status_code == 200
    assert set(changed.json()) == {'cursor', 'active'}
    assert changed.json()['cursor'] != cursor
    assert changed.json()['active'] is True

    db.update_workflow_execution(execution.id, status='COMPLETED')
    terminal = client.get(path, headers=member_headers, params={'after': changed.json()['cursor']})
    assert terminal.status_code == 200
    assert terminal.json()['cursor'] != changed.json()['cursor']
    assert terminal.json()['active'] is False
    assert client.get(path, headers=member_headers,
                      params={'after': terminal.json()['cursor']}).json() == terminal.json()

    db.remove_user_from_department('atlas_engineering', actors['atlas', 'MEMBER'].id)
    denied = client.get(path, headers=member_headers, params={'after': cursor})
    assert denied.status_code in (403, 404)
    assert 'cursor' not in denied.json()


def test_workflow_activity_rechecks_access_while_waiting(access_lab):
    db, client, actors = access_lab
    execution = db.create_workflow_execution(
        'waiting-activity-run', 'atlas_engineering_workflow', 'MANUAL',
        department_id='atlas_engineering',
    )
    path = f'/api/v1/workflows/executions/{execution.id}/activity'
    member = actors['atlas', 'MEMBER']
    member_headers = headers(member)
    first = client.get(path, headers=member_headers)
    assert first.status_code == 200

    waiting = Event()

    async def observe_wait(scope, receive, send):
        async def observe_receive():
            # A GET reads from ASGI here only when the authorized route checks for disconnect.
            if scope['type'] == 'http':
                waiting.set()
            return await receive()

        await client.app(scope, observe_receive, send)

    with TestClient(observe_wait) as watcher, ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(watcher.get, path, headers=member_headers,
                                params={'after': first.json()['cursor']})
        assert waiting.wait(timeout=5)
        assert not pending.done()
        db.remove_user_from_department('atlas_engineering', member.id)
        denied = pending.result(timeout=10)

    assert denied.status_code in (403, 404)
    assert 'cursor' not in denied.json()


def test_workflow_activity_stream_rechecks_revocation_after_headers(access_lab):
    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    execution = db.create_workflow_execution(
        'streamed-activity', 'atlas_engineering_workflow', 'MANUAL', department_id='atlas_engineering',
    )
    path = f'/api/v1/workflows/executions/{execution.id}/stream'
    first_frame = Event()

    async def observe_stream(scope, receive, send):
        async def observe_send(message):
            await send(message)
            if message['type'] == 'http.response.body' and b'event: activity' in message.get('body', b''):
                first_frame.set()
        await client.app(scope, receive, observe_send)

    with TestClient(observe_stream) as watcher, ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(watcher.get, path, headers=headers(member))
        assert first_frame.wait(timeout=5)
        assert not pending.done()
        db.remove_user_from_department('atlas_engineering', member.id)
        response = pending.result(timeout=10)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/event-stream')
    assert response.text.count('event: activity') == 1
    assert 'event: access_revoked' in response.text


def test_workflow_activity_stream_returns_durable_terminal_snapshot_on_reconnect(access_lab):
    db, client, actors = access_lab
    execution = db.create_workflow_execution(
        'finished-stream', 'atlas_engineering_workflow', 'MANUAL',
        department_id='atlas_engineering', status='COMPLETED',
    )
    path = f'/api/v1/workflows/executions/{execution.id}'
    member_headers = headers(actors['atlas', 'MEMBER'])
    cursor = client.get(f'{path}/activity', headers=member_headers).json()['cursor']
    response = client.get(f'{path}/stream', headers={**member_headers, 'Last-Event-ID': cursor})
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert response.text.startswith(f'id: {cursor}\nevent: activity\ndata: ')
    assert '"active":false' in response.text
    assert client.get(f'{path}/stream', headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404
    assert client.get(f'{path}/stream', headers={**member_headers, 'Last-Event-ID': 'bad'}).status_code == 422


def test_run_graph_reads_captured_revision_and_never_substitutes_current_definition(access_lab):
    from integrations.tool_scopes import prepare_execution_context
    from workflows.parser import WorkflowParser

    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    definition = json.dumps({'steps': [
        {'key': 'review', 'agent_id': 'atlas_engineering_agent', 'prompt': 'private prompt'},
        {'key': 'report', 'agent_id': 'atlas_engineering_agent', 'depends_on': ['review']},
    ]})
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=definition)
    run = db.create_workflow_execution('captured-graph', workflow.id, 'MANUAL',
                                       department_id=workflow.department_id)
    prepare_execution_context(db, run, workflow, WorkflowParser.from_json(definition),
                              {'sub': actors['atlas', 'OPERATOR'].id})
    db.update_workflow(workflow.id, definition_json=json.dumps({'steps': [{'key': 'replacement'}]}))

    path = f'/api/v1/workflows/executions/{run.id}'
    response = client.get(path, headers=headers(member))
    assert response.status_code == 200
    assert response.json()['run_graph'] == {'revision': workflow.revision, 'stages': [
        [{'key': 'review', 'depends_on': [], 'conditional_dependencies': None, 'has_condition': None}],
        [{'key': 'report', 'depends_on': ['review'], 'conditional_dependencies': None, 'has_condition': None}],
    ]}
    assert 'private prompt' not in response.text
    assert client.get(path, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404

    unknown = db.create_workflow_execution('unknown-graph', workflow.id, 'MANUAL',
                                           department_id=workflow.department_id)
    legacy = client.get(f'/api/v1/workflows/executions/{unknown.id}', headers=headers(member))
    assert legacy.status_code == 200
    assert legacy.json()['run_graph'] is None


def test_workflow_activity_recovers_tool_events_without_tool_content(access_lab, tmp_path):
    db, client, actors = access_lab
    execution = db.create_workflow_execution(
        'tool-activity-run', 'atlas_engineering_workflow', 'MANUAL',
        department_id='atlas_engineering',
    )
    task = AgentRun('tool-task', 'atlas_engineering_agent', None, 'Read a file.',
                    TaskStatus.RUNNING, datetime.now(), organization_id='atlas')
    db.save_task_run(task)
    db.save_workflow_step_run({
        'id': 'tool-activity-step', 'execution_id': execution.id, 'step_key': 'review',
        'agent_id': task.agent_id, 'status': 'RUNNING', 'task_run_id': task.run_id,
        'input_data': None, 'output_data': None, 'input_tokens': 0, 'output_tokens': 0,
        'cost_usd': 0, 'started_at': execution.started_at, 'completed_at': None,
    })
    path = f'/api/v1/workflows/executions/{execution.id}'
    member_headers = headers(actors['atlas', 'MEMBER'])
    initial = client.get(f'{path}/activity', headers=member_headers)
    assert initial.status_code == 200
    (tmp_path / 'private-path.txt').write_text('private file contents')
    args = Namespace(add_dir=str(tmp_path), mcp_config=None, restricted=False,
                     tools=None, allowedTools='Read')

    def record(event):
        task.events.append(event)
        db.save_task_run(task)

    async def read_files():
        async with DirectTools(args) as tools:
            async with observe_tool_call('Read', 1, record):
                assert db.get_task_run(task.run_id).events[-1]['type'] == 'tool_started'
                assert await tools.call('Read', {'file_path': 'private-path.txt'}) == 'private file contents'
            with pytest.raises(FileNotFoundError):
                async with observe_tool_call('Read', 1, record):
                    await tools.call('Read', {'file_path': 'missing-path.txt'})

    asyncio.run(read_files())
    activity = client.get(f'{path}/activity', headers=member_headers,
                          params={'after': initial.json()['cursor']})
    assert activity.status_code == 200
    assert activity.json()['cursor'] != initial.json()['cursor']
    response = client.get(path, headers=member_headers)
    assert response.status_code == 200
    started, returned, second_started, failed = response.json()['step_runs'][0]['events']
    assert started['type'] == second_started['type'] == 'tool_started'
    assert returned['type'] == failed['type'] == 'tool_finished'
    assert returned['outcome'] == 'returned'
    assert failed['outcome'] == 'failed'
    assert started['tool_call_id'] == returned['tool_call_id']
    assert second_started['tool_call_id'] == failed['tool_call_id'] != started['tool_call_id']
    assert returned['duration_ms'] >= 0 and failed['duration_ms'] >= 0
    assert 'private-path.txt' not in response.text
    assert 'private file contents' not in response.text
    assert 'missing-path.txt' not in response.text

    task.events[0]['input'] = 'unsafe historical field'
    task.events.append({'type': 'reasoning_summary', 'status': 'available', 'content': 'Earlier reasoning'})
    task.events.extend({'type': 'usage', 'turn': turn} for turn in range(501))
    db.save_task_run(task)
    detail = client.get(path, headers=member_headers).json()['step_runs'][0]
    assert detail['has_earlier_tool_activity'] is True
    assert len(detail['events']) == 500
    replay = f'{path}/steps/tool-activity-step/tool-activity'
    first = client.get(replay, headers=member_headers, params={'after': 0, 'limit': 2})
    assert first.status_code == 200
    assert 'unsafe historical field' not in first.text
    assert [event['seq'] for event in first.json()['events']] == [1, 2]
    assert first.json()['after'] == 2
    last = client.get(replay, headers=member_headers, params={'limit': 2}).json()
    assert [event['seq'] for event in last['events']] == [3, 4]
    assert last['before'] == 3
    assert last['after'] is None
    previous = client.get(replay, headers=member_headers, params={'before': last['before']}).json()
    assert previous['events'] == first.json()['events']
    assert client.get(replay, headers=member_headers, params={'after': 5}).status_code == 409
    assert client.get(replay, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404

    history = f'{path}/steps/tool-activity-step/events'
    assert detail['earlier_event_cursor'] == 7
    anchor = detail['earlier_event_anchor']
    newest = client.get(history, headers=member_headers, params={'before': 7, 'limit': 3, 'anchor': anchor})
    assert newest.status_code == 200 and newest.headers['Cache-Control'] == 'no-store'
    assert [event['seq'] for event in newest.json()['events']] == [4, 5, 6]
    assert newest.json()['events'][1]['content'] == 'Earlier reasoning'
    oldest = client.get(history, headers=member_headers, params={'before': newest.json()['before'], 'anchor': anchor})
    assert [event['seq'] for event in oldest.json()['events']] == [1, 2, 3]
    assert oldest.json()['before'] is None and 'unsafe historical field' not in oldest.text
    assert client.get(history, headers=member_headers, params={'before': 508}).status_code == 409
    assert client.get(history, headers=headers(actors['boreal', 'ORG_ADMIN']), params={'before': 7}).status_code == 404
    assert client.get(history.replace('tool-activity-step', 'wrong-step'), headers=member_headers,
                      params={'before': 7}).status_code == 404
    task.events.append({'type': 'usage', 'turn': 501})
    db.save_task_run(task)
    anchored = {'before': 4, 'anchor': anchor}
    assert client.get(history, headers=member_headers, params=anchored).status_code == 200
    task.events[4]['content'] = 'Replacement reasoning'
    db.save_task_run(task)
    assert client.get(history, headers=member_headers, params=anchored).status_code == 409
    fresh = client.get(path, headers=member_headers).json()['step_runs'][0]['earlier_event_anchor']
    assert client.get(history, headers=member_headers, params={**anchored, 'anchor': fresh}).status_code == 200
    db.remove_user_from_department('atlas_engineering', actors['atlas', 'MEMBER'].id)
    assert client.get(history, headers=member_headers, params={'before': 7}).status_code == 403


def test_membership_role_limits_global_manager_and_revocation_takes_effect(access_lab):
    db, client, actors = access_lab
    manager = actors['atlas', 'MANAGER']
    db.add_user_to_department(department_id='atlas_finance', user_id=manager.id, role='MEMBER')
    request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': [(b'x-department-id', b'atlas_finance')], 'query_string': b''})
    request.state.user = {'sub': manager.id, 'org_id': 'atlas', 'role': 'ORG_ADMIN'}
    actor = load_actor(request, db)
    assert not actor.admin
    assert actor.allows('atlas_finance', 1)
    assert not actor.allows('atlas_finance', 3)
    db.remove_user_from_department('atlas_engineering', manager.id)
    assert client.get('/api/v1/agents/atlas_engineering_agent', headers=headers(manager)).status_code == 404


def test_member_write_and_foreign_nested_reference_fail_before_mutation(access_lab):
    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    assert client.put('/api/v1/agents/atlas_engineering_agent', json={'name': 'Forbidden'}, headers=headers(member)).status_code in (403, 404)
    manager = actors['atlas', 'MANAGER']
    response = client.put('/api/v1/agents/atlas_engineering_agent',
        json={'parent_id': 'boreal_engineering_agent'}, headers=headers(manager))
    assert response.status_code == 404
    assert db.get_agent('atlas_engineering_agent').parent_id is None
    assert client.post('/api/v1/departments', json={'name': 'Forbidden', 'organization_id': 'boreal'}, headers=headers(manager)).status_code in (403, 404)


def test_manager_can_update_own_workflow_but_cannot_change_tenant(access_lab):
    db, client, actors = access_lab
    manager = actors['atlas', 'MANAGER']
    response = client.put('/api/v1/workflows/atlas_engineering_workflow',
        json={'name': 'Managed', 'expected_revision': 1}, headers=headers(manager))
    assert response.status_code == 200
    assert db.get_workflow('atlas_engineering_workflow').name == 'Managed'
    assert client.put('/api/v1/agents/atlas_engineering_agent', json={'organization_id': 'boreal'}, headers=headers(manager)).status_code in (403, 404)


def test_org_admin_is_never_a_platform_admin(access_lab):
    db, client, actors = access_lab
    admin = actors['atlas', 'ORG_ADMIN']
    organizations = client.get('/api/v1/organizations', headers=headers(admin))
    assert organizations.status_code == 200
    assert {row['id'] for row in organizations.json()} == {'atlas'}
    assert client.get('/api/v1/organizations/boreal', headers=headers(admin)).status_code == 404
    assert client.post('/api/v1/organizations', json={'name': 'No', 'slug': 'no'}, headers=headers(admin)).status_code == 403
    assert client.get('/api/v1/queue/status', headers=headers(admin)).status_code == 403
    assert client.post('/api/v1/fs/pick-folder', json={}, headers=headers(admin)).status_code == 403


def test_current_department_events_and_unattributed_records_are_fail_closed(access_lab):
    db, client, actors = access_lab
    admin = actors['atlas', 'ORG_ADMIN']
    request = Request({'type': 'http', 'method': 'GET', 'path': '/api/v1/events/system/recent-activity', 'headers': [], 'query_string': b''})
    request.state.user = {'sub': admin.id, 'org_id': 'atlas', 'role': 'ORG_ADMIN'}
    actor = load_actor(request, db)
    request.state.access_actor, request.state.access_resources = actor, Resources(actor)
    payload = filter_payload(request, {'activity': [{'entity_id': 'unattributed_task', 'description': 'Private'}]})
    assert payload['activity'] == []


def test_tenant_paths_cannot_escape_via_sibling_absolute_or_symlink(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_TENANT_STORAGE_ROOT', str(tmp_path))
    allowed = tenant_workspace('atlas', 'engineering', create=True)
    assert allowed.is_relative_to(tmp_path / 'atlas' / 'departments' / 'engineering')
    with pytest.raises(ValueError):
        tenant_workspace('atlas', 'engineering', tmp_path / 'boreal' / 'shared')
    with pytest.raises(ValueError):
        tenant_workspace('atlas', 'engineering', tmp_path / 'atlas' / 'departments' / 'finance')
    external = tmp_path / 'boreal'; external.mkdir(exist_ok=True)
    (allowed / 'escape').symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError):
        tenant_workspace('atlas', 'engineering', allowed / 'escape')


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows directory junction')
def test_windows_junction_cannot_transfer_tenant_workspace(tmp_path, monkeypatch):
    import os
    import subprocess
    monkeypatch.setenv('PLATFORM_TENANT_STORAGE_ROOT', str(tmp_path))
    workspace = tenant_workspace('atlas', 'engineering', create=True)
    target = tmp_path / 'boreal'
    target.mkdir()
    link = workspace / 'escape'
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                    'New-Item -ItemType Junction -Path $env:TEST_JUNCTION -Target $env:TEST_TARGET '
                    '-ErrorAction Stop | Out-Null'], check=True, timeout=15,
                   env={**os.environ, 'TEST_JUNCTION': str(link), 'TEST_TARGET': str(target)})
    assert link.resolve() == target.resolve()
    with pytest.raises(ValueError):
        tenant_workspace('atlas', 'engineering', link)


def test_operator_can_operate_own_agent_but_not_manage_it(access_lab):
    db, client, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': [], 'query_string': b''})
    request.state.user = {'sub': operator.id, 'org_id': 'atlas', 'role': 'ORG_ADMIN'}
    resources = Resources(load_actor(request, db))
    assert resources.allows('agent', 'atlas_engineering_agent', 2)
    assert not resources.allows('agent', 'atlas_engineering_agent', 3)
    assert not resources.allows('agent', 'atlas_finance_agent', 2)
    response = client.put('/api/v1/agents/atlas_engineering_agent', json={'name': 'No'}, headers=headers(operator))
    assert response.status_code in (403, 404)


def test_unknown_endpoint_requires_explicit_reviewed_permission_entry():
    from backend.security.route_permissions import required_level
    from fastapi import HTTPException
    request = Request({'type': 'http', 'method': 'GET', 'path': '/api/v1/agents/unreviewed', 'headers': [], 'query_string': b''})
    with pytest.raises(HTTPException) as caught:
        required_level(request, 'agents')
    assert caught.value.status_code == 403


def test_engine_admission_uses_current_roles_and_never_admin_cross_department_bypass(access_lab):
    from workflows.agent_scope import require_agent_scope
    from workflows.execution_models import UnauthorizedUserDepartmentError
    db, client, actors = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    admin = actors['atlas', 'ORG_ADMIN']
    with pytest.raises(UnauthorizedUserDepartmentError):
        require_agent_scope(db.get_agent('atlas_finance_agent'), workflow,
                            {'sub': admin.id, 'org_id': 'atlas', 'role': 'ORG_ADMIN'}, db=db)
    member = actors['atlas', 'MEMBER']
    with pytest.raises(UnauthorizedUserDepartmentError):
        require_agent_scope(db.get_agent('atlas_engineering_agent'), workflow,
                            {'sub': member.id, 'org_id': 'atlas', 'role': 'ORG_ADMIN'}, db=db)


def test_department_transfer_cannot_silently_transfer_history(access_lab):
    db, client, actors = access_lab
    response = client.put('/api/v1/agents/atlas_engineering_agent',
        json={'department_id': 'atlas_finance'}, headers=headers(actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 409
    assert db.get_agent('atlas_engineering_agent').department_id == 'atlas_engineering'


@pytest.mark.parametrize('role', ['MEMBER', 'OPERATOR', 'MANAGER'])
def test_all_department_members_can_author_workflows(access_lab, role):
    db, client, actors = access_lab
    user = actors['atlas', role]
    auth = headers(user, department='atlas_engineering')
    context = client.get('/api/v1/workflows/ai/context', headers=auth)
    assert context.status_code == 200, context.text
    assert {d['id'] for d in context.json()['departments']} == {'atlas_engineering'}
    payload = {'name': 'Member-authored', 'department_id': 'atlas_engineering',
               'definition_json': json.dumps({'steps': [{'key': 'work',
                   'agent_id': 'atlas_engineering_agent', 'prompt_template': 'Review.'}]})}
    created = client.post('/api/v1/workflows/', headers=auth, json=payload)
    assert created.status_code == 201, created.text
    workflow_id = created.json()['id']
    assert db.get_workflow(workflow_id).is_active == (role == 'MANAGER')
    if role == 'MEMBER':
        assert client.put(f'/api/v1/workflows/{workflow_id}', headers=auth,
                          json={'is_active': True}).status_code in (403, 404)
        assert client.post(f'/api/v1/workflows/{workflow_id}/execute', headers=auth,
                           json={}).status_code in (403, 404)
        assert not db.get_workflow(workflow_id).is_active
    for department in ('atlas_finance', 'boreal_engineering'):
        denied = client.post('/api/v1/workflows/', headers=auth,
                             json={**payload, 'department_id': department})
        assert denied.status_code in (403, 404)
    db.remove_user_from_department('atlas_engineering', user.id)
    assert client.get('/api/v1/workflows/ai/context', headers=auth).status_code == 403

@pytest.mark.parametrize("kind", ["task.created", "task.completed", "task.delegated",
                                  "approval.required", "chat.message", "execution.tool.end"])
def test_global_events_and_chat_follow_department_of_org_wide_agent_task(access_lab, kind):
    from backend.events.scope import EventScope
    from events import PlatformEvent

    db, client, actors = access_lab
    db.save_agent(AgentConfig(id="shared-agent", name="Shared", description="Fixture",
        system_prompt="Read only.", model="default", organization_id="atlas", allowed_tools=["Read"]))
    execution = db.create_workflow_execution("finance-run", "atlas_finance_workflow", "MANUAL",
        department_id="atlas_finance")
    run = AgentRun("finance-task", "shared-agent", None, "private", TaskStatus.RUNNING,
                   datetime.now(), organization_id="atlas")
    db.save_task_run(run)
    db.save_workflow_step_run(dict(id="finance-step", execution_id=execution.id, step_key="review",
        agent_id=run.agent_id, status="RUNNING", task_run_id=run.run_id, input_data=None,
        output_data=None, input_tokens=0, output_tokens=0, cost_usd=0.0,
        started_at=None, completed_at=None))
    event = PlatformEvent(event_id="fixture", event_type=kind, agent_id=run.agent_id,
                          task_id=run.run_id, payload={"content": "private"}, source="test")
    member = actors["atlas", "MEMBER"]
    admin = actors["atlas", "ORG_ADMIN"]
    assert not EventScope(db, dict(org_id="atlas", user_id=member.id)).allows(event)
    assert EventScope(db, dict(org_id="atlas", user_id=admin.id)).allows(event)
    conv = db.create_agent_session(run.agent_id, task_id=run.run_id, title="Finance confidential")
    path = "/api/v1/chat/" + run.agent_id
    assert conv["id"] not in {item["id"] for item in client.get(
        path + "/sessions", headers=headers(member)).json()["sessions"]}
    assert client.get(path + "/messages", params={"conversation_id": conv["id"]},
                      headers=headers(member)).status_code == 404
    assert client.post(path + "/clear", params={"conversation_id": conv["id"]},
                       headers=headers(member)).status_code in (403, 404)
    assert db.get_conversation(conv["id"]) is not None


def test_reliability_metrics_rows_keep_only_scoped_workflow_ids(access_lab):
    db, _, actors = access_lab
    request = Request({"type": "http", "method": "GET", "path": "/api/v1/workflows/metrics/reliability",
                       "headers": [], "query_string": b""})
    request.state.user = {"sub": actors["atlas", "MEMBER"].id, "org_id": "atlas"}
    actor = load_actor(request, db)
    request.state.access_actor, request.state.access_resources = actor, Resources(actor)
    rows = [{"workflow_id": "atlas_engineering_workflow"}, {"workflow_id": "atlas_finance_workflow"}]
    assert filter_payload(request, {"workflows": rows})["workflows"] == rows[:1]
