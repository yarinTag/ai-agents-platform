"""Tenant-scoped MCP tool schema snapshots, explicit approvals and drift blocking (AI-76)."""
from datetime import datetime, timezone
import hashlib
import json
from typing import Any


def schema_digest(schema_obj: Any) -> str:
    """Canonical SHA-256 fingerprint of a discovered MCP tool schema."""
    encoded = json.dumps(schema_obj, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def install_mcp_tool_approvals(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS mcp_tool_schema_approvals (
        organization_id TEXT NOT NULL,
        connector_id TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        approved_schema_sha256 TEXT,
        latest_observed_sha256 TEXT NOT NULL,
        latest_schema_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('PENDING_APPROVAL','APPROVED','DRIFT_BLOCKED','REVOKED')),
        approved_by TEXT,
        approved_at TEXT,
        revoked_by TEXT,
        revoked_reason TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY(organization_id, connector_id, tool_name)
    )""")


def record_discovered_tool(
    conn,
    *,
    org_id: str,
    connector_id: str,
    tool_name: str,
    schema_obj: dict[str, Any],
) -> dict[str, Any]:
    """Record a discovered tool schema; never auto-approves and flags schema drift as DRIFT_BLOCKED."""
    install_mcp_tool_approvals(conn)
    observed_sha = schema_digest(schema_obj)
    schema_json = json.dumps(schema_obj, sort_keys=True, separators=(',', ':'), allow_nan=False)
    now = _utc_iso()
    existing = conn.execute(
        """SELECT * FROM mcp_tool_schema_approvals
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (org_id, connector_id, tool_name),
    ).fetchone()

    if existing is None:
        conn.execute(
            """INSERT INTO mcp_tool_schema_approvals (
                organization_id, connector_id, tool_name, approved_schema_sha256,
                latest_observed_sha256, latest_schema_json, status, updated_at
            ) VALUES (?, ?, ?, NULL, ?, ?, 'PENDING_APPROVAL', ?)""",
            (org_id, connector_id, tool_name, observed_sha, schema_json, now),
        )
    else:
        cur_status = existing['status']
        approved_sha = existing['approved_schema_sha256']
        if cur_status == 'APPROVED' and approved_sha != observed_sha:
            new_status = 'DRIFT_BLOCKED'
        elif cur_status == 'DRIFT_BLOCKED' and approved_sha == observed_sha:
            new_status = 'DRIFT_BLOCKED'  # Sticky until explicit re-approval
        else:
            new_status = cur_status
        conn.execute(
            """UPDATE mcp_tool_schema_approvals
               SET latest_observed_sha256=?, latest_schema_json=?, status=?, updated_at=?
               WHERE organization_id=? AND connector_id=? AND tool_name=?""",
            (observed_sha, schema_json, new_status, now, org_id, connector_id, tool_name),
        )
    return get_tool_approval(conn, org_id=org_id, connector_id=connector_id, tool_name=tool_name)


