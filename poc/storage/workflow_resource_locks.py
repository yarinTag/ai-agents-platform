"""SQLite lock owners and the debounced webhook outbox."""
import json
import time
import uuid
from datetime import datetime


class ResourceBusy(ValueError):
    """Another execution owns the resource or current admission has changed."""


BUSY_MESSAGE = 'Workflow resource is busy or admission changed.'


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_resource_locks (
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL, resource_key TEXT NOT NULL,
        execution_id TEXT NOT NULL UNIQUE, paused_clean INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(organization_id, department_id, resource_key)
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_webhook_dispatches (
        execution_id TEXT PRIMARY KEY REFERENCES workflow_executions(id) ON DELETE CASCADE,
        workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL, workflow_revision INTEGER NOT NULL,
        resource_key TEXT NOT NULL, ready_at REAL NOT NULL, next_offer_at REAL
    )""")
    connection.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_webhook_due
        ON workflow_webhook_dispatches(next_offer_at) WHERE next_offer_at IS NOT NULL""")


def _scope(workflow, key):
    if not workflow.organization_id or not workflow.department_id:
        raise ValueError('Resource locks require a department-scoped workflow.')
    return workflow.organization_id, workflow.department_id, key


def enqueue_webhook(db, workflow, payload, payload_hash, key, debounce_seconds, *, now=None):
    now = time.time() if now is None else now
    organization, department, _ = _scope(workflow, key)
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        current = connection.execute("""SELECT 1 FROM workflows WHERE id=? AND revision=? AND is_active=1
            AND webhook_enabled=1 AND webhook_token=? AND organization_id=? AND department_id=?""",
            (workflow.id, workflow.revision, workflow.webhook_token, organization, department)).fetchone()
        if current is None:
            raise ValueError('Workflow webhook configuration changed.')
        existing = None
        if debounce_seconds:
            existing = connection.execute("""SELECT d.execution_id FROM workflow_webhook_dispatches d
                JOIN workflow_executions x ON x.id=d.execution_id AND x.status='QUEUED'
                WHERE d.workflow_id=? AND d.workflow_revision=? AND d.resource_key=? AND (d.ready_at>? OR EXISTS (
                    SELECT 1 FROM workflow_resource_locks l WHERE l.organization_id=d.organization_id
                        AND l.department_id=d.department_id AND l.resource_key=d.resource_key))
                ORDER BY d.ready_at LIMIT 1""", (workflow.id, workflow.revision, key, now)).fetchone()
        encoded = json.dumps(payload, allow_nan=False)
        if existing:
            identity = existing['execution_id']
            connection.execute("UPDATE workflow_executions SET trigger_payload=?,payload_hash=? WHERE id=?",
                               (encoded, payload_hash, identity))
        else:
            identity = 'wf_exec_' + uuid.uuid4().hex
            connection.execute("""INSERT INTO workflow_executions
                (id,workflow_id,trigger_type,trigger_payload,status,department_id,payload_hash)
                VALUES (?,?,'WEBHOOK',?,'QUEUED',?,?)""", (identity, workflow.id, encoded, department, payload_hash))
            ready = now + debounce_seconds
            connection.execute("""INSERT INTO workflow_webhook_dispatches (execution_id,workflow_id,organization_id,
                department_id,workflow_revision,resource_key,ready_at,next_offer_at) VALUES (?,?,?,?,?,?,?,?)""",
                (identity, workflow.id, organization, department, workflow.revision, key, ready, ready))
        connection.commit()
    return db.get_workflow_execution(identity), existing is not None


def managed_webhook(db, execution_id):
    with db._get_connection() as connection:
        return connection.execute("SELECT 1 FROM workflow_webhook_dispatches WHERE execution_id=?",
                                  (execution_id,)).fetchone() is not None


