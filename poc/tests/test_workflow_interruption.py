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


def test_automatic_recovery_rejects_replayed_challenge_changed_snapshot_and_shutdown(interrupted):
    from storage.workflow_interruption import prepare_automatic_recovery, settle_automatic_recovery, _canonical
    db = interrupted
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    proposal = prepare_automatic_recovery(db, 'lost', 'lab')
    signed = {'statement': proposal, 'evidence_sha256': 'a' * 64}
    receipt = {**signed, 'signature': key.sign(_canonical(signed)).hex()}
    second = prepare_automatic_recovery(db, 'lost', 'lab')
    assert second['nonce'] != proposal['nonce']
    with pytest.raises(RecoveryDenied):
        settle_automatic_recovery(db, second, public, receipt)
    with pytest.raises(RecoveryDenied):
        settle_automatic_recovery(db, proposal, public, receipt, stopped=lambda: True)
    with db._get_connection() as conn:
        conn.execute("UPDATE task_runs SET retry_count=1 WHERE run_id='child'")
    with pytest.raises(RecoveryDenied):
        settle_automatic_recovery(db, proposal, public, receipt)
    assert held(db)
    assert db.get_workflow_execution('lost').status == 'RUNNING'


def test_automatic_recovery_over_real_mtls_waits_for_independent_cleanup(interrupted, tmp_path, monkeypatch):
    import hashlib
    import ssl
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from cryptography.x509.oid import ExtendedKeyUsageOID
    from backend.scheduler.interruption_worker import poll_once
    from poc.tests.kubernetes_https_support import authority_certificate
    from poc.tests.test_runner_monitor import certificate
    from runner.kubernetes_protocol import ClusterConnection
    from storage.workflow_interruption import prepare_automatic_recovery, _canonical
    from workflows.interruption_monitor import (
        MONITOR_PATH, InterruptionMonitorClient, InterruptionMonitorError, WorkflowInterruptionMonitor,
    )

    db = interrupted
    expected = prepare_automatic_recovery(db, 'lost', 'lab')
    keys = ('installation', 'execution', 'organization', 'department', 'snapshot_sha256', 'tasks')
    scope = {name: expected[name] for name in keys}
    signer = Ed25519PrivateKey.generate()
    public = signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    sandbox = tmp_path / 'sandbox'
    sandbox.mkdir()
    worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    ca_key, authority = authority_certificate()
    ca_pem = authority.public_bytes(Encoding.PEM).decode()
    monitor_cert = certificate(tmp_path, ca_key, authority, 'monitor', ExtendedKeyUsageOID.SERVER_AUTH)
    controller_cert = certificate(tmp_path, ca_key, authority, 'controller', ExtendedKeyUsageOID.CLIENT_AUTH)

    def observation(requested):
        if requested != scope or worker.poll() is None or sandbox.exists():
            return None
        observed = {'pid': worker.pid, 'exit_code': worker.returncode, 'sandbox_absent': True}
        return {**scope, 'owner_fenced': True, 'process_tree_stopped': True, 'sandbox_removed': True,
                'external_effects_reconciled': True, 'observed_at': int(time.time()),
                'evidence_sha256': hashlib.sha256(_canonical(observed)).hexdigest()}

    monitor = WorkflowInterruptionMonitor(lambda peer, requested: peer == 'controller' and requested == scope,
                                          observation, signer)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == MONITOR_PATH
            peer = dict(item[0] for item in self.connection.getpeercert()['subject'])['commonName']
            proposal = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            try:
                body = _canonical(monitor.observe(peer, proposal))
            except InterruptionMonitorError:
                self.send_response(403)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.verify_mode = ssl.CERT_REQUIRED
    tls.load_verify_locations(cadata=ca_pem)
    tls.load_cert_chain(*monitor_cert)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = ClusterConnection(server=f'https://127.0.0.1:{server.server_port}', ca_pem=ca_pem)
        client = InterruptionMonitorClient(connection, 'lab', *controller_cert, public)
        poll_once(db, client)
        assert held(db) and db.get_workflow_execution('lost').status == 'RUNNING'
        worker.terminate()
        worker.wait(timeout=10)
        poll_once(db, client)
        assert held(db)
        sandbox.rmdir()
        # Exercise the actual optional scheduler entry point and its on-disk
        # installation configuration, in addition to direct polling.
        import asyncio
        from backend.scheduler.engine import CronSchedulerEngine

        ca_file, key_file = tmp_path / 'ca.pem', tmp_path / 'monitor-public.key'
        ca_file.write_text(ca_pem, encoding='utf-8')
        key_file.write_bytes(public)
        config_file = tmp_path / 'monitor.json'
        config_file.write_text(json.dumps({'installation': 'lab', 'server': connection.server,
            'ca_file': str(ca_file), 'cert_file': controller_cert[0], 'key_file': controller_cert[1],
            'public_key_file': str(key_file)}), encoding='utf-8')
        monkeypatch.setenv('PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG', str(config_file))

        async def recover_with_scheduler():
            scheduler = CronSchedulerEngine(db, None, workflow_impact_enabled=lambda: True)
            scheduler.start()
            try:
                assert scheduler._interruption_task is not None
                deadline = time.monotonic() + 10
                while held(db) and time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                assert not held(db)
            finally:
                await scheduler.stop()
            assert scheduler._interruption_task is None

        asyncio.run(recover_with_scheduler())
        assert not held(db)
        assert db.get_workflow_execution('lost').status == 'FAILED'
        with db._get_connection() as conn:
            details = json.loads(conn.execute("SELECT details FROM audit_logs WHERE action='workflow.interruption.retired'").fetchone()[0])
            assert details['statement']['protocol'] == 'workflow-interruption-v2'
            assert len(details['statement']['nonce']) == len(details['evidence_sha256']) == 64
            assert 'private' not in json.dumps(details)
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=10)
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


