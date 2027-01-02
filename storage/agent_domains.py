"""Persistent Agent Domains with single-writer fencing and atomic CAS artifact promotion (AI-57)."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import uuid
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(obj: Any) -> str:
    return hashlib.sha256(_canonical(obj).encode('utf-8')).hexdigest()


def install_agent_domains(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_domains (
        domain_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        project_id TEXT,
        name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','FROZEN')),
        head_version INTEGER NOT NULL DEFAULT 0 CHECK(head_version >= 0),
        writer_epoch INTEGER NOT NULL DEFAULT 0 CHECK(writer_epoch >= 0),
        active_writer_attempt_id TEXT,
        lease_expires_at TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_domain_versions (
        domain_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version > 0),
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        attempt_epoch INTEGER NOT NULL,
        base_version INTEGER NOT NULL,
        manifest_json TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL,
        promoted_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(domain_id, version)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS agent_domain_quarantine (
        domain_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        reason TEXT NOT NULL,
        quarantined_by TEXT NOT NULL,
        quarantined_at TEXT NOT NULL,
        PRIMARY KEY(domain_id, version)
    )""")
    for action in ('UPDATE', 'DELETE'):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS agent_domain_versions_no_{action}
            BEFORE {action} ON agent_domain_versions BEGIN
            SELECT RAISE(ABORT, 'immutable agent domain version'); END""")


def create_domain(
    conn,
    *,
    org_id: str,
    dept_id: str,
    agent_id: str,
    name: str,
    actor_id: str,
    project_id: str | None = None,
) -> dict[str, Any]:
    install_agent_domains(conn)
    domain_id = 'dom_' + uuid.uuid4().hex[:12]
    now = _utc_now().isoformat()
    conn.execute(
        """INSERT INTO agent_domains (
            domain_id, organization_id, department_id, agent_id, project_id,
            name, status, head_version, writer_epoch, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', 0, 0, ?, ?, ?)""",
        (domain_id, org_id, dept_id, agent_id, project_id, name.strip(), actor_id, now, now),
    )
    return get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)


def get_domain(conn, *, org_id: str, dept_id: str, domain_id: str) -> dict[str, Any]:
    install_agent_domains(conn)
    row = conn.execute(
        'SELECT * FROM agent_domains WHERE organization_id=? AND department_id=? AND domain_id=?',
        (org_id, dept_id, domain_id),
    ).fetchone()
    if not row:
        raise LookupError('Agent domain not found in this department.')
    q_count = conn.execute(
        'SELECT COUNT(*) FROM agent_domain_quarantine WHERE organization_id=? AND department_id=? AND domain_id=?',
        (org_id, dept_id, domain_id),
    ).fetchone()[0]
    return {**dict(row), 'quarantined_versions': int(q_count),
            'writer_active': bool(row['active_writer_attempt_id'] and row['lease_expires_at']
                                  and row['lease_expires_at'] > _utc_now().isoformat())}


def list_domains(conn, *, org_id: str, dept_id: str) -> list[dict[str, Any]]:
    install_agent_domains(conn)
    rows = conn.execute(
        'SELECT domain_id FROM agent_domains WHERE organization_id=? AND department_id=? ORDER BY created_at DESC',
        (org_id, dept_id),
    ).fetchall()
    return [get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=r['domain_id']) for r in rows]


def claim_writer(
    conn,
    *,
    org_id: str,
    dept_id: str,
    domain_id: str,
    attempt_id: str,
    ttl_seconds: int = 600,
) -> dict[str, Any]:
    """Atomically claim the sole writer lease with a strictly increasing fencing epoch."""
    dom = get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)
    if dom['status'] != 'ACTIVE':
        raise ValueError('Agent domain is frozen and cannot accept new writers.')
    if dom['quarantined_versions']:
        raise ValueError('Agent domain history is quarantined.')
    now = _utc_now()
    now_iso = now.isoformat()
    if (
        dom['active_writer_attempt_id']
        and dom['active_writer_attempt_id'] != attempt_id
        and dom['lease_expires_at']
        and dom['lease_expires_at'] > now_iso
    ):
        raise ValueError('Another active attempt currently holds the domain writer lease.')
    new_epoch = int(dom['writer_epoch']) + 1
    expires = (now + timedelta(seconds=max(30, min(ttl_seconds, 3600)))).isoformat()
    conn.execute(
        """UPDATE agent_domains
           SET active_writer_attempt_id=?, writer_epoch=?, lease_expires_at=?, updated_at=?
           WHERE organization_id=? AND department_id=? AND domain_id=?""",
        (attempt_id, new_epoch, expires, now_iso, org_id, dept_id, domain_id),
    )
    return {'domain_id': domain_id, 'attempt_id': attempt_id, 'attempt_epoch': new_epoch, 'lease_expires_at': expires}


