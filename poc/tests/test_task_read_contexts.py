"""Normal HTTP admission, real memory queue and SQLite; no execution/service fakes."""
import json
import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.dependencies import get_task_queue_publisher, get_optional_runtime_adapter
from backend.queue.broker import MessageBroker, QUEUE_STANDARD
from backend.queue.publisher import TaskQueuePublisher
from backend.security.runtime_context import RuntimeProjectReads
from orchestration.context_reads import memory_rows
from orchestration.project_intelligence import ProjectIntelligence
from orchestration.supervisor_resolver import SupervisorResolver
from backend.security.runtime_context import runtime_project_reads
from events import EventBus
from persistence import DatabaseManager
from runtime.models import AgentRun, TaskStatus
from runtime_adapter import ClaudeCodeRuntimeAdapter
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_memory_source_access import memories
from poc.tests.runtime_context_support import context_case, step_record


@pytest.fixture
def task_case(memories, monkeypatch):
    monkeypatch.setenv('PLATFORM_QUEUE_MODE', 'memory')
    case = SimpleNamespace(**vars(memories))
    case.broker = MessageBroker()
    publisher = TaskQueuePublisher(case.broker)
    case.client.app.dependency_overrides[get_task_queue_publisher] = lambda: publisher
    case.agent_id = 'atlas_engineering_agent'
    return case


def submit(case, *, role='OPERATOR', **changes):
    payload = {'agent_id': case.agent_id, 'project_id': 'shared',
        'prompt': 'Inspect the project documentation', 'use_queue': True, **changes}
    return case.client.post('/api/v1/tasks/', json=payload,
        headers=headers(case.actors['atlas', role], department='atlas_engineering'))


def running(case, response):
    assert response.status_code == 201, response.text
    run = case.db.get_task_run(response.json()['run_id'])
    run.status = TaskStatus.RUNNING
    case.db.save_task_run(run)
    return run


def reads(case, task):
    return RuntimeProjectReads(case.db, task.run_id, task.agent_id, task.project_id)


def test_normal_http_queue_capture_filters_sources_without_personal_queue_claims(task_case):
    case = task_case
    run = running(case, submit(case, initiator_id='atlas_ORG_ADMIN',
        input_data={'initiator_id': 'atlas_ORG_ADMIN', 'role': 'ORG_ADMIN'}))
    context, = case.db.get_task_read_contexts(run.run_id)
    assert context['initiator_id'] == case.actors['atlas', 'OPERATOR'].id
    assert context['department_id'] == 'atlas_engineering'
    payload = case.broker._fallback_queues[QUEUE_STANDARD].get_nowait()[2]
    assert payload['task_id'] == run.run_id
    assert 'initiator_id' not in payload and not payload['metadata']
    assert reads(case, run).personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', reads(case, run))} == {'public', 'visible'}


def test_admin_keeps_selected_department_ceiling(task_case):
    case = task_case
    run = running(case, submit(case, role='ORG_ADMIN'))
    assert reads(case, run).personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', reads(case, run))} == {'public', 'visible'}


def test_normal_http_task_reaches_real_supervisor_resolution_and_persisted_event(task_case):
    case = task_case
    run = running(case, submit(case))
    bus = EventBus()
    queue, unsubscribe = bus.subscribe()
    try:
        resolver = SupervisorResolver(case.db, event_bus=bus,
            project_intelligence=ProjectIntelligence(case.db, code_indexer=False),
            context_provider=runtime_project_reads(case.db))
        result = resolver.resolve_or_escalate_question(run.run_id, run.agent_id,
            'visible private title', project_id=run.project_id)
        assert result['status'] == 'AUTO_RESOLVED'
        assert 'visible-private-content' in result['answer']
        assert 'restricted-private-content' not in result['answer']
        saved = case.db.get_interaction(result['interaction_id'])
        assert saved['status'] == 'APPROVED'
        assert 'visible-private-content' in saved['resolution_response']
        assert queue.get_nowait().event_type == 'approval.auto_resolved'
    finally:
        unsubscribe()