def test_private_interruption_monitor_route_needs_authorized_peer_and_real_evidence(interrupted):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from storage.workflow_interruption import prepare_automatic_recovery, _canonical
    from workflows.interruption_monitor import MONITOR_PATH, WorkflowInterruptionMonitor, interruption_monitor_router
    proposal = prepare_automatic_recovery(interrupted, 'lost', 'lab')
    signer = Ed25519PrivateKey.generate()
    scope = {key: proposal[key] for key in (
        'installation', 'execution', 'organization', 'department', 'snapshot_sha256', 'tasks')}
    evidence = {}

    def lookup(requested):
        if requested == scope:
            return evidence
        return None

    service = WorkflowInterruptionMonitor(lambda peer, requested: peer == 'controller' and requested == scope,
                                          lookup, signer)
    app = FastAPI()
    app.include_router(interruption_monitor_router(service, lambda request: request.state.peer))
    @app.middleware('http')
    async def authenticated_transport(request, call_next):
        request.state.peer = 'other' if request.url.query else 'controller'
        return await call_next(request)

    with TestClient(app) as client:
        headers = {'Content-Type': 'application/json'}
        assert client.post(MONITOR_PATH, content=_canonical(proposal), headers=headers).status_code == 403
        evidence.update(scope, owner_fenced=True, process_tree_stopped=True, sandbox_removed=True,
                        external_effects_reconciled=True, observed_at=int(time.time()), evidence_sha256='a' * 64)
        assert client.post(MONITOR_PATH + '?denied=1', content=_canonical(proposal), headers=headers).status_code == 403
        response = client.post(MONITOR_PATH, content=_canonical(proposal), headers=headers)
        assert response.status_code == 200
        receipt = response.json()
        signed = {'statement': proposal, 'evidence_sha256': evidence['evidence_sha256']}
        signer.public_key().verify(bytes.fromhex(receipt['signature']), _canonical(signed))
        assert client.post(MONITOR_PATH, json=proposal).status_code == 400  # noncanonical field order
    assert held(interrupted)


def test_automatic_candidate_scan_is_bounded_and_excludes_unconsumed_claims(access_lab):
    from storage.workflow_interruption import interruption_candidates
    db, _, _ = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    for number in range(7):
        execution = f'owner-{number}'
        db.create_workflow_execution(execution, workflow.id, 'MANUAL',
            department_id=workflow.department_id, status='RUNNING')
        assert acquire_running(db, workflow, execution, execution)
        if number < 6:
            assert begin_resource_dispatch(db, workflow, execution, execution)
    assert interruption_candidates(db) == [f'owner-{number}' for number in range(4)]
    assert interruption_candidates(db, 'owner-3') == ['owner-4', 'owner-5']
    assert interruption_candidates(db, 'owner-5') == []