def promote(
    conn,
    *,
    org_id: str,
    dept_id: str,
    domain_id: str,
    expected_base_version: int,
    attempt_id: str,
    attempt_epoch: int,
    artifact_manifest: list[dict[str, Any]],
    actor_id: str,
) -> dict[str, Any]:
    """Atomic CAS promotion of verified artifact-only manifest to head_version + 1."""
    dom = get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)
    if dom['status'] != 'ACTIVE':
        raise ValueError('Agent domain is frozen.')
    if dom['active_writer_attempt_id'] != attempt_id or int(dom['writer_epoch']) != attempt_epoch:
        raise ValueError('Stale or unauthorized writer epoch (fencing violation).')
    if not dom['writer_active'] or dom['quarantined_versions']:
        raise ValueError('Writer lease expired or domain history quarantined.')
    if int(dom['head_version']) != expected_base_version:
        raise ValueError(f"Base version conflict: expected {expected_base_version}, current head is {dom['head_version']}.")
    if not isinstance(artifact_manifest, list) or not artifact_manifest:
        raise ValueError('Non-empty artifact_manifest is required for promotion.')
    for item in artifact_manifest:
        if not isinstance(item, dict) or not item.get('artifact_id') or not item.get('sha256'):
            raise ValueError('Every artifact manifest entry must include artifact_id and sha256.')
        if item.get('quarantined') is True:
            raise ValueError('Quarantined artifacts cannot be promoted.')

    new_version = expected_base_version + 1
    now_iso = _utc_now().isoformat()
    manifest_json = _canonical(artifact_manifest)
    manifest_sha = _digest(artifact_manifest)
    conn.execute(
        """INSERT INTO agent_domain_versions (
            domain_id, version, organization_id, department_id, attempt_id,
            attempt_epoch, base_version, manifest_json, manifest_sha256, promoted_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            domain_id, new_version, org_id, dept_id, attempt_id,
            attempt_epoch, expected_base_version, manifest_json, manifest_sha, actor_id, now_iso,
        ),
    )
    conn.execute(
        """UPDATE agent_domains
           SET head_version=?, active_writer_attempt_id=NULL, lease_expires_at=NULL, updated_at=?
           WHERE organization_id=? AND department_id=? AND domain_id=?""",
        (new_version, now_iso, org_id, dept_id, domain_id),
    )
    return {
        'domain_id': domain_id,
        'version': new_version,
        'base_version': expected_base_version,
        'attempt_id': attempt_id,
        'attempt_epoch': attempt_epoch,
        'manifest_sha256': manifest_sha,
        'promoted_by': actor_id,
        'created_at': now_iso,
    }


def set_domain_frozen(conn, *, org_id: str, dept_id: str, domain_id: str, frozen: bool) -> dict[str, Any]:
    get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)
    now_iso = _utc_now().isoformat()
    conn.execute(
        """UPDATE agent_domains
           SET status=?, active_writer_attempt_id=CASE WHEN ?='FROZEN' THEN NULL ELSE active_writer_attempt_id END,
               lease_expires_at=CASE WHEN ?='FROZEN' THEN NULL ELSE lease_expires_at END,
               updated_at=?
           WHERE organization_id=? AND department_id=? AND domain_id=?""",
        ('FROZEN' if frozen else 'ACTIVE', 'FROZEN' if frozen else 'ACTIVE',
         'FROZEN' if frozen else 'ACTIVE', now_iso, org_id, dept_id, domain_id),
    )
    return get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)


def quarantine_version(conn, *, org_id: str, dept_id: str, domain_id: str, version: int, reason: str, actor_id: str) -> dict[str, Any]:
    get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)
    exists = conn.execute(
        'SELECT 1 FROM agent_domain_versions WHERE organization_id=? AND department_id=? AND domain_id=? AND version=?',
        (org_id, dept_id, domain_id, version),
    ).fetchone()
    if not exists:
        raise LookupError('Domain version not found.')
    now_iso = _utc_now().isoformat()
    conn.execute(
        """INSERT OR IGNORE INTO agent_domain_quarantine (
            domain_id, version, organization_id, department_id, reason, quarantined_by, quarantined_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (domain_id, version, org_id, dept_id, reason[:256], actor_id, now_iso),
    )
    return {'domain_id': domain_id, 'version': version, 'quarantined': True, 'reason': reason[:256]}


def bind_workflow_writer(conn, record, domain_id):
    """Called inside the step admission transaction, before any worker starts."""
    scope = conn.execute("""
        SELECT w.organization_id, x.department_id FROM workflow_executions x
        JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
        JOIN agents a ON a.id=? AND a.organization_id=w.organization_id AND a.department_id=x.department_id
        WHERE x.id=? AND x.status='RUNNING' AND x.trigger_type!='PLAYGROUND'
    """, (record['agent_id'], record['execution_id'])).fetchone()
    if not scope:
        raise ValueError('Workflow agent is outside the active domain scope.')
    key = dict(org_id=scope[0], dept_id=scope[1], domain_id=domain_id)
    domain = get_domain(conn, **key)
    if domain['agent_id'] != record['agent_id'] or domain['project_id'] is not None:
        raise ValueError('Agent domain does not match this workflow agent or project.')
    lease = claim_writer(conn, **key, attempt_id=record['task_run_id'], ttl_seconds=3600)
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_domain_attempts (
        step_run_id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE,
        domain_id TEXT NOT NULL, epoch INTEGER NOT NULL, base_version INTEGER NOT NULL,
        promoted_version INTEGER, state TEXT NOT NULL)""")
    conn.execute("""INSERT INTO workflow_domain_attempts VALUES (?,?,?,?,?,?,NULL,'CLAIMED')""",
                 (record['id'], record['execution_id'], record['task_run_id'], domain_id,
                  lease['attempt_epoch'], domain['head_version']))


def settle_workflow_writer(db, record, *, observed_result):
    """Commit a sanitized output digest and the exact step outcome together."""
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute("""
            SELECT b.*, d.organization_id, d.department_id, x.status AS execution_status,
                   t.status AS task_status, t.result AS task_result
            FROM workflow_domain_attempts b
            JOIN workflow_step_runs s ON s.id=b.step_run_id AND s.execution_id=b.execution_id
                AND s.task_run_id=b.task_id AND s.status='RUNNING'
            JOIN workflow_executions x ON x.id=b.execution_id
            JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
            JOIN agent_domains d ON d.domain_id=b.domain_id AND d.organization_id=w.organization_id
                AND d.department_id=x.department_id AND d.agent_id=s.agent_id
            JOIN task_runs t ON t.run_id=b.task_id AND t.agent_id=s.agent_id AND t.organization_id=d.organization_id
            WHERE b.step_run_id=? AND b.task_id=? AND b.execution_id=? AND s.agent_id=? AND s.step_key=?
                AND b.state='CLAIMED'
        """, (record['id'], record['task_run_id'], record['execution_id'], record['agent_id'],
              record['step_key'])).fetchone()
        if not row:
            raise ValueError('Workflow domain attempt is no longer current.')
        version = None
        state = 'RELEASED'
        if record['status'] == 'COMPLETED':
            try:
                if (row['execution_status'] != 'RUNNING' or row['task_status'].upper() != 'COMPLETED'
                        or row['task_result'] != observed_result
                        or not conn.execute('SELECT 1 FROM agents WHERE id=? AND organization_id=? AND department_id=?',
                                            (record['agent_id'], row['organization_id'], row['department_id'])).fetchone()):
                    raise ValueError('Workflow or agent authority changed before domain promotion.')
                digest = hashlib.sha256(record['output_data'].encode('utf-8')).hexdigest()
                version = promote(conn, org_id=row['organization_id'], dept_id=row['department_id'],
                                  domain_id=row['domain_id'], attempt_id=row['task_id'], attempt_epoch=row['epoch'],
                                  expected_base_version=row['base_version'], actor_id=record['agent_id'],
                                  artifact_manifest=[{'artifact_id': record['id'], 'kind': 'workflow_step_output',
                                                      'sha256': digest}])['version']
                state = 'PROMOTED'
            except ValueError as exc:
                state = 'BLOCKED'
                record.update(status='FAILED', error_message=str(exc))
                from .workspace_effects import evidence
                effect = evidence(conn, record['execution_id'], record['task_run_id'], record['step_key'])
                if effect and effect['draft'] == 'CONFIRMED':
                    state = 'PUBLISHED_PROMOTION_BLOCKED'
                    record.update(status='COMPLETED', error_message='Draft published. Domain promotion blocked. ' + str(exc))
        if record['status'] not in ('FAILED', 'CANCELLED', 'COMPLETED'):
            state = 'UNSETTLED'
        elif version is None:
            conn.execute("""UPDATE agent_domains SET active_writer_attempt_id=NULL, lease_expires_at=NULL,
                         updated_at=? WHERE domain_id=? AND active_writer_attempt_id=? AND writer_epoch=?""",
                         (_utc_now().isoformat(), row['domain_id'], row['task_id'], row['epoch']))
        conn.execute('UPDATE workflow_domain_attempts SET state=?, promoted_version=? WHERE step_run_id=?',
                     (state, version, record['id']))
        db.save_workflow_step_run(record, connection=conn)
        conn.commit()


def list_versions(conn, *, org_id: str, dept_id: str, domain_id: str) -> list[dict[str, Any]]:
    get_domain(conn, org_id=org_id, dept_id=dept_id, domain_id=domain_id)
    rows = conn.execute(
        """SELECT v.*, q.quarantined_at, q.reason AS quarantine_reason
           FROM agent_domain_versions v
           LEFT JOIN agent_domain_quarantine q
             ON q.domain_id=v.domain_id AND q.version=v.version
           WHERE v.organization_id=? AND v.department_id=? AND v.domain_id=?
           ORDER BY v.version DESC""",
        (org_id, dept_id, domain_id),
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item['manifest'] = json.loads(item.pop('manifest_json'))
        item['quarantined'] = item['quarantined_at'] is not None
        out.append(item)
    return out