def claim_webhook(db, workflow, execution_id, *, now=None):
    """Freeze queued input and lock ownership on the same transaction."""
    now = time.time() if now is None else now
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute("""SELECT d.*,x.trigger_payload,x.status,w.revision,w.is_active,w.webhook_enabled,
                w.organization_id AS current_org, w.department_id AS current_department
            FROM workflow_webhook_dispatches d JOIN workflow_executions x ON x.id=d.execution_id
            JOIN workflows w ON w.id=d.workflow_id
            WHERE d.execution_id=? AND d.workflow_id=? AND x.trigger_type='WEBHOOK'""",
            (execution_id, workflow.id)).fetchone()
        if row is None or row['status'] != 'QUEUED':
            return None
        if not _current_webhook(row):
            _fail_queued(connection, execution_id)
        elif workflow.revision != row['revision'] or row['ready_at'] > now:
            return None
        elif not _acquire(connection, workflow, execution_id, row['resource_key']):
            connection.execute('UPDATE workflow_webhook_dispatches SET next_offer_at=? WHERE execution_id=?',
                               (now, execution_id))
        else:
            connection.execute("UPDATE workflow_executions SET status='RUNNING',started_at=? WHERE id=?",
                               (datetime.now().isoformat(), execution_id))
            connection.commit()
            return json.loads(row['trigger_payload'])
        connection.commit()
        return None


def _fail_queued(connection, execution_id):
    connection.execute("""UPDATE workflow_executions SET status='FAILED',completed_at=?,
        error_message='Workflow webhook authority changed.' WHERE id=? AND status='QUEUED'""",
        (datetime.now().isoformat(), execution_id))


def _current_webhook(row):
    return (row['is_active'] and row['webhook_enabled'] and row['revision'] == row['workflow_revision']
            and (row['current_org'], row['current_department']) == (row['organization_id'], row['department_id']))


def _acquire(connection, workflow, execution_id, key):
    scope = _scope(workflow, key)
    owner = connection.execute("""SELECT execution_id FROM workflow_resource_locks
        WHERE organization_id=? AND department_id=? AND resource_key=?""", scope).fetchone()
    if owner:
        return owner['execution_id'] == execution_id
    connection.execute("""INSERT INTO workflow_resource_locks
        (organization_id,department_id,resource_key,execution_id) VALUES (?,?,?,?)""", (*scope, execution_id))
    return True


def _acquire_running(connection, workflow, execution_id, key):
    organization, department, _ = _scope(workflow, key)
    row = connection.execute("""SELECT 1 FROM workflow_executions x JOIN workflows w ON x.workflow_id=w.id
        WHERE x.id=? AND x.status='RUNNING' AND w.id=? AND w.revision=?
        AND w.organization_id=? AND w.department_id=? AND x.department_id=?""",
        (execution_id, workflow.id, workflow.revision, organization, department, department)).fetchone()
    return bool(row and _acquire(connection, workflow, execution_id, key))


def acquire_running(db, workflow, execution_id, key):
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        return _acquire_running(connection, workflow, execution_id, key)


def settle_claimed_resource(connection, workflow, execution_id, key):
    """Decide the resource on the caller's execution-claim transaction."""
    if _acquire_running(connection, workflow, execution_id, key):
        return True
    connection.execute("""UPDATE workflow_executions SET status='FAILED',completed_at=?,error_message=?
        WHERE id=? AND status='RUNNING'""", (datetime.now().isoformat(), BUSY_MESSAGE, execution_id))
    return False


def claim_resource_run(db, workflow, execution_id, trigger_type, payload, payload_hash, computed_hash,
                       *, key, create_if_missing, statuses):
    """Commit RUNNING and resource ownership together for ordinary execution admission."""
    now = datetime.now().isoformat()
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT workflow_id,trigger_type,payload_hash,status FROM workflow_executions WHERE id=?',
                                 (execution_id,)).fetchone()
        if row:
            if row['workflow_id'] != workflow.id:
                raise ValueError('Execution belongs to another workflow.')
            if row['trigger_type'] != trigger_type:
                raise ValueError('Execution trigger does not match admission.')
            if row['trigger_type'] == 'MANUAL' and row['payload_hash'] not in (None, computed_hash):
                raise ValueError('Queued workflow revision or input changed before admission.')
            if row['status'] not in statuses:
                return False
            connection.execute("""UPDATE workflow_executions SET status='RUNNING',started_at=?,payload_hash=?
                WHERE id=?""", (now, payload_hash, execution_id))
        else:
            if not create_if_missing:
                return False
            connection.execute("""INSERT INTO workflow_executions
                (id,workflow_id,trigger_type,trigger_payload,department_id,payload_hash,status,started_at,created_at)
                VALUES (?,?,?,?,?,?,'RUNNING',?,?)""", (execution_id, workflow.id, trigger_type,
                json.dumps(payload) if payload is not None else None, workflow.department_id, payload_hash, now, now))
        acquired = settle_claimed_resource(connection, workflow, execution_id, key)
    if not acquired:
        raise ResourceBusy(BUSY_MESSAGE)
    return True


