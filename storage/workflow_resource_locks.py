"""SQLite lock owners and the debounced webhook outbox."""
import json
import time
import uuid
from datetime import datetime
from .workflow_resource_recovery import TASK_CLEANUP_CONFIRMED


class ResourceBusy(ValueError):
    """Another execution owns the resource or current admission has changed."""


BUSY_MESSAGE = 'Workflow resource is busy or admission changed.'
PRE_DISPATCH_SECONDS = 60
PRE_DISPATCH_EXPIRED = 'Workflow resource admission expired before dispatch.'


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS workflow_resource_locks (
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL, resource_key TEXT NOT NULL,
        execution_id TEXT NOT NULL UNIQUE, paused_clean INTEGER NOT NULL DEFAULT 0,
        pre_dispatch_until REAL CHECK(pre_dispatch_until IS NULL OR pre_dispatch_until>0),
        PRIMARY KEY(organization_id, department_id, resource_key)
    )""")
    if 'pre_dispatch_until' not in {row[1] for row in connection.execute('PRAGMA table_info(workflow_resource_locks)')}:
        connection.execute('''ALTER TABLE workflow_resource_locks ADD COLUMN pre_dispatch_until REAL
            CHECK(pre_dispatch_until IS NULL OR pre_dispatch_until>0)''')
    connection.execute('''CREATE INDEX IF NOT EXISTS idx_workflow_resource_pre_dispatch
        ON workflow_resource_locks(pre_dispatch_until) WHERE pre_dispatch_until IS NOT NULL''')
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
        elif not _acquire(connection, workflow, execution_id, row['resource_key'], now=now):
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


def _acquire(connection, workflow, execution_id, key, *, now=None):
    now = time.time() if now is None else now
    scope = _scope(workflow, key)
    owner = connection.execute("""SELECT execution_id,pre_dispatch_until,paused_clean FROM workflow_resource_locks
        WHERE organization_id=? AND department_id=? AND resource_key=?""", scope).fetchone()
    if (owner and owner['execution_id'] != execution_id and owner['pre_dispatch_until'] is not None
            and owner['pre_dispatch_until'] <= now):
        if _retire_pre_dispatch(connection, owner['execution_id'], PRE_DISPATCH_EXPIRED):
            owner = None
    if owner and owner['execution_id'] != execution_id and owner['paused_clean']:
        if _release_terminal(connection, owner['execution_id'], require_receipts=True):
            owner = None
    if owner:
        return owner['execution_id'] == execution_id
    connection.execute("""INSERT INTO workflow_resource_locks
        (organization_id,department_id,resource_key,execution_id,pre_dispatch_until) VALUES (?,?,?,?,?)""",
        (*scope, execution_id, now + PRE_DISPATCH_SECONDS))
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


_PRE_DISPATCH_STATE = """
    SELECT x.id,x.status,x.workflow_id,l.organization_id,l.department_id,l.resource_key,l.pre_dispatch_until
    FROM workflow_executions x
    JOIN workflow_resource_locks l ON l.execution_id=x.id
    WHERE l.pre_dispatch_until IS NOT NULL AND x.sandbox_path IS NULL
      AND x.status IN ('RUNNING','CANCELLING','FAILED','CANCELLED')
      AND NOT EXISTS (SELECT 1 FROM workflow_step_runs s WHERE s.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_repo_workspaces r WHERE r.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_execution_tool_contexts c WHERE c.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_tool_scopes s WHERE s.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_approvals a WHERE a.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_dag_approvals a WHERE a.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM workflow_agent_sessions a WHERE a.execution_id=x.id)
      AND NOT EXISTS (SELECT 1 FROM hosted_model_requests m WHERE m.execution_id=x.id)