@pytest.mark.parametrize('change', ['disabled', 'demoted', 'membership'])
def test_current_revocation_denies_existing_reader(task_case, change):
    case = task_case
    run = running(case, submit(case))
    access = reads(case, run)
    assert access.personal
    user = case.actors['atlas', 'OPERATOR']
    if change == 'disabled':
        case.db.update_user(user.id, status='DISABLED')
    elif change == 'demoted':
        case.db.update_user(user.id, role='MEMBER')
    else:
        case.db.remove_user_from_department('atlas_engineering', user.id)
    assert not access.personal and not access.allows_project('shared')
    assert memory_rows(case.db, 'shared', access) == []


def test_checkpoint_and_database_reopen_retain_the_binding(task_case):
    case = task_case
    run = running(case, submit(case))
    run.events = [{'type': 'progress', 'initiator_id': 'atlas_ORG_ADMIN'}]
    run.structured_result = {'initiator_id': 'atlas_ORG_ADMIN'}
    case.db.save_task_run(run)
    reopened = DatabaseManager(str(case.db.db_path))
    assert reopened.get_task_read_contexts(run.run_id) == case.db.get_task_read_contexts(run.run_id)
    assert RuntimeProjectReads(reopened, run.run_id, run.agent_id, run.project_id).personal


@pytest.mark.parametrize('field,value', [('initiator_id', 'atlas_ORG_ADMIN'),
    ('department_id', 'atlas_finance'), ('project_id', 'other')])
def test_binding_reassignment_is_rejected(task_case, field, value):
    case = task_case
    response = submit(case)
    assert response.status_code == 201
    task_id = response.json()['run_id']
    context, = case.db.get_task_read_contexts(task_id)
    case.db.bind_task_read_context(context, authorize=lambda: True)
    with pytest.raises(PermissionError):
        case.db.bind_task_read_context({**context, field: value}, authorize=lambda: True)
    assert case.db.get_task_read_contexts(task_id) == [context]


def test_database_trigger_prevents_in_place_rebinding_and_task_delete_cascades(task_case):
    case = task_case
    run = running(case, submit(case))
    with pytest.raises(sqlite3.IntegrityError, match='immutable'):
        with case.db._get_connection() as connection:
            connection.execute("UPDATE task_read_contexts SET context_json='{}' WHERE task_id=?", (run.run_id,))
    case.db.delete_task_run(run.run_id)
    assert case.db.get_task_read_contexts(run.run_id) == []


def test_delegated_child_inherits_exact_project_and_cycles_terminate(task_case):
    case = task_case
    root = running(case, submit(case))
    child = AgentRun(run_id='child', agent_id=root.agent_id, project_id='shared',
        prompt='Child', status=TaskStatus.RUNNING, created_at=datetime.now(),
        organization_id='atlas', parent_task_id=root.run_id, root_task_id=root.run_id)
    case.db.save_task_run(child)
    assert reads(case, child).personal
    child.parent_task_id = child.run_id
    case.db.save_task_run(child)
    assert reads(case, child).personal
    child.project_id = 'other'
    case.db.save_task_run(child)
    assert not reads(case, child).allows_project('other')


def test_two_standalone_origins_are_denied_even_for_the_same_principal(task_case):
    case = task_case
    first, second = running(case, submit(case)), running(case, submit(case))
    child = AgentRun(run_id='ambiguous-child', agent_id=first.agent_id, project_id='shared',
        prompt='Child', status=TaskStatus.RUNNING, created_at=datetime.now(), organization_id='atlas',
        parent_task_id=first.run_id, root_task_id=second.run_id)
    case.db.save_task_run(child)
    assert len(case.db.get_task_read_contexts(child.run_id)) == 2
    assert not reads(case, child).allows_project('shared')


def test_workflow_and_standalone_origins_cannot_choose_a_favorable_binding(task_case, context_case):
    case = task_case
    run = running(case, submit(case))
    step_record(case.db, context_case.execution.id, run.run_id, case.agent_id, identifier='mixed-step')
    assert not reads(case, run).allows_project('shared')
    response = case.client.get('/api/v1/tasks/' + run.run_id,
        headers=headers(case.actors['atlas', 'OPERATOR']))
    assert response.status_code == 404


@pytest.mark.parametrize('authorize', [None, False, 'not-callable'])
def test_invalid_authorizer_rejects_before_context_write(task_case, authorize):
    case = task_case
    run = running(case, submit(case))
    context, = case.db.get_task_read_contexts(run.run_id)
    with pytest.raises(TypeError):
        case.db.bind_task_read_context(context, authorize=authorize)


