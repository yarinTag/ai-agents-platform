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
    return {**dict(row), 'quarantined_versions': int(q_count)}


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
               updated_at=?
           WHERE organization_id=? AND department_id=? AND domain_id=?""",
        ('FROZEN' if frozen else 'ACTIVE', 'FROZEN' if frozen else 'ACTIVE', now_iso, org_id, dept_id, domain_id),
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