def approve_tool_schema(
    conn,
    *,
    org_id: str,
    connector_id: str,
    tool_name: str,
    actor_id: str,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Explicit manager/admin approval of the latest observed tool schema."""
    install_mcp_tool_approvals(conn)
    row = conn.execute(
        """SELECT * FROM mcp_tool_schema_approvals
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (org_id, connector_id, tool_name),
    ).fetchone()
    if not row:
        raise LookupError('Tool schema has not been discovered for this connector.')
    observed = row['latest_observed_sha256']
    if expected_sha256 is not None and observed != expected_sha256:
        raise ValueError('Observed schema digest changed before approval (CAS mismatch).')
    now = _utc_iso()
    conn.execute(
        """UPDATE mcp_tool_schema_approvals
           SET approved_schema_sha256=?, status='APPROVED', approved_by=?, approved_at=?,
               revoked_by=NULL, revoked_reason=NULL, updated_at=?
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (observed, actor_id, now, now, org_id, connector_id, tool_name),
    )
    return get_tool_approval(conn, org_id=org_id, connector_id=connector_id, tool_name=tool_name)


def revoke_tool_approval(
    conn,
    *,
    org_id: str,
    connector_id: str,
    tool_name: str,
    actor_id: str,
    reason: str = '',
) -> dict[str, Any]:
    """Revoke approval for a tool so subsequent calls fail closed."""
    install_mcp_tool_approvals(conn)
    row = conn.execute(
        """SELECT 1 FROM mcp_tool_schema_approvals
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (org_id, connector_id, tool_name),
    ).fetchone()
    if not row:
        raise LookupError('Tool schema record not found.')
    now = _utc_iso()
    conn.execute(
        """UPDATE mcp_tool_schema_approvals
           SET status='REVOKED', revoked_by=?, revoked_reason=?, updated_at=?
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (actor_id, reason[:256], now, org_id, connector_id, tool_name),
    )
    return get_tool_approval(conn, org_id=org_id, connector_id=connector_id, tool_name=tool_name)


def assert_tool_approved(
    conn,
    *,
    org_id: str,
    connector_id: str,
    tool_name: str,
    current_schema_sha256: str,
) -> dict[str, Any]:
    """Fail-closed runtime gate before invoking any remote MCP tool."""
    install_mcp_tool_approvals(conn)
    row = conn.execute(
        """SELECT * FROM mcp_tool_schema_approvals
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (org_id, connector_id, tool_name),
    ).fetchone()
    if not row:
        raise PermissionError(f'MCP tool {tool_name} is not approved for this organization.')
    if row['status'] != 'APPROVED':
        raise PermissionError(f'MCP tool {tool_name} is blocked (status={row["status"]}).')
    if row['approved_schema_sha256'] != current_schema_sha256:
        now = _utc_iso()
        conn.execute(
            """UPDATE mcp_tool_schema_approvals
               SET status='DRIFT_BLOCKED', latest_observed_sha256=?, updated_at=?
               WHERE organization_id=? AND connector_id=? AND tool_name=?""",
            (current_schema_sha256, now, org_id, connector_id, tool_name),
        )
        raise PermissionError(f'MCP tool {tool_name} schema drift detected; re-approval required.')
    return _project(row)


def get_tool_approval(conn, *, org_id: str, connector_id: str, tool_name: str) -> dict[str, Any]:
    install_mcp_tool_approvals(conn)
    row = conn.execute(
        """SELECT * FROM mcp_tool_schema_approvals
           WHERE organization_id=? AND connector_id=? AND tool_name=?""",
        (org_id, connector_id, tool_name),
    ).fetchone()
    if not row:
        raise LookupError('Tool schema record not found.')
    return _project(row)


def list_tool_approvals(conn, *, org_id: str, connector_id: str | None = None) -> list[dict[str, Any]]:
    install_mcp_tool_approvals(conn)
    if connector_id:
        rows = conn.execute(
            """SELECT * FROM mcp_tool_schema_approvals
               WHERE organization_id=? AND connector_id=? ORDER BY tool_name ASC""",
            (org_id, connector_id),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM mcp_tool_schema_approvals
               WHERE organization_id=? ORDER BY connector_id ASC, tool_name ASC""",
            (org_id,),
        ).fetchall()
    return [_project(r) for r in rows]


def _project(row) -> dict[str, Any]:
    return {
        'organization_id': row['organization_id'],
        'connector_id': row['connector_id'],
        'tool_name': row['tool_name'],
        'approved_schema_sha256': row['approved_schema_sha256'],
        'latest_observed_sha256': row['latest_observed_sha256'],
        'status': row['status'],
        'approved_by': row['approved_by'],
        'approved_at': row['approved_at'],
        'revoked_by': row['revoked_by'],
        'revoked_reason': row['revoked_reason'],
        'updated_at': row['updated_at'],
    }
