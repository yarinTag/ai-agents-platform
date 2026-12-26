"""Durable automatic evaluation queue with exclusive and expiring leases."""
from secrets import token_hex

LEASE_SECONDS = 120
RETRY_SECONDS = 3600


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_evaluation_jobs (
        execution_id TEXT PRIMARY KEY REFERENCES workflow_evaluation_run_revisions(execution_id) ON DELETE CASCADE,
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        initiator_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('QUEUED','LEASED','DONE','SKIPPED')),
        next_attempt_at INTEGER NOT NULL DEFAULT 0, lease_until INTEGER NOT NULL DEFAULT 0,
        token TEXT, outcome TEXT,
        CHECK ((state='LEASED') = (token IS NOT NULL AND lease_until>0))
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_evaluation_jobs_due
        ON workflow_evaluation_jobs(state,next_attempt_at,lease_until)""")


def enroll(conn, execution_id, organization_id, initiator_id):
    conn.execute("""INSERT INTO workflow_evaluation_jobs (execution_id,organization_id,initiator_id,state)
        VALUES (?,?,?,'QUEUED') ON CONFLICT(execution_id) DO NOTHING""", (execution_id, organization_id, initiator_id))


def claim(db, now):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        # Terminal non-successful runs can no longer supply evaluation evidence.
        conn.execute("""UPDATE workflow_evaluation_jobs SET state='SKIPPED',token=NULL,lease_until=0,
               outcome='execution_not_completed'
            WHERE (state='QUEUED' OR (state='LEASED' AND lease_until<=?))
              AND execution_id IN (SELECT id FROM workflow_executions
                  WHERE status IN ('FAILED','CANCELLED','BLOCKED','DEDUPLICATED'))""", (now,))
        row = conn.execute("""SELECT j.*,p.workflow_id,p.department_id,p.workflow_revision,p.rubric_sha256,r.snapshot_json
            FROM workflow_evaluation_jobs j
            JOIN workflow_evaluation_run_revisions p ON p.execution_id=j.execution_id AND p.organization_id=j.organization_id
            JOIN workflow_revisions r ON r.workflow_id=p.workflow_id AND r.revision=p.workflow_revision
            JOIN workflow_executions e ON e.id=p.execution_id AND e.workflow_id=p.workflow_id
            WHERE e.status='COMPLETED' AND e.department_id=p.department_id AND e.trigger_type<>'PLAYGROUND'
              AND j.next_attempt_at<=? AND (j.state='QUEUED' OR (j.state='LEASED' AND j.lease_until<=?))
            ORDER BY j.next_attempt_at,e.completed_at,e.id LIMIT 1""", (now, now)).fetchone()
        if row is None:
            return None
        token = token_hex(32)
        conn.execute("""UPDATE workflow_evaluation_jobs SET state='LEASED',token=?,lease_until=?
            WHERE execution_id=?""", (token, now + LEASE_SECONDS, row['execution_id']))
        return {**dict(row), 'state': 'LEASED', 'token': token, 'lease_until': now + LEASE_SECONDS}


def current(db, job, now):
    with db._get_connection() as conn:
        return bool(conn.execute("""SELECT 1 FROM workflow_evaluation_jobs WHERE execution_id=?
            AND organization_id=? AND state='LEASED' AND token=? AND lease_until>?""",
            (job['execution_id'], job['organization_id'], job['token'], now)).fetchone())


def finish(db, job, now, outcome, *, defer=False):
    state = 'QUEUED' if defer else 'SKIPPED' if outcome == 'ineligible' else 'DONE'
    with db._get_connection() as conn:
        return conn.execute("""UPDATE workflow_evaluation_jobs
            SET state=?,next_attempt_at=?,token=NULL,lease_until=0,outcome=?
            WHERE execution_id=? AND organization_id=? AND state='LEASED' AND token=? AND lease_until>?""",
            (state, now + RETRY_SECONDS if defer else 0, outcome,
             job['execution_id'], job['organization_id'], job['token'], now)).rowcount == 1
