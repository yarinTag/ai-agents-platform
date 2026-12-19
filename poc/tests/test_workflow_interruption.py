"""Real SQLite crash recovery with independently signed, single-use observations."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from poc.tests.test_access_policy import access_lab
from runtime.models import AgentRun, TaskStatus
from storage.workflow_interruption import RecoveryDenied, recover
from storage.workflow_resource_locks import acquire_running, begin_resource_dispatch
from workflows.cancellation import admit_step


@pytest.fixture
def interrupted(access_lab):
    db, _, _ = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    db.create_workflow_execution('lost', workflow.id, 'MANUAL',
                                 department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, 'lost', 'resource')
    assert begin_resource_dispatch(db, workflow, 'lost', 'resource')
    now = datetime.now()
    task = AgentRun('producer', 'atlas_engineering_agent', None, 'private', TaskStatus.RUNNING,
                    now, started_at=now, organization_id='atlas')
    assert admit_step(db, task, dict(id='step', execution_id='lost', step_key='producer',
        agent_id=task.agent_id, status='RUNNING', task_run_id=task.run_id, input_data='private',
        output_data=None, input_tokens=0, output_tokens=0, cost_usd=0.0,
        started_at=now.isoformat(), completed_at=None))
    db.save_task_run(AgentRun('child', task.agent_id, None, 'private', TaskStatus.RUNNING,
        now, started_at=now, parent_task_id='producer', root_task_id='producer', organization_id='atlas'))
    return db


def sign(statement):
    key = Ed25519PrivateKey.generate()
    message = json.dumps(statement, sort_keys=True, separators=(',', ':')).encode()
    return dict(public_key=key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw),
                receipt=dict(statement=statement, signature=key.sign(message).hex()))


def held(db):
    with db._get_connection() as conn:
        return bool(conn.execute("SELECT 1 FROM workflow_resource_locks WHERE execution_id='lost'").fetchone())


@pytest.mark.parametrize('status,expected', [('RUNNING', 'FAILED'), ('CANCELLING', 'CANCELLED')])
def test_crash_and_two_recovery_writers(interrupted, status, expected):
    db = interrupted
    # A real owner dies in a second transaction after committing its first update.
    worker = """
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("UPDATE workflow_executions SET status=? WHERE id='lost'", (sys.argv[2],))
c.execute("UPDATE task_runs SET status='waiting_for_children' WHERE run_id='producer'")
c.commit()
c.execute("UPDATE workflow_step_runs SET status='COMPLETED' WHERE id='step'")
os._exit(17)
"""
    assert subprocess.run([sys.executable, '-c', worker, str(db.db_path), status], timeout=15).returncode == 17
    args = (db.db_path, 'lost', 'lab')
    statement = recover(*args)
    assert statement['tasks'] == ['child', 'producer'] and 'private' not in json.dumps(statement)
    proof = sign(statement)

    def apply(_):
        try:
            return recover(*args, **proof)
        except RecoveryDenied:
            return 'held'

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(apply, range(2))) == [expected, 'held']
    assert not held(db)
    assert db.get_workflow_execution('lost').status == expected
    with db._get_connection() as conn:
        assert conn.execute("SELECT status FROM workflow_step_runs WHERE id='step'").fetchone()[0] == expected
        assert conn.execute("SELECT count(*) FROM task_runs WHERE status=? AND ended_at IS NOT NULL",
                            (expected.lower(),)).fetchone()[0] == 2
        logs = conn.execute("SELECT details FROM audit_logs WHERE action='workflow.interruption.retired'").fetchall()
        assert len(logs) == 1 and json.loads(logs[0][0]) == proof['receipt']
    workflow = db.get_workflow('atlas_engineering_workflow')
    db.create_workflow_execution('next', workflow.id, 'MANUAL',
                                 department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, 'next', 'resource')


@pytest.mark.parametrize('case', ['changed', 'expired', 'other_key', 'missing_proof', 'workspace',
                                  'audit_failure', 'other_installation', 'source_freeze'])
def test_unverified_retirement_preserves_entire_owner(interrupted, case):
    import sqlite3
    db = interrupted
    args = (db.db_path, 'lost', 'lab')
    statement = recover(*args)
    if case == 'expired':
        statement['issued'] = int(time.time()) - 301
    if case == 'missing_proof':
        statement['process_tree_stopped'] = False
    proof = sign(statement)
    error = RecoveryDenied
    if case == 'other_key':
        proof['public_key'] = sign(statement)['public_key']
        error = InvalidSignature
    if case == 'other_installation':
        args = (db.db_path, 'lost', 'other')
    with db._get_connection() as conn:
        if case == 'changed':
            conn.execute("UPDATE task_runs SET retry_count=1 WHERE run_id='child'")
        if case == 'workspace':
            conn.execute("INSERT INTO workflow_repo_workspaces VALUES ('producer','lost',?)",
                         (json.dumps({'state': 'ACTIVE'}),))
        if case == 'source_freeze':
            conn.execute('CREATE TABLE cutover_guard_fixture (id TEXT)')
        if case == 'audit_failure':
            conn.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON audit_logs
                BEGIN SELECT RAISE(ABORT,'audit unavailable'); END""")
            error = sqlite3.IntegrityError
    with pytest.raises(error):
        recover(*args, **proof)
    if case == 'source_freeze':
        with sqlite3.connect(db.db_path) as conn:
            conn.execute('DROP TABLE cutover_guard_fixture')
    assert held(db)
    assert db.get_workflow_execution('lost').status == 'RUNNING'
    with db._get_connection() as conn:
        assert conn.execute("SELECT count(*) FROM task_runs WHERE status='running'").fetchone()[0] == 2


