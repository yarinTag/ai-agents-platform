"""Current initiator/source policy through real SQLite, files and supervisor paths."""
import json
from datetime import datetime

import pytest

from backend.security.runtime_context import RuntimeProjectReads, runtime_project_reads
from events import EventBus
from integrations.tool_scopes import execution_context, load_scope, prepare_scope
from orchestration.context_reads import answer_current, memory_rows, store_answer
from orchestration.memory_resolution import resolve_from_memory
from orchestration.project_intelligence import ProjectIntelligence
from orchestration.supervisor_resolver import SupervisorResolver
from runtime.models import AgentRun, TaskStatus
from poc.tests.test_access_policy import access_lab
from poc.tests.test_memory_source_access import memories
from poc.tests.runtime_context_support import context_case, step_record


def access(case, task='reader', agent=None, project='shared'):
    return RuntimeProjectReads(case.db, task, agent or case.agent_id, project)


def change_context(case, **changes):
    context = execution_context(case.db, case.execution.id)
    context.update(changes)
    with case.db._get_connection() as conn:
        conn.execute('UPDATE workflow_execution_tool_contexts SET context_json=? WHERE execution_id=?',
                     (json.dumps(context), case.execution.id))


def test_personal_nonconnector_capture_does_not_create_connector_scope(context_case):
    case = context_case
    context = execution_context(case.db, case.execution.id)
    assert context['initiator_id'] == case.actors['atlas', 'OPERATOR'].id
    assert context['read_context_only'] is True
    prepare_scope(case.db, 'reader', case.execution.id, case.step)
    assert load_scope(case.db, 'reader') is None


def test_current_identity_filters_every_memory_source_and_recent_result(context_case):
    case = context_case
    reads = access(case)
    assert reads.personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', reads)} == {'public', 'visible'}
    result = ProjectIntelligence(case.db, code_indexer=False).retrieve_context(
        'shared', 'database connection protocol', max_items=20, read_access=reads)
    assert any(item['source'] == 'task:visible-source' for item in result['items'])
    assert any(item['type'] == 'DOCS' for item in result['items'])
    assert 'restricted-source-private-result' not in json.dumps(result)
    assert 'restricted-private-content' not in json.dumps(result)


def test_admin_identity_retains_the_frozen_department_read_ceiling(context_case):
    case = context_case
    change_context(case, initiator_id=case.actors['atlas', 'ORG_ADMIN'].id)
    assert {row['id'] for row in memory_rows(case.db, 'shared', access(case))} == {'public', 'visible'}


def test_unscoped_reads_do_not_query_private_docs_or_task_history(context_case):
    case = context_case
    result = ProjectIntelligence(case.db, code_indexer=False).retrieve_context(
        'shared', 'database connection protocol', max_items=20)
    assert result['items'] == []
    assert {row['id'] for row in memory_rows(case.db, 'shared')} == {'public'}


@pytest.mark.parametrize('mutation', ['disabled', 'demoted', 'revoked'])
def test_current_user_revocation_does_not_use_cached_authority(context_case, mutation):
    case = context_case
    reads = access(case)
    assert reads.personal
    user_id = case.actors['atlas', 'OPERATOR'].id
    if mutation == 'disabled':
        case.db.update_user(user_id, status='DISABLED')
    elif mutation == 'demoted':
        case.db.update_user(user_id, role='MEMBER')
    else:
        case.db.remove_user_from_department('atlas_engineering', user_id)
    assert not reads.personal and not reads.allows_project('shared')
    assert memory_rows(case.db, 'shared', reads) == []


@pytest.mark.parametrize('mutation', ['delete', 'quarantine', 'source-change', 'content-change'])
def test_answer_reference_rechecks_content_and_source_before_consumption(context_case, mutation):
    case = context_case
    reads = access(case)
    answer = resolve_from_memory(case.db, 'shared', 'visible private title', read_access=reads)
    assert answer and 'visible-private-content' in answer
    with case.db._get_connection() as conn:
        if mutation == 'delete':
            conn.execute("DELETE FROM task_runs WHERE run_id='visible-source'")
        elif mutation == 'quarantine':
            conn.execute("UPDATE project_memories SET quarantined=1,revision=revision+1 WHERE id='visible'")
        elif mutation == 'source-change':
            conn.execute("UPDATE project_memories SET source_task_id='restricted-source' WHERE id='visible'")
        else:
            conn.execute("UPDATE project_memories SET content='Changed content' WHERE id='visible'")
    assert not answer_current(reads, 'shared', answer)


