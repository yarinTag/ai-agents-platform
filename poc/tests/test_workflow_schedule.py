"""Workflow cron admission against real scoped HTTP routes and SQLite receipts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import sqlite3

import pytest

from backend.scheduler.expressions import calculate_next_run
from poc.tests.test_access_policy import access_lab, headers
from storage.workflow_schedule import claim_dispatch, lease_publications, publication_confirmed, read_dispatch, reserve_due
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager


def _enable_schedule(access_lab):
    db, client, actors = access_lab
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, cron_expression='* * * * *')
    path = f'/api/v1/workflows/{workflow.id}/schedule'
    manager = actors['atlas', 'MANAGER']
    settings = {'enabled': True, 'expected_revision': workflow.revision}
    assert client.get(path, headers=headers(manager)).json()['enabled'] is False
    assert client.put(path, headers=headers(actors['boreal', 'ORG_ADMIN']), json=settings).status_code == 404
    assert client.put(path, headers=headers(actors['atlas', 'OPERATOR']), json=settings).status_code == 404
    assert client.put(path, headers=headers(manager), json={**settings, 'expected_revision': 1}).status_code == 409
    enabled = client.put(path, headers=headers(manager), json=settings)
    assert enabled.status_code == 200
    assert enabled.json()['enabled'] is True
    assert client.put(path, headers=headers(manager), json=settings).json() == enabled.json()
    return workflow, path, manager, datetime.fromisoformat(enabled.json()['next_run_at'])


def test_workflow_schedule_reserves_once_and_retries_same_delivery(access_lab):
    db, client, _ = access_lab
    workflow, path, manager, slot = _enable_schedule(access_lab)
    with ThreadPoolExecutor(max_workers=2) as pool:
        polls = [pool.submit(reserve_due, db, slot, calculate_next_run) for _ in range(2)]
        for poll in polls:
            poll.result(timeout=10)
    delivery, = lease_publications(db, slot)
    assert lease_publications(db, slot) == []
    next_slot = slot + timedelta(minutes=1)
    reserve_due(db, next_slot, calculate_next_run)
    assert client.get(path, headers=headers(manager)).json()['last_status'] == 'SKIPPED_BUSY'
    retry, = lease_publications(db, next_slot)
    assert delivery.execution_id == retry.execution_id
    publication_confirmed(db, delivery)
    latest, = lease_publications(db, next_slot + timedelta(minutes=1))
    publication_confirmed(db, latest)
    assert lease_publications(db, next_slot + timedelta(minutes=3)) == []
    assert read_dispatch(db, workflow, delivery.execution_id) == (
        {'scheduled_at': slot.isoformat()}, {'sub': manager.id, 'org_id': 'atlas'})
    assert claim_dispatch(db, workflow, delivery.execution_id, 'scoped-hash') is True
    assert claim_dispatch(db, workflow, delivery.execution_id, 'scoped-hash') is False
    assert db.get_workflow_execution(delivery.execution_id).status == 'RUNNING'


def test_workflow_schedule_skips_while_an_execution_waits_for_input(access_lab):
    db, client, _ = access_lab
    workflow, path, manager, slot = _enable_schedule(access_lab)
    execution = db.create_workflow_execution(
        'waiting-execution', workflow.id, 'MANUAL', department_id=workflow.department_id,
        status='WAITING_INPUT',
    )

    reserve_due(db, slot, calculate_next_run)

    schedule = client.get(path, headers=headers(manager)).json()
    assert schedule['last_status'] == 'SKIPPED_BUSY'
    assert schedule['last_slot'] == slot.isoformat()
    assert lease_publications(db, slot) == []
    assert [row.id for row in db.list_workflow_executions(workflow_id=workflow.id)] == [execution.id]


def test_scheduled_resource_admission_rolls_back_to_queued_on_acquisition_failure(access_lab, tmp_path):
    db, _, _ = access_lab
    db.update_workflow('atlas_engineering_workflow', definition_json='{"lock_key":"cron-resource","steps":[]}')
    workflow, _, _, slot = _enable_schedule(access_lab)
    reserve_due(db, slot, calculate_next_run)
    delivery, = lease_publications(db, slot)
    engine = WorkflowEngine(db, sandbox_manager=SandboxManager(str(tmp_path / 'sandbox')))
    with db._get_connection() as con:
        con.execute("""CREATE TRIGGER interrupt_acquisition BEFORE INSERT ON workflow_resource_locks
            BEGIN SELECT RAISE(ABORT, 'Interrupted resource acquisition'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='Interrupted resource acquisition'):
        engine.execute_workflow(workflow.id, execution_id=delivery.execution_id, trigger_type='CRON')
    assert db.get_workflow_execution(delivery.execution_id).status == 'QUEUED'
    assert list(engine.sandbox_manager.base_dir.iterdir()) == []
    with db._get_connection() as con:
        assert con.execute('SELECT count(*) FROM workflow_resource_locks').fetchone()[0] == 0
        con.execute('DROP TRIGGER interrupt_acquisition')
    assert engine.execute_workflow(workflow.id, execution_id=delivery.execution_id, trigger_type='CRON').status == 'COMPLETED'


@pytest.mark.parametrize('invalidate', ['revision', 'principal', 'disable'])
def test_workflow_schedule_refuses_stale_authority(access_lab, tmp_path, invalidate):
    db, client, _ = access_lab
    workflow, path, manager, slot = _enable_schedule(access_lab)
    reserve_due(db, slot, calculate_next_run)
    delivery, = lease_publications(db, slot)
    engine = WorkflowEngine(db, sandbox_manager=SandboxManager(str(tmp_path / 'sandbox')))
    with pytest.raises(ValueError, match='verified trigger admission'):
        engine.execute_workflow(workflow.id, execution_id=delivery.execution_id)
    if invalidate == 'revision':
        db.update_workflow(workflow.id, name='New revision')
    elif invalidate == 'principal':
        with db._get_connection() as conn:
            conn.execute("UPDATE users SET status='SUSPENDED' WHERE id=?", (manager.id,))
            conn.commit()
    else:
        response = client.put(path, headers=headers(manager), json={'enabled': False, 'expected_revision': workflow.revision})
        assert response.status_code == 200
        assert response.json()['enabled'] is False
        assert db.get_workflow_execution(delivery.execution_id).status == 'CANCELLED'
    with pytest.raises(ValueError, match='current schedule authority'):
        engine.execute_workflow(workflow.id, trigger_type='CRON', execution_id=delivery.execution_id)
    with pytest.raises(ValueError, match='authority changed'):
        claim_dispatch(db, workflow, delivery.execution_id, 'stale-hash')
    assert list(engine.sandbox_manager.base_dir.iterdir()) == []