def lease_webhook_offers(db, *, now=None):
    now = time.time() if now is None else now
    deferred = now + 60
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        rows = connection.execute("""SELECT d.*, w.revision,w.is_active,w.webhook_enabled,w.organization_id AS current_org,
                w.department_id AS current_department
            FROM workflow_webhook_dispatches d JOIN workflow_executions x ON x.id=d.execution_id AND x.status='QUEUED'
            JOIN workflows w ON w.id=d.workflow_id
            WHERE d.next_offer_at<=? AND d.ready_at<=? AND NOT EXISTS (SELECT 1 FROM workflow_resource_locks l
                WHERE l.organization_id=d.organization_id AND l.department_id=d.department_id AND l.resource_key=d.resource_key)
            ORDER BY d.ready_at,d.execution_id LIMIT 20""", (now, now)).fetchall()
        offers = []
        for row in rows:
            if not _current_webhook(row):
                _fail_queued(connection, row['execution_id'])
                continue
            connection.execute('UPDATE workflow_webhook_dispatches SET next_offer_at=? WHERE execution_id=?',
                               (deferred, row['execution_id']))
            offers.append({**dict(row), 'next_offer_at': deferred})
        connection.commit()
    return offers


def confirm_offer(db, offer):
    with db._get_connection() as connection:
        connection.execute('UPDATE workflow_webhook_dispatches SET next_offer_at=NULL WHERE execution_id=? AND next_offer_at=?',
                           (offer['execution_id'], offer['next_offer_at']))
        connection.commit()


def release_clean(db, execution_id):
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _mark_paused_clean(connection, execution_id)
        _release_terminal(connection, execution_id)
        connection.commit()


def _mark_paused_clean(connection, execution_id):
    connection.execute("""UPDATE workflow_resource_locks SET paused_clean=1 WHERE execution_id=? AND EXISTS (
        SELECT 1 FROM workflow_executions x WHERE x.id=workflow_resource_locks.execution_id AND x.status='WAITING_APPROVAL')
        AND NOT EXISTS (SELECT 1 FROM workflow_repo_workspaces r WHERE r.execution_id=workflow_resource_locks.execution_id
                         AND COALESCE(json_extract(r.workspace_json,'$.state'),'')<>'RELEASED')""", (execution_id,))


def _release_terminal(connection, execution_id):
    connection.execute("""WITH RECURSIVE owned(run_id) AS (
        SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND task_run_id IS NOT NULL
        UNION SELECT t.run_id FROM task_runs t JOIN owned o ON t.parent_task_id=o.run_id OR t.root_task_id=o.run_id
    ) DELETE FROM workflow_resource_locks WHERE execution_id=? AND EXISTS (
        SELECT 1 FROM workflow_executions x WHERE x.id=workflow_resource_locks.execution_id
        AND x.status IN ('COMPLETED','FAILED','CANCELLED'))
        AND NOT EXISTS (SELECT 1 FROM workflow_repo_workspaces r WHERE r.execution_id=workflow_resource_locks.execution_id
                         AND COALESCE(json_extract(r.workspace_json,'$.state'),'')<>'RELEASED')
        AND NOT EXISTS (SELECT 1 FROM workflow_step_runs s WHERE s.execution_id=workflow_resource_locks.execution_id
                         AND s.status NOT IN ('COMPLETED','FAILED','CANCELLED','SKIPPED'))
        AND NOT EXISTS (SELECT 1 FROM owned LEFT JOIN task_runs t ON t.run_id=owned.run_id
                         WHERE t.run_id IS NULL OR LOWER(t.status) NOT IN ('completed','failed','cancelled'))""",
        (execution_id, execution_id))


def release_rejected_pause(connection, execution_id):
    if connection.execute('SELECT 1 FROM workflow_resource_locks WHERE execution_id=? AND paused_clean=1',
                          (execution_id,)).fetchone():
        _release_terminal(connection, execution_id)