def test_authorized_answer_is_rejected_after_principal_revocation(context_case):
    case = context_case
    reads = access(case)
    answer = resolve_from_memory(case.db, 'shared', 'visible private title', read_access=reads)
    assert answer_current(reads, 'shared', answer)
    case.db.remove_user_from_department('atlas_engineering', case.actors['atlas', 'OPERATOR'].id)
    assert not answer_current(reads, 'shared', answer)


def test_auto_resolution_rechecks_revocation_after_waiting_for_sqlite_writer(context_case):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    case = context_case
    reads = access(case)
    answer = resolve_from_memory(case.db, 'shared', 'visible private title', read_access=reads)
    assert answer_current(reads, 'shared', answer)
    started = threading.Event()

    def persist():
        started.set()
        return store_answer(case.db, {'task_id': 'reader', 'requester_agent_id': case.agent_id,
            'target_approver_id': 'PROJECT_SHARED_MEMORY', 'title': 'Resolution', 'content': 'Question',
            'status': 'APPROVED', 'resolution_response': answer, 'resolved_by': 'SUPERVISOR_AUTO_RESOLVE'},
            reads, 'shared', answer)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with case.db._get_connection() as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            blocker.execute("UPDATE users SET status='DISABLED' WHERE id=?",
                            (case.actors['atlas', 'OPERATOR'].id,))
            pending = pool.submit(persist)
            assert started.wait(2)
            time.sleep(0.1)
            assert not pending.done(), 'The actual SQLite writer lock must prevent admission.'
            blocker.commit()
        result = pending.result(timeout=5)
    assert result['status'] == 'PENDING' and result['resolution_response'] is None
    assert result['target_approver_id'] == 'HUMAN_OPERATOR'
    assert result['context_data'] == {'reason': 'CURRENT_READ_DENIED'}
    assert all(row['status'] != 'APPROVED' for row in case.db.list_interactions(task_id='reader'))


def test_noncallable_interaction_authorizer_rejects_before_writing(context_case):
    with pytest.raises(TypeError):
        context_case.db.create_interaction({}, authorize=True)
    assert context_case.db.list_interactions(task_id='reader') == []


def test_frozen_principal_cannot_silently_change_mid_read(context_case):
    case = context_case
    reads = access(case)
    change_context(case, initiator_id=case.actors['atlas', 'ORG_ADMIN'].id)
    assert not reads.allows_project('shared')
    assert access(case).personal  # A fresh server read sees the separate new binding.


@pytest.mark.parametrize('updates', [
    {'initiator_id': ''}, {'initiator_id': 'missing'}, {'organization_id': 'boreal'},
    {'department_id': 'atlas_finance'}, {'workflow_revision': True},
])
def test_invalid_frozen_binding_never_falls_back_to_shared_reads(context_case, updates):
    change_context(context_case, **updates)
    assert memory_rows(context_case.db, 'shared', access(context_case)) == []


def test_service_and_unbound_tasks_keep_only_legacy_shared_memory(context_case):
    case = context_case
    change_context(case, initiator_id=None)
    service = access(case)
    assert not service.personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', service)} == {'public'}
    with case.db._get_connection() as conn:
        conn.execute("DELETE FROM workflow_step_runs WHERE task_run_id='reader'")
    legacy = access(case)
    assert not legacy.personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', legacy)} == {'public'}
    assert not legacy.allows_task('shared', 'visible-source')


@pytest.mark.parametrize('task,agent,project', [
    ('missing', 'atlas_engineering_agent', 'shared'),
    ('reader', 'atlas_finance_agent', 'shared'),
    ('reader', 'atlas_engineering_agent', 'other'),
    ('foreign-source', 'boreal_engineering_agent', 'shared'),
])
def test_reader_task_agent_project_and_tenant_must_match(context_case, task, agent, project):
    assert not access(context_case, task, agent, project).allows_project(project)


