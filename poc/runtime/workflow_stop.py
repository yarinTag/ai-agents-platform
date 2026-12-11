"""Stop only task attempts owned by this runtime and await process cleanup."""
import time

from .models import TaskStatus


def workflow_stop_requested(db, task_id):
    if not task_id.startswith(('wf_task_', 'pg_task_', 'review_')):
        return False
    for origin in db.get_task_workflow_contexts(task_id):
        execution = db.get_workflow_execution(origin['workflow_execution_id'])
        if execution and execution.status in ('CANCELLING', 'CANCELLED'):
            return True
    return False


def stop_owned_workflow_task(adapter, task_id, timeout=12):
    run = adapter.get_run_status(task_id)
    if run is None:
        return False
    deadline = time.monotonic() + timeout
    process = adapter._processes.get(task_id)
    adapter.cancel_run(task_id)
    for thread, owned_task in list(adapter._execution_threads.items()):
        if owned_task == task_id:
            thread.join(timeout=max(0, deadline - time.monotonic()))
    return (
        run.status in (TaskStatus.CANCELLED, TaskStatus.COMPLETED, TaskStatus.FAILED)
        and task_id not in adapter._processes
        and task_id not in list(adapter._execution_threads.values())
        and (process is None or process.poll() is not None)
    )
