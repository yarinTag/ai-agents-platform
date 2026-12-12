"""Workflow control contracts, using SQLite and the registered FastAPI routes."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest
from backend.dependencies import get_workflow_engine
from poc.tests.test_access_policy import access_lab, headers
from runtime.models import AgentRun, TaskStatus
from workflows.cancellation import admit_step, finish_execution
from workflows.engine import WorkflowEngine, compute_execution_hash
from workflows.sandbox import SandboxManager


def test_cancel_queued_workflow_is_scoped_idempotent_and_prevents_admission(access_lab, tmp_path):
    db, client, actors = access_lab
    workflow_id = 'atlas_engineering_workflow'
    execution = db.create_workflow_execution(
        'cancel-queued', workflow_id, 'MANUAL', department_id='atlas_engineering', status='QUEUED',
    )
    path = f'/api/v1/workflows/executions/{execution.id}'
    operator = actors['atlas', 'OPERATOR']
    operator_headers = headers(operator)
    member_headers = headers(actors['atlas', 'MEMBER'])
    assert client.get(path, headers=operator_headers).json()['can_cancel'] is True
    assert client.get(path, headers=member_headers).json()['can_cancel'] is False
    list_path = '/api/v1/workflows/executions'
    operator_row, = client.get(list_path, headers=operator_headers).json()
    member_row, = client.get(list_path, headers=member_headers).json()
    assert operator_row['can_cancel'] and not operator_row['can_rerun']
    assert not member_row['can_cancel'] and not member_row['can_rerun']
    assert client.post(f'{path}/cancel', headers=member_headers).status_code in (403, 404)
    assert client.post(f'{path}/cancel', headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404

    response = client.post(f'{path}/cancel', headers=operator_headers)
    assert response.status_code == 200
    cancelled = response.json()
    assert cancelled['status'] == 'CANCELLED'
    assert cancelled['completed_at'] is not None
    operator_row, = client.get(list_path, headers=operator_headers).json()
    assert operator_row['status'] == 'CANCELLED' and not operator_row['can_cancel'] and operator_row['can_rerun']
    repeated = client.post(f'{path}/cancel', headers=operator_headers).json()
    assert repeated['completed_at'] == cancelled['completed_at']
    with db._get_connection() as connection:
        audit = connection.execute("SELECT actor FROM audit_logs WHERE entity_id=? AND action='workflow_cancelled'",
                                   (execution.id,)).fetchall()
    assert [row['actor'] for row in audit] == [operator.id]

    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    result = engine.execute_workflow(workflow_id, execution_id=execution.id,
                                     user_context={'sub': operator.id, 'org_id': 'atlas'})
    assert result.status == 'CANCELLED'
    assert list(sandbox.base_dir.iterdir()) == []
    assert db.update_workflow_execution(execution.id, status='FAILED').status == 'CANCELLED'


def test_cancel_and_queued_admission_cannot_both_win(access_lab):
    db, client, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    execution = db.create_workflow_execution(
        'cancel-race', 'atlas_engineering_workflow', 'MANUAL',
        department_id='atlas_engineering', status='QUEUED',
    )
    gate = Barrier(2)

    def cancel():
        gate.wait(timeout=5)
        return db.request_workflow_cancellation(execution.id, 'atlas', operator.id)

    def claim():
        gate.wait(timeout=5)
        return db.update_workflow_execution(execution.id, expected_statuses=('QUEUED',), status='RUNNING')

    with ThreadPoolExecutor(max_workers=2) as worker:
        cancelled_job, claimed_job = worker.submit(cancel), worker.submit(claim)
        cancelled, claimed = cancelled_job.result(timeout=8), claimed_job.result(timeout=8)
    assert (cancelled is None) != (claimed is None)
    assert db.get_workflow_execution(execution.id).status == ('CANCELLED' if cancelled else 'RUNNING')

    waiting = db.create_workflow_execution(
        'cancel-waiting', execution.workflow_id, 'MANUAL', department_id='atlas_engineering', status='WAITING_APPROVAL',
    )
    response = client.post(f'/api/v1/workflows/executions/{waiting.id}/cancel', headers=headers(operator))
    assert response.status_code == 409
    assert db.get_workflow_execution(waiting.id).status == 'WAITING_APPROVAL'


def test_active_workflow_stops_admitting_steps_and_requires_cleanup_before_cancelled(access_lab):
    db, client, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    execution = db.create_workflow_execution(
        'active-stop', 'atlas_engineering_workflow', 'MANUAL',
        department_id='atlas_engineering', status='RUNNING',
    )

    def task_and_step(suffix):
        task = AgentRun('wf_task_' + suffix, 'atlas_engineering_agent', None, 'Scoped step',
                        TaskStatus.RUNNING, datetime.now(), organization_id='atlas')
        step = dict(id='step-' + suffix, execution_id=execution.id, step_key=suffix,
                    agent_id=task.agent_id, status='RUNNING', task_run_id=task.run_id,
                    input_data=None, output_data=None, input_tokens=0, output_tokens=0,
                    cost_usd=0.0, started_at=None, completed_at=None)
        return task, step

    task, step = task_and_step('admitted')
    assert admit_step(db, task, step)
    path = f'/api/v1/workflows/executions/{execution.id}'
    first = client.post(f'{path}/cancel', headers=headers(operator))
    assert first.status_code == 202
    assert first.json()['status'] == 'CANCELLING' and first.json()['completed_at'] is None
    assert client.post(f'{path}/cancel', headers=headers(operator)).status_code == 202
    late_task, late_step = task_and_step('late')
    assert not admit_step(db, late_task, late_step)
    assert db.get_task_run(late_task.run_id) is None
    assert db.update_workflow_execution(execution.id, status='COMPLETED').status == 'CANCELLING'
    assert finish_execution(db, None, execution.id, True, status='FAILED').status == 'CANCELLING'

    task.status = TaskStatus.CANCELLED
    db.save_task_run(task)
    db.save_workflow_step_run({**step, 'status': 'CANCELLED'})
    assert finish_execution(db, None, execution.id, False, status='FAILED').status == 'CANCELLING'
    ended = finish_execution(db, None, execution.id, True, status='FAILED', total_input_tokens=9)
    assert ended.status == 'CANCELLED' and ended.completed_at is not None
    assert ended.total_input_tokens == 9
    with db._get_connection() as conn:
        events = conn.execute("SELECT actor FROM audit_logs WHERE entity_id=? AND action='workflow_cancel_requested'",
                              (execution.id,)).fetchall()
    assert [event['actor'] for event in events] == [operator.id]


def test_rerun_dispatches_new_manual_execution_with_current_revision_and_stored_input(access_lab, tmp_path):
    db, client, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    workflow = db.get_workflow('atlas_engineering_workflow')
    payload = {'request': 'original input'}
    source = db.create_workflow_execution(
        'rerun-source', workflow.id, 'MANUAL', trigger_payload=json.dumps(payload),
        department_id=workflow.department_id, status='COMPLETED',
    )
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    client.app.dependency_overrides[get_workflow_engine] = lambda: WorkflowEngine(db, sandbox_manager=sandbox)
    current = db.update_workflow(workflow.id, description='Current revision of the workflow.')

    path = f'/api/v1/workflows/executions/{source.id}/rerun'
    before = {'expected_revision': workflow.revision}
    assert client.post(path, headers=headers(operator), json=before).status_code == 409
    options = {'expected_revision': current.revision}
    assert client.post(path, headers=headers(actors['atlas', 'MEMBER']), json=options).status_code in (403, 404)
    response = client.post(path, headers=headers(operator), json=options)
    assert response.status_code == 202
    new_run = db.get_workflow_execution(response.json()['id'])
    assert new_run.id != source.id and new_run.status == 'COMPLETED'
    assert new_run.trigger_type == 'MANUAL'
    assert json.loads(new_run.trigger_payload) == payload
    assert new_run.payload_hash == compute_execution_hash(workflow.id, payload, current.revision)
    assert db.get_workflow_execution(source.id).status == 'COMPLETED'


def test_stale_manual_queued_revision_cannot_allocate_sandbox(access_lab, tmp_path):
    db, _, actors = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    payload = {'value': 1}
    execution = db.create_workflow_execution(
        'stale-manual-queue', workflow.id, 'MANUAL', trigger_payload=json.dumps(payload),
        department_id=workflow.department_id, status='QUEUED',
        payload_hash=compute_execution_hash(workflow.id, payload, workflow.revision),
    )
    db.update_workflow(workflow.id, description='New revision after the queue message.')
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    with pytest.raises(ValueError, match='revision or input changed'):
        engine.execute_workflow(workflow.id, execution_id=execution.id, trigger_payload=payload,
                                user_context={'sub': actors['atlas', 'OPERATOR'].id, 'org_id': 'atlas'})
    assert db.get_workflow_execution(execution.id).status == 'QUEUED'
    assert list(sandbox.base_dir.iterdir()) == []
