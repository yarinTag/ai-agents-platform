"""Offline, independently attested retirement of interrupted SQLite resource owners."""
import argparse
import hashlib
import json
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .workflow_task_lineage import task_origins


class RecoveryDenied(ValueError):
    """Keep ownership until the interruption is independently reconciled."""


def _require(condition):
    if not condition:
        raise RecoveryDenied("Unverified workflow interruption or unresolved activity.")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _rows(conn, sql, *args):
    return [dict(row) for row in conn.execute(sql, args)]


_OWNED = """WITH RECURSIVE owned(id) AS (
    SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND task_run_id IS NOT NULL
    UNION SELECT t.run_id FROM task_runs t JOIN owned o ON t.parent_task_id=o.id OR t.root_task_id=o.id
) """
_TERMINAL = ('completed', 'failed', 'cancelled')
_ACTIVE = ('running', 'pending', 'queued', 'waiting_for_children')
_REASON = 'Interrupted workflow retired after independent cleanup verification.'


def _snapshot(conn, execution):
    owners = _rows(conn, """SELECT x.*,l.organization_id,l.resource_key,w.revision AS current_revision
        FROM workflow_resource_locks l JOIN workflow_executions x ON x.id=l.execution_id
        JOIN workflows w ON w.id=x.workflow_id AND w.organization_id=l.organization_id
        AND w.department_id=l.department_id AND x.department_id=l.department_id
        WHERE l.execution_id=? AND l.pre_dispatch_until IS NULL AND l.paused_clean=0
        AND x.status IN ('RUNNING','CANCELLING') AND x.completed_at IS NULL""", execution)
    _require(len(owners) == 1)
    owner = owners[0]
    steps = _rows(conn, 'SELECT * FROM workflow_step_runs WHERE execution_id=? ORDER BY id', execution)
    for step in steps:
        _require(step['status'] in ('RUNNING', 'CANCELLING', 'PENDING', 'FAILED',
                                    'CANCELLED', 'COMPLETED', 'SKIPPED'))
    tasks = _rows(conn, _OWNED + """SELECT t.*,a.organization_id AS agent_org,
        a.department_id AS agent_department FROM owned o LEFT JOIN task_runs t ON t.run_id=o.id
        LEFT JOIN agents a ON a.id=t.agent_id ORDER BY t.run_id""", execution)
    ids = {task['run_id'] for task in tasks}
    for task in tasks:
        _require(task['run_id'] and task['organization_id'] == owner['organization_id'] == task['agent_org']
                 and task['agent_department'] in (None, owner['department_id'])
                 and task['status'] in _TERMINAL + _ACTIVE
                 and all(ref is None or ref in ids for ref in (task['parent_task_id'], task['root_task_id'])))
        origins = task_origins(conn, task['run_id'])
        _require(len(origins) == 1 and origins[0]['id'] == execution)
    for table in ('workflow_repo_workspaces', 'workflow_tool_scopes', 'workflow_agent_sessions'):
        _require(not conn.execute(_OWNED + f"""SELECT 1 FROM {table}
            WHERE (task_id IN owned) <> (execution_id=?)""", (execution, execution)).fetchone())
    evidence = {}
    for optional in ('shared_workflow_runs', 'shared_run_workspaces'):
        if conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (optional,)).fetchone():
            _require(not conn.execute(f'SELECT 1 FROM {optional} WHERE execution_id=?', (execution,)).fetchone())
    for table in ('workflow_approvals', 'workflow_dag_approvals',
                  'workflow_execution_tool_contexts', 'workflow_tool_scopes',
                  'workflow_agent_sessions', 'workflow_repo_workspaces'):
        evidence[table] = _rows(conn, f'SELECT * FROM {table} WHERE execution_id=? ORDER BY 1', execution)
    _require(not evidence['workflow_approvals'])
    _require(all(row['status'] == 'CLAIMED' for row in evidence['workflow_dag_approvals']))
    _require(all(row['state'] in ('CLOSED', 'REVOKED', 'EXPIRED') for row in evidence['workflow_agent_sessions']))
    for row in evidence['workflow_repo_workspaces']:
        workspace = json.loads(row['workspace_json'])
        _require(isinstance(workspace, dict) and workspace.get('state') == 'RELEASED')
    calls = _rows(conn, _OWNED + """SELECT * FROM mcp_tool_calls WHERE task_id IN owned
        OR run_id IN owned OR run_id=? OR task_id=? ORDER BY id""", execution, execution, execution)
    _require(all(call['status'] in ('COMPLETED', 'FAILED') and call['completed_at'] for call in calls))
    charges = _rows(conn, _OWNED + """SELECT * FROM hosted_model_requests WHERE execution_id=?
        OR task_id IN owned ORDER BY id""", execution, execution)
    _require(all(row['organization_id'] == owner['organization_id']
                 and row['department_id'] == owner['department_id'] for row in charges))
    # Uncertain charges remain reserved. Retirement never authorizes a new attempt or refund.
    return dict(owner=owner, steps=steps, tasks=tasks, evidence=evidence, calls=calls, charges=charges)


