"""Durable shared DAG ownership before any sandbox or step dispatch."""
_IDENTITY_COLUMNS = 'execution_id organization_id department_id workflow_id workflow_revision host_id root'
SCHEMA_COLUMNS = _IDENTITY_COLUMNS + ' recovered_at'


def install_shared_run_admissions(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_workflow_runs (
            execution_id TEXT PRIMARY KEY,
            organization_id TEXT NOT NULL,
            department_id TEXT NOT NULL,
            workflow_id TEXT NOT NULL,
            workflow_revision INTEGER NOT NULL,
            host_id TEXT NOT NULL,
            root TEXT NOT NULL,
            recovered_at TEXT
        )
    """)


def shared_run_owner(db, execution_id):
    with db._get_connection() as conn:
        row = conn.execute('SELECT * FROM shared_workflow_runs WHERE execution_id = ?', (execution_id,)).fetchone()
        return dict(row) if row else None


def admit_shared_run(controller, workflow, execution_id, *, resume, channel_claimed, payload_hash=None):
    identity = (execution_id, workflow.organization_id, workflow.department_id, workflow.id,
                workflow.revision, controller.host_id, str(controller.root))
    if not workflow.organization_id or not workflow.department_id:
        raise ValueError('Shared runs require a scoped organization and department.')
    if resume:
        row = shared_run_owner(controller.db, execution_id)
        if (row is None or row['recovered_at'] is not None
                or tuple(row[field] for field in _IDENTITY_COLUMNS.split()) != identity):
            raise ValueError('Shared continuation does not match the owning host and workflow revision.')
        return
    with controller.db._get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO shared_workflow_runs
            (execution_id, organization_id, department_id, workflow_id, workflow_revision, host_id, root)
            SELECT ?, ?, ?, ?, ?, ?, ?
            WHERE EXISTS (
                SELECT 1 FROM workflows WHERE id=? AND organization_id=? AND department_id=? AND revision=?
            ) AND NOT EXISTS (
                SELECT 1 FROM workflow_executions WHERE id=? AND
                (workflow_id<>? OR department_id IS NOT ? OR
                    (payload_hash IS NOT NULL AND payload_hash IS NOT ?) OR (
                    status NOT IN ('QUEUED', 'PENDING') AND NOT (? AND status='RUNNING' AND trigger_type='CHANNEL')
                ))
            )
            ON CONFLICT(execution_id) DO NOTHING
        """, (*identity, workflow.id, workflow.organization_id, workflow.department_id, workflow.revision,
              execution_id, workflow.id, workflow.department_id, payload_hash, channel_claimed))
        if cursor.rowcount != 1:
            raise ValueError('This shared execution already has an owning dispatch or its saved revision changed.')


def mark_run_recovered(db, owner):
    with db._get_connection() as conn:
        conn.execute("""
            UPDATE shared_workflow_runs SET recovered_at=COALESCE(recovered_at, CURRENT_TIMESTAMP)
            WHERE execution_id=? AND organization_id=? AND host_id=? AND root=?
        """, (owner['execution_id'], owner['organization_id'], owner['host_id'], owner['root']))


def finish_shared_task(db, run, *, error=None, exit_code=None):
    """Set the owned task's outcome without replacing a concurrent cancellation."""
    status = 'completed' if error is None else 'failed'
    with db._get_connection() as conn:
        conn.execute("""
            UPDATE task_runs SET status=?, error=?, exit_code=COALESCE(?, exit_code), ended_at=CURRENT_TIMESTAMP
            WHERE run_id=? AND organization_id=? AND agent_id=?
              AND (LOWER(status)='running' OR (?='failed' AND LOWER(status)='completed'))
        """, (status, error, exit_code, run.run_id, run.organization_id, run.agent_id, status))
    current = db.get_task_run(run.run_id)
    if current is None or (current.organization_id, current.agent_id) != (run.organization_id, run.agent_id):
        raise ValueError('Shared task ownership changed before finalization.')
    return current


def shared_execution_ids(db, execution_ids):
    """Identify shared executions for path redaction in authorized list results."""
    if not execution_ids:
        return set()
    placeholders = ','.join('?' for _ in execution_ids)
    with db._get_connection() as conn:
        tables = conn.execute("""
            SELECT name FROM sqlite_master WHERE type='table'
            AND name IN ('shared_workflow_runs', 'shared_run_workspaces')
        """).fetchall()
        return {
            row['execution_id']
            for table in tables
            for row in conn.execute(
                f"SELECT execution_id FROM {table['name']} WHERE execution_id IN ({placeholders})",
                execution_ids,
            )
        }


def shared_run_recovery_status(db, execution, organization_id):
    """Return None for legacy runs, otherwise whether scoped recovery applies."""
    with db._get_connection() as conn:
        if conn.execute("""SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND
            name IN ('shared_workflow_runs', 'shared_run_workspaces')""").fetchone()[0] != 2:
            return None
        row = conn.execute("""
            SELECT a.recovered_at, s.state FROM shared_workflow_runs a
            LEFT JOIN shared_run_workspaces s ON s.execution_id=a.execution_id
            WHERE a.execution_id=? AND a.organization_id=? AND a.workflow_id=? AND a.department_id=?
        """, (execution.id, organization_id, execution.workflow_id, execution.department_id)).fetchone()
    if row is None:
        return None
    return (execution.status in ('RUNNING', 'FAILED', 'CANCELLED')
            and row['recovered_at'] is None and row['state'] != 'RELEASED')