def test_active_call_blocks_read_and_unknown_charge_is_never_refunded(interrupted):
    db = interrupted
    args = (db.db_path, 'lost', 'lab')
    with db._get_connection() as conn:
        conn.execute("INSERT INTO mcp_connectors(id,name,provider) VALUES ('c','fixture','github')")
        conn.execute("INSERT INTO mcp_tools(id,connector_id,name) VALUES ('t','c','read')")
        conn.execute("""INSERT INTO mcp_tool_calls(id,connector_id,tool_id,agent_id,task_id,started_at)
            VALUES ('call','c','t','atlas_engineering_agent','child',CURRENT_TIMESTAMP)""")
        conn.execute("""INSERT INTO hosted_model_requests(id,organization_id,department_id,execution_id,
            task_id,model,reserved_micros,state,pricing_json,created_at) VALUES
            ('request','atlas','atlas_engineering','lost','child','fixture',120,'UNKNOWN','{}',CURRENT_TIMESTAMP)""")
    with pytest.raises(RecoveryDenied):
        recover(*args)
    assert held(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE mcp_tool_calls SET status='COMPLETED',completed_at=CURRENT_TIMESTAMP WHERE id='call'")
        conn.execute("UPDATE task_runs SET status='completed',ended_at=CURRENT_TIMESTAMP,result='ok' WHERE run_id='child'")
    assert recover(*args, **sign(recover(*args))) == 'FAILED'
    with db._get_connection() as conn:
        assert tuple(conn.execute("SELECT status,result FROM task_runs WHERE run_id='child'").fetchone()) == ('completed', 'ok')
        assert tuple(conn.execute("SELECT state,reserved_micros FROM hosted_model_requests WHERE id='request'").fetchone()) == ('UNKNOWN', 120)


def test_first_effect_gap_requires_consumed_dispatch_and_signed_cleanup(access_lab):
    db, _, _ = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    db.create_workflow_execution('lost', workflow.id, 'MANUAL',
                                 department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, 'lost', 'resource')
    args = (db.db_path, 'lost', 'lab')
    with pytest.raises(RecoveryDenied):
        recover(*args)
    assert begin_resource_dispatch(db, workflow, 'lost', 'resource')
    statement = recover(*args)
    assert not statement['tasks'] and held(db)
    assert recover(*args, **sign(statement)) == 'FAILED'
    assert not held(db)