def challenge(snapshot, installation, issued, nonce=None):
    owner = snapshot['owner']
    _require(type(issued) is int and isinstance(installation, str) and installation.strip())
    statement = dict(protocol='workflow-interruption-v1', installation=installation, issued=issued,
                execution=owner['id'], organization=owner['organization_id'], department=owner['department_id'],
                snapshot_sha256=_digest(snapshot), tasks=[task['run_id'] for task in snapshot['tasks']],
                owner_fenced=True, process_tree_stopped=True, sandbox_removed=True,
                external_effects_reconciled=True, decision='retire_without_replay')
    if nonce is not None:
        _require(isinstance(nonce, str) and re.fullmatch('[0-9a-f]{64}', nonce))
        statement.update(protocol='workflow-interruption-v2', nonce=nonce)
    return statement


def _ordinary_source(conn):
    _require(not conn.execute("""SELECT 1 FROM sqlite_master WHERE name='platform_authority_fence'
        OR name GLOB 'cutover_guard_*'""").fetchone())


def _verify_receipt(snapshot, installation, receipt, public_key, *, proposal=None):
    fields = {'statement', 'signature'} | ({'evidence_sha256'} if proposal is not None else set())
    _require(isinstance(receipt, dict) and set(receipt) == fields)
    statement = receipt['statement']
    _require(isinstance(statement, dict))
    _require(isinstance(receipt['signature'], str) and re.fullmatch('[0-9a-fA-F]{128}', receipt['signature']))
    nonce = proposal['nonce'] if proposal is not None else None
    expected = challenge(snapshot, installation, statement.get('issued'), nonce)
    _require(_canonical(statement) == _canonical(expected))
    if proposal is not None:
        _require(_canonical(proposal) == _canonical(expected))
    key = Ed25519PublicKey.from_public_bytes(public_key)
    signed = expected
    if proposal is not None:
        evidence = receipt['evidence_sha256']
        _require(isinstance(evidence, str) and re.fullmatch('[0-9a-f]{64}', evidence))
        signed = {'statement': expected, 'evidence_sha256': evidence}
    key.verify(bytes.fromhex(receipt['signature']), _canonical(signed))
    _require(0 <= time.time() - expected['issued'] <= 300)


def interruption_candidates(db, after=''):
    """Bounded ordered scan of consumed resource claims; no age-based retirement."""
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        _ordinary_source(conn)
        return [row['execution_id'] for row in conn.execute("""SELECT l.execution_id
            FROM workflow_resource_locks l JOIN workflow_executions x ON x.id=l.execution_id
            WHERE l.execution_id>? AND l.pre_dispatch_until IS NULL AND l.paused_clean=0
                AND x.status IN ('RUNNING','CANCELLING') AND x.completed_at IS NULL
            ORDER BY l.execution_id LIMIT 4""", (after,))]


