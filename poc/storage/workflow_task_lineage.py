"""Current workflow ownership for delegated task admission and parent continuation."""


def task_origins(conn, *task_ids):
    """Resolve every surviving workflow step origin through parent/root ancestry."""
    values = ','.join('(?)' for _ in task_ids)
    return conn.execute(f'''WITH RECURSIVE lineage(run_id) AS (
        VALUES {values}
        UNION SELECT t.parent_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
            WHERE t.parent_task_id IS NOT NULL
        UNION SELECT t.root_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
            WHERE t.root_task_id IS NOT NULL)
        SELECT DISTINCT e.id,e.status,e.department_id,w.organization_id,w.department_id AS workflow_department,
            s.id AS step_id,s.status AS step_status FROM lineage l
        JOIN workflow_step_runs s ON s.task_run_id=l.run_id
        JOIN workflow_executions e ON e.id=s.execution_id JOIN workflows w ON w.id=e.workflow_id''', task_ids).fetchall()


def require_new_child_authority(conn, run):
    """Fence first insertion of workflow descendants against finalization and cancellation."""
    if not (run.parent_task_id or run.root_task_id):
        return
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    if conn.execute('SELECT 1 FROM task_runs WHERE run_id=?', (run.run_id,)).fetchone():
        return
    origins = task_origins(conn, run.parent_task_id, run.root_task_id)
    if not origins:
        return
    if len(origins) != 1:
        raise ValueError('Delegated task has ambiguous workflow ownership.')
    origin = origins[0]
    agent = conn.execute('SELECT organization_id,department_id FROM agents WHERE id=?', (run.agent_id,)).fetchone()
    if (origin['status'] != 'RUNNING' or origin['step_status'] != 'RUNNING'
            or origin['department_id'] != origin['workflow_department']
            or not agent or agent['organization_id'] != run.organization_id
            or run.organization_id != origin['organization_id']
            or agent['department_id'] not in (None, origin['department_id'])):
        raise ValueError('Workflow no longer authorizes this delegated task.')
