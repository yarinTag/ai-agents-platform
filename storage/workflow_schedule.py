"""Durable UTC workflow schedules and idempotent queue handoff."""
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from .records import WorkflowRevisionConflict
from .workflow_resource_locks import BUSY_MESSAGE, ResourceBusy, settle_claimed_resource


@dataclass(frozen=True)
class ScheduleDelivery:
    execution_id: str
    workflow_id: str
    organization_id: str
    department_id: str
    retry_at: str


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_schedules (
        workflow_id TEXT PRIMARY KEY REFERENCES workflows(id) ON DELETE CASCADE,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        workflow_revision INTEGER NOT NULL, principal_id TEXT NOT NULL,
        expression TEXT NOT NULL, next_run_at TEXT NOT NULL,
        last_slot TEXT, last_status TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_workflow_schedules_due ON workflow_schedules(next_run_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_schedule_deliveries (
        execution_id TEXT PRIMARY KEY REFERENCES workflow_executions(id) ON DELETE CASCADE,
        workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        workflow_revision INTEGER NOT NULL, principal_id TEXT NOT NULL,
        scheduled_at TEXT NOT NULL, next_publish_at TEXT,
        UNIQUE(workflow_id, scheduled_at)
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_schedule_publish
        ON workflow_schedule_deliveries(next_publish_at) WHERE next_publish_at IS NOT NULL""")


def read_schedule(db, workflow_id):
    with db._get_connection() as conn:
        row = conn.execute("SELECT * FROM workflow_schedules WHERE workflow_id=?", (workflow_id,)).fetchone()
    return dict(row) if row else None


def _current_principal(conn, row, *, manage=False):
    roles = ('MANAGER', 'MANAGER' if manage else 'OPERATOR')
    return conn.execute("""SELECT 1 FROM users u
        JOIN departments d ON d.id=? AND d.organization_id=u.organization_id
        WHERE u.id=? AND u.organization_id=? AND u.status='ACTIVE' AND (
            u.role='ORG_ADMIN' OR (u.role IN (?,?) AND EXISTS (
                SELECT 1 FROM department_members m WHERE m.department_id=d.id AND m.user_id=u.id
                AND m.role IN ('ORG_ADMIN',?,?)
            ))
        )""", (row['department_id'], row['principal_id'], row['organization_id'], *roles, *roles)).fetchone() is not None


def configure(db, workflow, principal_id, expected_revision, next_run_at):
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT * FROM workflows WHERE id=?", (workflow.id,)).fetchone()
        if current is None or current["revision"] != expected_revision or workflow.revision != expected_revision:
            raise WorkflowRevisionConflict("Workflow changed. Reload before setting its schedule.")
        if not _current_principal(conn, {**dict(current), 'principal_id': principal_id}, manage=True):
            raise PermissionError("Schedule principal lacks current workflow management access.")
        if next_run_at is None:
            conn.execute("DELETE FROM workflow_schedules WHERE workflow_id=?", (workflow.id,))
            conn.execute("""UPDATE workflow_executions SET status='CANCELLED',completed_at=?
                WHERE workflow_id=? AND trigger_type='CRON' AND status='QUEUED'""",
                (datetime.now().isoformat(), workflow.id))
        else:
            conn.execute("""INSERT INTO workflow_schedules (workflow_id, organization_id, department_id,
                workflow_revision, principal_id, expression, next_run_at) VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(workflow_id) DO UPDATE SET organization_id=excluded.organization_id,
                    department_id=excluded.department_id, workflow_revision=excluded.workflow_revision,
                    principal_id=excluded.principal_id, expression=excluded.expression,
                    next_run_at=excluded.next_run_at, last_slot=NULL, last_status=NULL
                WHERE workflow_schedules.workflow_revision<>excluded.workflow_revision
                    OR workflow_schedules.principal_id<>excluded.principal_id""",
                (workflow.id, current["organization_id"], current["department_id"], expected_revision,
                 principal_id, current["cron_expression"], next_run_at))
        conn.commit()


def _bound_schedule(conn, row):
    return conn.execute("""SELECT 1 FROM workflow_schedules s JOIN workflows w ON w.id=s.workflow_id
        WHERE s.workflow_id=? AND s.workflow_revision=? AND s.principal_id=? AND s.organization_id=?
          AND s.department_id=? AND w.is_active=1 AND w.organization_id=s.organization_id
          AND w.department_id=s.department_id AND w.revision=s.workflow_revision
          AND w.cron_expression=s.expression""", (row['workflow_id'], row['workflow_revision'],
          row['principal_id'], row['organization_id'], row['department_id'])).fetchone() is not None


def reserve_due(db, now, next_after):
    """Coalesce missed ticks and skip when this workflow has in-flight work."""
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        due = conn.execute("""SELECT s.* FROM workflow_schedules s JOIN workflows w ON w.id=s.workflow_id
            WHERE s.next_run_at<=? AND w.is_active=1 AND w.revision=s.workflow_revision
            ORDER BY s.next_run_at, s.workflow_id LIMIT 50""", (now.isoformat(),)).fetchall()
        for row in due:
            workflow_id = row['workflow_id']
            slot = row['next_run_at']
            next_run_at = next_after(row['expression'], now)
            if not _bound_schedule(conn, row) or not _current_principal(conn, row):
                status = 'BLOCKED'
            elif conn.execute("SELECT 1 FROM workflow_schedule_deliveries WHERE workflow_id=? AND scheduled_at=?",
                              (workflow_id, slot)).fetchone():
                status = 'SKIPPED_DUPLICATE'
            elif conn.execute("""SELECT 1 FROM workflow_executions WHERE workflow_id=?
                AND trigger_type<>'PLAYGROUND'
                AND status IN ('PENDING','QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT','CANCELLING')
                LIMIT 1""", (workflow_id,)).fetchone():
                status = 'SKIPPED_BUSY'
            else:
                execution_id = 'wf_exec_' + uuid.uuid4().hex
                conn.execute("""INSERT INTO workflow_executions
                    (id,workflow_id,trigger_type,trigger_payload,status,department_id)
                    VALUES (?,?,'CRON',?,'QUEUED',?)""",
                    (execution_id, workflow_id, json.dumps({'scheduled_at': slot}), row['department_id']))
                conn.execute("""INSERT INTO workflow_schedule_deliveries (execution_id,workflow_id,organization_id,
                    department_id,workflow_revision,principal_id,scheduled_at,next_publish_at)
                    VALUES (?,?,?,?,?,?,?,?)""", (execution_id, workflow_id, row['organization_id'],
                    row['department_id'], row['workflow_revision'], row['principal_id'], slot, now.isoformat()))
                status = 'QUEUED'
            conn.execute("UPDATE workflow_schedules SET next_run_at=?,last_slot=?,last_status=? WHERE workflow_id=?",
                         (next_run_at, slot, status, workflow_id))
        conn.commit()


def lease_publications(db, now):
    retry_at = (now + timedelta(seconds=60)).isoformat()
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("""SELECT d.* FROM workflow_schedule_deliveries d
            JOIN workflow_executions x ON x.id=d.execution_id
            WHERE d.next_publish_at<=? AND x.status='QUEUED' ORDER BY d.next_publish_at,d.execution_id LIMIT 20""",
            (now.isoformat(),)).fetchall()
        deliveries = []
        for row in rows:
            if not _bound_schedule(conn, row) or not _current_principal(conn, row):
                conn.execute("""UPDATE workflow_executions SET status='FAILED',completed_at=?,error_message=?
                    WHERE id=? AND status='QUEUED'""", (now.isoformat(), 'Workflow schedule authority changed.',
                    row['execution_id']))
                continue
            conn.execute("UPDATE workflow_schedule_deliveries SET next_publish_at=? WHERE execution_id=?",
                         (retry_at, row['execution_id']))
            deliveries.append(ScheduleDelivery(row['execution_id'], row['workflow_id'], row['organization_id'],
                                               row['department_id'], retry_at))
        conn.commit()
    return deliveries


def publication_confirmed(db, delivery):
    with db._get_connection() as conn:
        conn.execute("""UPDATE workflow_schedule_deliveries SET next_publish_at=NULL
            WHERE execution_id=? AND next_publish_at=?""", (delivery.execution_id, delivery.retry_at))
        conn.commit()


def read_dispatch(db, workflow, execution_id):
    with db._get_connection() as conn:
        row = conn.execute("""SELECT * FROM workflow_schedule_deliveries
            WHERE execution_id=? AND workflow_id=? AND workflow_revision=?""",
            (execution_id, workflow.id, workflow.revision)).fetchone()
        if row and _bound_schedule(conn, row) and _current_principal(conn, row):
            return ({'scheduled_at': row['scheduled_at']}, {'sub': row['principal_id'], 'org_id': row['organization_id']})
    return None


def claim_dispatch(db, workflow, execution_id, payload_hash, *, resource_key=None):
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT * FROM workflow_schedule_deliveries WHERE execution_id=?
            AND workflow_id=? AND workflow_revision=?""", (execution_id, workflow.id, workflow.revision)).fetchone()
        if not row or not _bound_schedule(conn, row) or not _current_principal(conn, row):
            raise ValueError('Workflow schedule authority changed before execution.')
        claimed = conn.execute("""UPDATE workflow_executions SET status='RUNNING',started_at=?,payload_hash=?
            WHERE id=? AND workflow_id=? AND trigger_type='CRON' AND status='QUEUED' AND department_id=?""",
            (datetime.now().isoformat(), payload_hash, execution_id, workflow.id, row['department_id'])).rowcount
        busy = bool(claimed and resource_key and not settle_claimed_resource(conn, workflow, execution_id, resource_key))
        conn.commit()
    if busy:
        raise ResourceBusy(BUSY_MESSAGE)
    return bool(claimed)