@pytest.mark.parametrize('status', ['CANCELLED', 'FAILED', 'COMPLETED', 'WAITING_APPROVAL'])
def test_execution_lifecycle_blocks_context(context_case, status):
    case = context_case
    reads = access(case)
    case.db.update_workflow_execution(case.execution.id, status=status)
    assert memory_rows(case.db, 'shared', reads) == []


@pytest.mark.parametrize('status', [TaskStatus.CANCELLED, TaskStatus.FAILED, TaskStatus.COMPLETED, TaskStatus.QUEUED])
def test_reader_task_lifecycle_blocks_context(context_case, status):
    case = context_case
    reads = access(case)
    task = case.db.get_task_run('reader')
    task.status = status
    case.db.save_task_run(task)
    assert memory_rows(case.db, 'shared', reads) == []


def test_ambiguous_lineage_is_rejected_instead_of_choosing_first_origin(context_case):
    case = context_case
    second = case.db.create_workflow_execution('second-execution', case.workflow.id, 'MANUAL',
        department_id='atlas_engineering')
    step_record(case.db, second.id, 'reader', case.agent_id, identifier='second-step')
    assert len(case.db.get_task_workflow_contexts('reader')) == 2
    assert memory_rows(case.db, 'shared', access(case)) == []


def test_ambiguous_source_is_hidden_by_both_http_and_runtime(context_case):
    from poc.tests.test_access_policy import headers
    case = context_case
    for index in range(2):
        execution = case.db.create_workflow_execution('source-origin-' + str(index), case.workflow.id,
            'MANUAL', department_id='atlas_engineering')
        step_record(case.db, execution.id, 'visible-source', case.agent_id, identifier='source-step-' + str(index))
    assert {row['id'] for row in memory_rows(case.db, 'shared', access(case))} == {'public'}
    response = case.client.get('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'OPERATOR']))
    assert response.status_code == 200
    assert {row['id'] for row in response.json()} == {'public'}


def test_delegated_task_inherits_one_server_binding_but_keeps_own_identity(context_case):
    case = context_case
    case.db.save_task_run(AgentRun(run_id='child', agent_id=case.agent_id, project_id='shared',
        prompt='Child', status=TaskStatus.RUNNING, created_at=datetime.now(),
        parent_task_id='reader', root_task_id='reader', organization_id='atlas'))
    assert access(case, task='child').personal
    child = case.db.get_task_run('child')
    child.root_task_id = 'child'  # Recursive lineage queries terminate on cycles.
    case.db.save_task_run(child)
    assert len(case.db.get_task_workflow_contexts('child')) == 1


def test_supervisor_reads_authorized_source_and_persists_real_resolution(context_case):
    case = context_case
    bus = EventBus()
    queue, unsubscribe = bus.subscribe()
    try:
        resolver = SupervisorResolver(case.db, event_bus=bus,
            project_intelligence=ProjectIntelligence(case.db, code_indexer=False),
            context_provider=runtime_project_reads(case.db))
        result = resolver.resolve_or_escalate_question('reader', case.agent_id, 'visible private title', project_id='shared')
        assert result['status'] == 'AUTO_RESOLVED' and 'visible-private-content' in result['answer']
        interaction = case.db.get_interaction(result['interaction_id'])
        assert interaction['status'] == 'APPROVED'
        assert queue.get_nowait().event_type == 'approval.auto_resolved'
    finally:
        unsubscribe()


def test_intelligence_human_requirement_cannot_be_bypassed_by_legacy_fallback(context_case):
    case = context_case
    case.db.create_project_memory({'id': 'destructive', 'project_id': 'shared', 'category': 'ADR',
        'title': 'database migration convention', 'content': 'Reviewed database migration guidance.'})
    resolver = SupervisorResolver(case.db,
        project_intelligence=ProjectIntelligence(case.db, code_indexer=False),
        context_provider=runtime_project_reads(case.db))
    result = resolver.resolve_or_escalate_question('reader', case.agent_id,
        'database migration convention drop table', project_id='shared')
    assert result['status'] != 'AUTO_RESOLVED'
    assert result['target_approver'] == 'HUMAN_OPERATOR'
    assert case.db.get_interaction(result['interaction_id'])['status'] == 'PENDING'
