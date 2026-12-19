"""Real chat HTTP/SQLite admission with a stopped actual runtime, never inference."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.dependencies import get_optional_runtime_adapter, get_runtime_adapter
from backend.security.runtime_context import RuntimeProjectReads
from backend.security.task_context import require_task_principal
from orchestration.context_reads import memory_rows
from runtime.models import AgentRun, TaskStatus
from runtime_adapter import ClaudeCodeRuntimeAdapter
from starlette.requests import Request
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_memory_source_access import memories
from poc.tests.test_task_read_contexts import task_case, submit, running
from poc.tests.runtime_context_support import context_case, step_record


@pytest.fixture
def chat_case(task_case):
    case = SimpleNamespace(**vars(task_case))
    case.runtime = ClaudeCodeRuntimeAdapter()
    case.runtime._shutting_down = True
    case.client.app.dependency_overrides[get_runtime_adapter] = lambda: case.runtime
    case.client.app.dependency_overrides[get_optional_runtime_adapter] = lambda: case.runtime
    case.peer = case.db.create_user(id='atlas-peer', organization_id='atlas',
        email='peer@atlas.example.test', full_name='Peer', role='OPERATOR', status='ACTIVE')
    case.db.add_user_to_department(department_id='atlas_engineering', user_id=case.peer.id, role='OPERATOR')
    return case


def session(case, task=None, *, user=None, project='shared'):
    payload = {'project_id': project}
    if task:
        payload['task_id'] = task.run_id
    response = case.client.post('/api/v1/chat/' + case.agent_id + '/sessions', json=payload,
        headers=headers(user or case.actors['atlas', 'OPERATOR'], department='atlas_engineering'))
    assert response.status_code == 200, response.text
    return response.json()['session']


def send(case, conversation=None, *, user=None, department='atlas_engineering', **extra):
    payload = {'content': 'Inspect project guidance', **extra}
    if conversation:
        payload['conversation_id'] = conversation['id']
    return case.client.post('/api/v1/chat/' + case.agent_id + '/messages', json=payload,
        headers=headers(user or case.actors['atlas', 'OPERATOR'], department=department))


def request_for(user, department='atlas_engineering'):
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/chat/agent/messages',
        'headers': [(b'x-department-id', department.encode())] if department else [], 'query_string': b''})
    request.state.user = {'sub': user.id, 'org_id': user.organization_id}
    return request


@pytest.mark.parametrize('explicit_session', [False, True])
def test_fresh_chat_captures_identity_before_actual_start_failure(chat_case, explicit_session):
    case = chat_case
    conv = session(case) if explicit_session else None
    if conv:
        history = case.client.get('/api/v1/chat/' + case.agent_id + '/messages',
            params={'conversation_id': conv['id']},
            headers=headers(case.actors['atlas', 'OPERATOR'], department='atlas_engineering'))
        assert history.status_code == 200 and history.json()['messages'] == []
        assert history.json()['tasks'] == []
    response = send(case, conv, project_id='shared', initiator_id=case.peer.id, role='ORG_ADMIN')
    assert response.status_code == 503
    run, = case.db.list_task_runs(agent_id=case.agent_id, status=TaskStatus.FAILED)
    assert run.error == 'Chat dispatch unavailable' and run.ended_at
    context, = case.db.get_task_read_contexts(run.run_id)
    assert context['initiator_id'] == 'atlas_OPERATOR'
    assert context['organization_id'] == 'atlas' and context['department_id'] == 'atlas_engineering'
    assert context['project_id'] == 'shared'
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()
    assert not case.runtime._execution_threads


def test_chat_created_binding_is_used_by_current_runtime_source_reads(chat_case):
    case = chat_case
    conv = session(case)
    assert send(case, conv).status_code == 503
    run = case.db.get_task_run(conv['task_id'])
    run.status = TaskStatus.RUNNING  # Persisted worker state, without starting inference.
    case.db.save_task_run(run)
    reads = RuntimeProjectReads(case.db, run.run_id, run.agent_id, run.project_id)
    assert reads.personal
    assert {row['id'] for row in memory_rows(case.db, 'shared', reads)} == {'public', 'visible'}
    case.db.remove_user_from_department('atlas_engineering', 'atlas_OPERATOR')
    assert memory_rows(case.db, 'shared', reads) == []


@pytest.mark.parametrize('state', [TaskStatus.RUNNING, TaskStatus.WAITING_INPUT, TaskStatus.COMPLETED])
@pytest.mark.parametrize('explicit_session', [False, True])
def test_another_person_cannot_reuse_or_resume_the_bound_task(chat_case, state, explicit_session):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    run.status = state
    case.db.save_task_run(run)
    if state == TaskStatus.WAITING_INPUT:
        case.db.create_interaction({'id': 'owner-question', 'task_id': run.run_id,
            'requester_agent_id': case.agent_id, 'target_approver_id': 'HUMAN_OPERATOR',
            'title': 'Question', 'content': 'Owner clarification', 'interaction_type': 'QUESTION'})
    before = case.db.get_task_read_contexts(run.run_id)
    response = send(case, conv if explicit_session else None, user=case.peer)
    assert response.status_code == 409
    assert case.db.get_task_read_contexts(run.run_id) == before
    assert case.db.get_task_run(run.run_id).status == state
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()
    if state == TaskStatus.WAITING_INPUT:
        assert case.db.get_interaction('owner-question')['status'] == 'PENDING'


def test_same_owner_resume_failure_keeps_question_waiting_and_no_success_event(chat_case):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    run.status = TaskStatus.WAITING_INPUT
    case.db.save_task_run(run)
    case.db.create_interaction({'id': 'waiting-question', 'task_id': run.run_id,
        'requester_agent_id': case.agent_id, 'target_approver_id': 'HUMAN_OPERATOR',
        'title': 'Question', 'content': 'Clarify', 'interaction_type': 'QUESTION'})
    assert send(case, conv).status_code == 503
    assert case.db.get_interaction('waiting-question')['status'] == 'PENDING'
    assert case.db.get_task_run(run.run_id).status == TaskStatus.WAITING_INPUT
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()


def test_unrelated_pending_question_is_not_resolved_from_a_new_session(chat_case):
    case = chat_case
    run = running(case, submit(case))
    run.status = TaskStatus.WAITING_INPUT
    case.db.save_task_run(run)
    case.db.create_interaction({'id': 'other-session-question', 'task_id': run.run_id,
        'requester_agent_id': case.agent_id, 'target_approver_id': 'HUMAN_OPERATOR',
        'title': 'Question', 'content': 'Different conversation', 'interaction_type': 'QUESTION'})
    conv = session(case, user=case.peer)
    assert send(case, conv, user=case.peer).status_code == 503
    assert case.db.get_interaction('other-session-question')['status'] == 'PENDING'
    assert case.db.get_task_run(run.run_id).status == TaskStatus.WAITING_INPUT
    assert case.db.get_task_read_contexts(conv['task_id'])[0]['initiator_id'] == case.peer.id


@pytest.mark.parametrize('change', ['project', 'department', 'disabled', 'demoted'])
def test_scope_and_current_policy_changes_reject_before_chat_writes(chat_case, change):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    kwargs = {}
    if change == 'project':
        kwargs['project_id'] = 'other'
    elif change == 'department':
        # The same admin must still preserve its selected-department binding.
        run = running(case, submit(case, role='ORG_ADMIN'))
        conv = session(case, run, user=case.actors['atlas', 'ORG_ADMIN'])
        kwargs = {'user': case.actors['atlas', 'ORG_ADMIN'], 'department': None}
    else:
        case.db.update_user('atlas_OPERATOR', **({'status': 'DISABLED'} if change == 'disabled'
                                               else {'role': 'MEMBER'}))
    assert send(case, conv, **kwargs).status_code in (401, 403, 404, 409)
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()


@pytest.mark.parametrize('action', ['link', 'activate'])
def test_session_mutations_cannot_adopt_another_principal(chat_case, action):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    case.db.close_agent_session(conv['id'])
    path = '/api/v1/chat/' + case.agent_id + '/sessions'
    payload = {'task_id': run.run_id, 'project_id': 'shared'}
    if action == 'activate':
        path += '/' + conv['id'] + '/activate'
        payload = {}
    response = case.client.post(path, json=payload,
        headers=headers(case.peer, department='atlas_engineering'))
    assert response.status_code == 409
    assert case.db.get_conversation(conv['id'])['status'] == 'CLOSED'


def test_implicit_closed_session_is_not_activated_before_identity_denial(chat_case):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    case.db.close_agent_session(conv['id'])
    assert send(case, user=case.peer).status_code == 409
    assert case.db.get_conversation(conv['id'])['status'] == 'CLOSED'


@pytest.mark.parametrize('legacy', ['task', 'model-session', 'transcript'])
def test_unbound_history_cannot_be_promoted_into_a_new_personal_session(chat_case, legacy):
    case = chat_case
    conv = session(case)
    if legacy == 'task':
        case.db.save_task_run(AgentRun(run_id=conv['task_id'], agent_id=case.agent_id, project_id='shared',
            prompt='Historical task', status=TaskStatus.COMPLETED, created_at=datetime.now(), organization_id='atlas'))
    elif legacy == 'model-session':
        case.db.update_conversation_session(conv['id'], claude_session_id='historical-model-session')
    else:
        case.db.save_task_run(AgentRun(run_id=conv['task_id'], agent_id=case.agent_id, project_id='shared',
            prompt='Historical task', status=TaskStatus.COMPLETED, created_at=datetime.now(), organization_id='atlas'))
        case.db.save_chat_message({'conversation_id': conv['id'], 'agent_id': case.agent_id,
            'task_id': conv['task_id'], 'sender_type': 'ASSISTANT', 'content': 'Historical private context'})
        case.db.delete_task_run(conv['task_id'])
        assert case.db.get_chat_history(case.agent_id)[0]['task_id'] is None
    assert send(case, conv).status_code == 409
    assert case.db.get_task_read_contexts(conv['task_id']) == []


def test_current_principal_guard_accepts_same_owner_but_never_another_user(chat_case):
    case = chat_case
    run = running(case, submit(case))
    owner_request = request_for(case.actors['atlas', 'OPERATOR'])
    assert require_task_principal(case.db, owner_request, run.run_id, project_id='shared').run_id == run.run_id
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as caught:
        require_task_principal(case.db, request_for(case.peer), run.run_id, project_id='shared')
    assert caught.value.status_code == 409


def test_workflow_principal_is_preserved_when_chat_attempts_to_reuse_a_step(chat_case, context_case):
    case = chat_case
    owner = case.actors['atlas', 'OPERATOR']
    request = request_for(owner)
    assert require_task_principal(case.db, request, 'reader', project_id='shared').run_id == 'reader'
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as caught:
        require_task_principal(case.db, request_for(case.peer), 'reader', project_id='shared')
    assert caught.value.status_code == 409


def test_service_chat_captures_no_personal_identity_or_personal_fallback(chat_case, monkeypatch):
    case = chat_case
    monkeypatch.setenv('PLATFORM_API_KEY', 'isolated-chat-service-key')
    monkeypatch.setenv('PLATFORM_API_KEY_ORG_ID', 'atlas')
    auth = {'X-API-Key': 'isolated-chat-service-key'}
    created = case.client.post('/api/v1/chat/' + case.agent_id + '/sessions',
        json={'project_id': 'shared'}, headers=auth)
    assert created.status_code == 200
    conv = created.json()['session']
    response = case.client.post('/api/v1/chat/' + case.agent_id + '/messages',
        json={'content': 'Service task', 'conversation_id': conv['id']}, headers=auth)
    assert response.status_code == 503
    assert case.db.get_task_read_contexts(conv['task_id'])[0]['initiator_id'] is None
    assert send(case, conv).status_code in (404, 409)


def test_operator_cannot_resume_permission_gate_even_without_pending_row(chat_case):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    run.status = TaskStatus.PENDING_APPROVAL
    case.db.save_task_run(run)
    assert send(case, conv).status_code == 404
    assert case.db.get_task_run(run.run_id).status == TaskStatus.PENDING_APPROVAL
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()


def test_missing_noncanonical_conversation_task_is_not_treated_as_fresh(chat_case):
    case = chat_case
    conv = session(case)
    with case.db._get_connection() as connection:
        connection.execute('UPDATE agent_conversations SET task_id=? WHERE id=?',
            ('missing-task-reference', conv['id']))
    assert send(case, conv).status_code == 404
    assert case.db.get_task_run('missing-task-reference') is None


@pytest.mark.parametrize('matches', [False, True])
def test_model_session_must_belong_to_the_bound_task(chat_case, matches):
    case = chat_case
    run = running(case, submit(case))
    run.session_id = 'owned-model-session'
    case.db.save_task_run(run)
    conv = session(case, run)
    case.db.update_conversation_session(conv['id'],
        claude_session_id=run.session_id if matches else 'different-model-session')
    assert send(case, conv).status_code == (503 if matches else 409)
    assert case.db.get_task_run(run.run_id).status == TaskStatus.RUNNING
    assert case.db.get_chat_history(case.agent_id) == [] and case.queue.empty()


@pytest.mark.parametrize('change', ['principal', 'project'])
def test_public_delegation_cannot_inherit_another_principal_or_project(chat_case, change):
    case = chat_case
    run = running(case, submit(case))
    payload = {'target_agent_id': case.agent_id, 'subtask_prompt': 'Inspect project conventions'}
    if change == 'project':
        payload['project_id'] = 'other'
    actor = case.peer if change == 'principal' else case.actors['atlas', 'OPERATOR']
    response = case.client.post('/api/v1/tasks/' + run.run_id + '/delegate', json=payload,
        headers=headers(actor, department='atlas_engineering'))
    assert response.status_code == 409
    assert case.db.get_subtasks(run.run_id) == [] and case.queue.empty()


def test_chat_history_synchronizes_only_its_selected_task(chat_case):
    case = chat_case
    run = running(case, submit(case))
    conv = session(case, run)
    run.status, run.result = TaskStatus.COMPLETED, 'Selected task result'
    case.db.save_task_run(run)
    response = case.client.get('/api/v1/chat/' + case.agent_id + '/messages',
        params={'conversation_id': conv['id']},
        headers=headers(case.actors['atlas', 'OPERATOR'], department='atlas_engineering'))
    assert response.status_code == 200
    assert {row['run_id'] for row in response.json()['tasks']} == {run.run_id}
    assert {row['task_id'] for row in response.json()['messages']} == {run.run_id}
    assert any(row['content'] == 'Selected task result' for row in response.json()['messages'])