def test_failed_current_authorizer_cannot_create_or_replace_binding(task_case):
    case = task_case
    response = submit(case)
    context, = case.db.get_task_read_contexts(response.json()['run_id'])
    with pytest.raises(PermissionError):
        case.db.bind_task_read_context(context, authorize=lambda: False)
    assert case.db.get_task_read_contexts(context['task_id']) == [context]


def test_revocation_during_writer_wait_cannot_capture_a_personal_context(task_case):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException
    from starlette.requests import Request
    from backend.security.task_context import bind_task_context
    case = task_case
    run = AgentRun(run_id='lock-wait', agent_id=case.agent_id, project_id='shared',
        prompt='Reader', status=TaskStatus.QUEUED, created_at=datetime.now(), organization_id='atlas')
    case.db.save_task_run(run)
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/tasks',
        'headers': [(b'x-department-id', b'atlas_engineering')], 'query_string': b''})
    request.state.user = {'sub': 'atlas_OPERATOR', 'org_id': 'atlas'}
    started = threading.Event()

    def capture():
        started.set()
        bind_task_context(case.db, request, run)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with case.db._get_connection() as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            blocker.execute("UPDATE users SET status='DISABLED' WHERE id='atlas_OPERATOR'")
            pending = pool.submit(capture)
            assert started.wait(2)
            time.sleep(0.1)
            assert not pending.done()
            blocker.commit()
        with pytest.raises(HTTPException) as caught:
            pending.result(timeout=5)
    assert caught.value.status_code == 401
    assert case.db.get_task_read_contexts(run.run_id) == []


def test_queue_failure_retains_binding_and_marks_prepared_task_failed(task_case, monkeypatch):
    case = task_case
    monkeypatch.setenv('PLATFORM_QUEUE_MODE', 'unsupported-transport')
    response = submit(case)
    assert response.status_code == 503
    run, = case.db.list_task_runs(agent_id=case.agent_id, status=TaskStatus.FAILED)
    assert run.error == 'Queue dispatch unavailable' and run.ended_at
    assert case.db.get_task_read_contexts(run.run_id)[0]['initiator_id'] == 'atlas_OPERATOR'
    assert not reads(case, run).allows_project('shared')


def test_direct_runtime_failure_occurs_after_durable_capture_without_starting_worker(task_case):
    case = task_case
    adapter = ClaudeCodeRuntimeAdapter()
    adapter._shutting_down = True
    case.client.app.dependency_overrides[get_optional_runtime_adapter] = lambda: adapter
    response = submit(case, use_queue=False)
    assert response.status_code == 503
    run, = case.db.list_task_runs(agent_id=case.agent_id, status=TaskStatus.FAILED)
    assert run.error == 'Runtime dispatch unavailable' and run.ended_at
    assert case.db.get_task_read_contexts(run.run_id)[0]['initiator_id'] == 'atlas_OPERATOR'
    assert not adapter._execution_threads


def test_service_binding_stays_legacy_only(task_case, monkeypatch):
    case = task_case
    monkeypatch.setenv('PLATFORM_API_KEY', 'isolated-task-context-service-key')
    monkeypatch.setenv('PLATFORM_API_KEY_ORG_ID', 'atlas')
    response = case.client.post('/api/v1/tasks/', headers={'X-API-Key': 'isolated-task-context-service-key'},
        json={'agent_id': case.agent_id, 'project_id': 'shared', 'prompt': 'Service', 'use_queue': True})
    run = running(case, response)
    assert case.db.get_task_read_contexts(run.run_id)[0]['initiator_id'] is None
    assert not reads(case, run).personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', reads(case, run))} == {'public'}


@pytest.mark.parametrize('change', [{'version': True}, {'initiator_id': ''},
    {'organization_id': 'boreal'}, {'agent_id': 'atlas_finance_agent'}])
def test_malformed_or_mismatched_persisted_context_never_falls_back(task_case, change):
    case = task_case
    run = running(case, submit(case))
    access = reads(case, run)
    context, = case.db.get_task_read_contexts(run.run_id)
    with case.db._get_connection() as connection:
        connection.execute('DROP TRIGGER task_read_contexts_immutable')
        connection.execute('UPDATE task_read_contexts SET context_json=? WHERE task_id=?',
            (json.dumps({**context, **change}), run.run_id))
    assert not access.allows_project('shared')
    assert not reads(case, run).allows_project('shared')
