"""Durable single-publication leases for the scheduler's read-only impact scans."""
from dataclasses import dataclass
from secrets import token_hex

LEASE_SECONDS = 300
SCAN_INTERVAL_SECONDS = 6 * 3600
FAILED_INTERVAL_SECONDS = 3600


class ImpactLeaseLost(PermissionError):
    pass


@dataclass(frozen=True)
class ImpactScan:
    organization_id: str
    execution_id: str
    evidence_id: str
    initiator_id: str
    token: str


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_pr_impact_scans (
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        execution_id TEXT NOT NULL REFERENCES workflow_executions(id) ON DELETE CASCADE,
        evidence_id TEXT NOT NULL, next_scan_at INTEGER NOT NULL DEFAULT 0,
        lease_token TEXT, lease_until INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (organization_id, execution_id, evidence_id),
        CHECK ((lease_token IS NULL AND lease_until=0) OR (lease_token IS NOT NULL AND lease_until>0))
    )""")


def claim(db, candidate, now):
    org, execution, evidence, actor = (candidate[key] for key in
        ('organization_id', 'execution_id', 'evidence_id', 'initiator_id'))
    token = token_hex(32)
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        cursor = conn.execute("""INSERT INTO workflow_pr_impact_scans (
            organization_id,execution_id,evidence_id,lease_token,lease_until
        ) VALUES (?,?,?,?,?)
        ON CONFLICT(organization_id,execution_id,evidence_id) DO UPDATE SET
            lease_token=excluded.lease_token, lease_until=excluded.lease_until
        WHERE workflow_pr_impact_scans.next_scan_at<=? AND workflow_pr_impact_scans.lease_until<=?""",
            (org, execution, evidence, token, now + LEASE_SECONDS, now, now))
        return ImpactScan(org, execution, evidence, actor, token) if cursor.rowcount == 1 else None


def require_current(conn, scan, now):
    if not conn.execute("""SELECT 1 FROM workflow_pr_impact_scans WHERE organization_id=?
        AND execution_id=? AND evidence_id=? AND lease_token=? AND lease_until>?""",
        (scan.organization_id, scan.execution_id, scan.evidence_id, scan.token, now)).fetchone():
        raise ImpactLeaseLost('The workflow impact scan lease is no longer current.')


def settle(conn, scan, now, *, retry=False):
    cursor = conn.execute("""UPDATE workflow_pr_impact_scans
        SET next_scan_at=?,lease_token=NULL,lease_until=0
        WHERE organization_id=? AND execution_id=? AND evidence_id=? AND lease_token=? AND lease_until>?""",
        (now + (FAILED_INTERVAL_SECONDS if retry else SCAN_INTERVAL_SECONDS),
         scan.organization_id, scan.execution_id, scan.evidence_id, scan.token, now))
    if cursor.rowcount != 1:
        raise ImpactLeaseLost('The workflow impact scan lease is no longer current.')