"""


def _retire_pre_dispatch(connection, execution_id, reason):
    """Retire only an unactivated claim without any persisted execution effects."""
    state = connection.execute(_PRE_DISPATCH_STATE + ' AND x.id=?', (execution_id,)).fetchone()
    if state is None:
        return False
    if state['status'] in ('RUNNING', 'CANCELLING'):
        cancelled = state['status'] == 'CANCELLING'
        connection.execute("""UPDATE workflow_executions SET status=?,completed_at=?,error_message=? WHERE id=?""",
            ('CANCELLED' if cancelled else 'FAILED', datetime.now().isoformat(),
             'Workflow cancelled before dispatch.' if cancelled else reason, execution_id))
    _release_terminal(connection, execution_id)
    return connection.execute('SELECT 1 FROM workflow_resource_locks WHERE execution_id=?',
                              (execution_id,)).fetchone() is None


def begin_resource_dispatch(db, workflow, execution_id, key, *, now=None):
    """Consume the unexpired pre-dispatch authority before the first execution effect."""
    now = time.time() if now is None else now
    scope = _scope(workflow, key)
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute(_PRE_DISPATCH_STATE + ' AND x.id=?', (execution_id,)).fetchone()
        if row is None:
            current = connection.execute('SELECT status FROM workflow_executions WHERE id=?', (execution_id,)).fetchone()
            if current and current['status'] in ('FAILED', 'CANCELLED'):
                return False
            raise ResourceBusy('Workflow has no unused resource dispatch authority.')
        if row['workflow_id'] != workflow.id or (row['organization_id'], row['department_id'], row['resource_key']) != scope:
            raise ResourceBusy('Workflow resource dispatch authority has a different scope.')
        if row['status'] != 'RUNNING' or row['pre_dispatch_until'] <= now:
            _retire_pre_dispatch(connection, execution_id, PRE_DISPATCH_EXPIRED)
            return False
        activated = connection.execute("""UPDATE workflow_resource_locks SET pre_dispatch_until=NULL
            WHERE execution_id=? AND organization_id=? AND department_id=? AND resource_key=?
              AND EXISTS (SELECT 1 FROM workflow_executions x JOIN workflows w ON w.id=x.workflow_id
                WHERE x.id=? AND x.status='RUNNING' AND w.id=? AND w.revision=?
                  AND w.organization_id=? AND w.department_id=? AND x.department_id=?)""",
            (execution_id, *scope, execution_id, workflow.id, workflow.revision,
             workflow.organization_id, workflow.department_id, workflow.department_id)).rowcount
        if not activated:
            _retire_pre_dispatch(connection, execution_id, BUSY_MESSAGE)
        return bool(activated)


def lease_webhook_offers(db, *, now=None):
    now = time.time() if now is None else now
    deferred = now + 60
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        expired = connection.execute(_PRE_DISPATCH_STATE +
            ' AND l.pre_dispatch_until<=? ORDER BY l.pre_dispatch_until,x.id LIMIT 20', (now,)).fetchall()
        for row in expired:
            _retire_pre_dispatch(connection, row['id'], PRE_DISPATCH_EXPIRED)
        _recover_clean_terminal(connection)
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
        mark_terminal_cleanup(connection, execution_id)
        _release_terminal(connection, execution_id)
        connection.commit()


def _mark_paused_clean(connection, execution_id):
    connection.execute("""UPDATE workflow_resource_locks SET paused_clean=1 WHERE execution_id=? AND EXISTS (
        SELECT 1 FROM workflow_executions x WHERE x.id=workflow_resource_locks.execution_id AND x.status='WAITING_APPROVAL')
        AND NOT EXISTS (SELECT 1 FROM workflow_repo_workspaces r WHERE r.execution_id=workflow_resource_locks.execution_id
                         AND COALESCE(json_extract(CASE WHEN json_valid(r.workspace_json) THEN r.workspace_json ELSE '{}' END,'$.state'),'')<>'RELEASED')""", (execution_id,))


def mark_terminal_cleanup(connection, execution_id):
    """Retain the outer sandbox's confirmed cleanup if a descendant is still settling."""
    connection.execute("""UPDATE workflow_resource_locks SET paused_clean=1 WHERE execution_id=? AND EXISTS (
        SELECT 1 FROM workflow_executions x WHERE x.id=workflow_resource_locks.execution_id
        AND x.status IN ('COMPLETED','FAILED','CANCELLED'))""", (execution_id,))


_TERMINAL_ELIGIBLE = """EXISTS (
        SELECT 1 FROM workflow_executions x WHERE x.id=workflow_resource_locks.execution_id
        AND x.status IN ('COMPLETED','FAILED','CANCELLED'))
        AND NOT EXISTS (SELECT 1 FROM workflow_repo_workspaces r WHERE r.execution_id=workflow_resource_locks.execution_id
                         AND COALESCE(json_extract(CASE WHEN json_valid(r.workspace_json) THEN r.workspace_json ELSE '{}' END,'$.state'),'')<>'RELEASED')
        AND NOT EXISTS (SELECT 1 FROM workflow_step_runs s WHERE s.execution_id=workflow_resource_locks.execution_id
                         AND s.status NOT IN ('COMPLETED','FAILED','CANCELLED','SKIPPED'))
        AND NOT EXISTS (WITH RECURSIVE owned(run_id) AS (
            SELECT task_run_id FROM workflow_step_runs WHERE execution_id=workflow_resource_locks.execution_id AND task_run_id IS NOT NULL
            UNION SELECT t.run_id FROM task_runs t JOIN owned o ON t.parent_task_id=o.run_id OR t.root_task_id=o.run_id
        ) SELECT 1 FROM owned LEFT JOIN task_runs t ON t.run_id=owned.run_id
            WHERE t.run_id IS NULL OR LOWER(t.status) NOT IN ('completed','failed','cancelled')
              OR ((? OR NOT EXISTS (SELECT 1 FROM workflow_step_runs s WHERE s.execution_id=workflow_resource_locks.execution_id
                    AND s.task_run_id=t.run_id)) AND NOT """ + TASK_CLEANUP_CONFIRMED + '))'


def _release_terminal(connection, execution_id, *, require_receipts=False):
    return connection.execute('DELETE FROM workflow_resource_locks WHERE execution_id=? AND ' +
                              _TERMINAL_ELIGIBLE, (execution_id, require_receipts)).rowcount == 1


def _recover_clean_terminal(connection):
    """Retire only terminal owners with a saved outer cleanup and exact task receipts."""
    connection.execute('''DELETE FROM workflow_resource_locks WHERE execution_id IN (
        SELECT execution_id FROM workflow_resource_locks WHERE paused_clean=1 AND ''' +
        _TERMINAL_ELIGIBLE + ' ORDER BY execution_id LIMIT 20)', (True,))


def release_rejected_pause(connection, execution_id):
    if connection.execute('SELECT 1 FROM workflow_resource_locks WHERE execution_id=? AND paused_clean=1',
                          (execution_id,)).fetchone():
        _release_terminal(connection, execution_id)
