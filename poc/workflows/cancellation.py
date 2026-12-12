"""Execution-owner helpers for durable workflow cancellation."""
from .execution_models import WorkflowStepResult


def cancellation_requested(db, execution_id):
    execution = db.get_workflow_execution(execution_id)
    return execution is not None and execution.status in ('CANCELLING', 'CANCELLED')


def stopped_before_start(step):
    return WorkflowStepResult(step_key=step.key, status='CANCELLED', task_run_id='',
                              error='Workflow cancellation prevented step admission.')


def admit_step(db, task, record):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute("SELECT 1 FROM workflow_executions WHERE id=? AND status='RUNNING'",
                            (record['execution_id'],)).fetchone():
            return False
        db.save_task_run(task, connection=conn)
        db.save_workflow_step_run(record, connection=conn)
        return True


def finish_execution(db, runtime, execution_id, cleanup_confirmed, *, cancellation_step_keys=(), **fields):
    """Keep a requested stop pending until the owner has reaped its tasks."""
    execution = db.update_workflow_execution(execution_id, **fields)
    if cleanup_confirmed and execution and execution.status in ('COMPLETED', 'FAILED', 'CANCELLED'):
        from storage.workflow_resource_locks import release_clean
        release_clean(db, execution_id)
    if not execution or execution.status != 'CANCELLING' or not cleanup_confirmed:
        return execution
    with db._get_connection() as conn:
        owned = [row['run_id'] for row in conn.execute("""
            WITH RECURSIVE tasks(run_id) AS (
                SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND task_run_id IS NOT NULL
                UNION SELECT t.run_id FROM task_runs t JOIN tasks
                    ON tasks.run_id=t.parent_task_id OR tasks.run_id=t.root_task_id
            )
            SELECT run_id FROM tasks
        """, (execution_id,))]
    if runtime:
        try:
            for task_id in owned:
                if runtime.get_run_status(task_id) is not None and not runtime.stop_workflow_task(task_id):
                    return execution
        except (AttributeError, OSError, RuntimeError):
            return execution
    result = db.update_workflow_execution(execution_id, finish_cancellation=True,
                                          cancellation_step_keys=cancellation_step_keys, **fields)
    if result and result.status == 'CANCELLED':
        from storage.workflow_resource_locks import release_clean
        release_clean(db, execution_id)
    return result