def prepare_automatic_recovery(db, execution, installation):
    """Use the application's current DB authority and a fresh monitor challenge."""
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        _ordinary_source(conn)
        return challenge(_snapshot(conn, execution), installation, int(time.time()), secrets.token_hex(32))


def settle_automatic_recovery(db, proposal, public_key, receipt, *, stopped=lambda: False, operator_actor=None):
    """CAS the signed current snapshot after the independent monitor responds."""
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        _ordinary_source(conn)
        _require(not stopped())
        snapshot = _snapshot(conn, proposal['execution'])
        _verify_receipt(snapshot, proposal['installation'], receipt, public_key, proposal=proposal)
        return _retire(conn, snapshot, receipt, hashlib.sha256(public_key).hexdigest(),
                       operator_actor=operator_actor)


def _retire(conn, snapshot, receipt, key_id, *, operator_actor=None):
    owner = snapshot['owner']
    execution = owner['id']
    status = 'CANCELLED' if owner['status'] == 'CANCELLING' else 'FAILED'
    now = datetime.now().isoformat()
    for task in snapshot['tasks']:
        if task['status'] in _ACTIVE:
            _require(conn.execute("""UPDATE task_runs SET status=?,ended_at=?,error=?
                WHERE run_id=? AND status=? AND ended_at IS NULL""",
                (status.lower(), now, _REASON, task['run_id'], task['status'])).rowcount == 1)
    conn.execute("""UPDATE workflow_step_runs SET status=?,completed_at=?,error_message=?
        WHERE execution_id=? AND status IN ('RUNNING','CANCELLING','PENDING')""",
        (status, now, _REASON, execution))
    _require(conn.execute("""UPDATE workflow_executions SET status=?,completed_at=?,error_message=?
        WHERE id=? AND status=?""", (status, now, _REASON, execution, owner['status'])).rowcount == 1)
    conn.execute("""INSERT INTO audit_logs(id,action,actor,entity_type,entity_id,details,timestamp)
        VALUES (?,'workflow.interruption.retired',?,'workflow_execution',?,?,?)""",
        (uuid.uuid4().hex, key_id, execution, _canonical(receipt).decode(), now))
    if operator_actor:
        conn.execute("""INSERT INTO audit_logs(id,action,actor,entity_type,entity_id,details,timestamp)
            VALUES (?,'workflow.interruption.reconciled',?,'workflow_execution',?,?,?)""",
            (uuid.uuid4().hex, operator_actor, execution, _canonical({
                'organization_id': owner['organization_id'],
                'installation': receipt['statement']['installation'],
                'monitor_key_sha256': key_id,
                'settled_status': status,
            }).decode(), now))
    _require(conn.execute('DELETE FROM workflow_resource_locks WHERE execution_id=?', (execution,)).rowcount == 1)
    return status


def recover(path, execution, installation, *, public_key=None, receipt=None):
    """Use an existing database only. Never initialize an application or start a worker."""
    uri = Path(path).resolve(strict=True).as_uri()
    conn = sqlite3.connect(uri + ('?mode=ro' if receipt is None else '?mode=rw'), uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        with conn:
            conn.execute('BEGIN' if receipt is None else 'BEGIN IMMEDIATE')
            _ordinary_source(conn)
            snapshot = _snapshot(conn, execution)
            if receipt is None:
                return challenge(snapshot, installation, int(time.time()))
            _verify_receipt(snapshot, installation, receipt, public_key)
            return _retire(conn, snapshot, receipt, hashlib.sha256(public_key).hexdigest())
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('installation')
    parser.add_argument('execution')
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--public-key', type=Path)
    args = parser.parse_args()
    if bool(args.receipt) != bool(args.public_key):
        parser.error('Supply both a signed receipt and the installation monitor public key.')
    result = recover(args.database, args.execution, args.installation,
                     public_key=args.public_key.read_bytes() if args.public_key else None,
                     receipt=json.loads(args.receipt.read_bytes()) if args.receipt else None)
    print(_canonical(result).decode())


if __name__ == '__main__':
    main()
