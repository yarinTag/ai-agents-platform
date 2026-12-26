"""Stop only task attempts owned by this runtime and await process cleanup."""
import time

from .models import TaskStatus


def workflow_stop_requested(db, task_id):
    from storage.workflow_task_lineage import task_origins
    with db._get_connection() as conn:
        origins = task_origins(conn, task_id)
        if not origins:
            return False
        if len(origins) != 1:
            return True
        origin = origins[0]
        if origin['status'] == origin['step_status'] == 'RUNNING':
            return False
        if origin['status'] == origin['step_status'] == 'WAITING_INPUT':
            return not conn.execute('SELECT 1 FROM workflow_agent_sessions WHERE task_id=? AND execution_id=?',
                                    (task_id, origin['id'])).fetchone()
        return True


def stop_owned_workflow_task(adapter, task_id, timeout=12):
    run = adapter.get_run_status(task_id)
    if run is None:
        return False
    adapter.cancel_run(task_id)
    return wait_owned_workflow_task(adapter, task_id, timeout=timeout)


def wait_owned_workflow_task(adapter, task_id, timeout=12, *, confirm_undispatched=False):
    """Wait for the exact runtime owner to finish callbacks and process cleanup."""
    run = adapter.get_run_status(task_id)
    if confirm_undispatched:
        # A synchronous launch failure can be definite only for this concrete host.
        return (run is None and task_id not in adapter._execution_threads.values()
                and all(task_id not in registry for registry in (adapter._processes, adapter._event_queues,
                    adapter._reader_threads, adapter._stderr_threads, adapter._stop_events)))
    if run is None:
        return False
    deadline = time.monotonic() + timeout
    process = adapter._processes.get(task_id)
    for thread, owned_task in list(adapter._execution_threads.items()):
        if owned_task == task_id:
            thread.join(timeout=max(0, deadline - time.monotonic()))
    current = adapter.services.database().get_task_run(task_id)
    if (process is not None and process.poll() is not None and adapter._processes.get(task_id) is process
            and task_id not in adapter._execution_threads.values() and current is not None
            and current.status in (TaskStatus.CANCELLED, TaskStatus.COMPLETED, TaskStatus.FAILED)):
        # Recover bookkeeping after a previous termination attempt could not finish.
        readers = [registry.get(task_id) for registry in (adapter._reader_threads, adapter._stderr_threads)]
        for reader in readers:
            if reader is not None and reader.is_alive():
                reader.join(timeout=max(0, deadline - time.monotonic()))
        if all(reader is None or not reader.is_alive() for reader in readers) and adapter._processes.get(task_id) is process:
            adapter._processes.pop(task_id, None)
            for registry in (adapter._reader_threads, adapter._stderr_threads, adapter._event_queues, adapter._stop_events):
                registry.pop(task_id, None)
    confirmed = (
        current is not None and current.created_at == run.created_at and current.agent_id == run.agent_id
        and current.organization_id == run.organization_id
        and current.status in (TaskStatus.CANCELLED, TaskStatus.COMPLETED, TaskStatus.FAILED)
        and task_id not in adapter._processes
        and task_id not in list(adapter._execution_threads.values())
        and (process is None or process.poll() is not None)
    )
    if confirmed:
        from storage.workflow_resource_recovery import record_task_cleanup
        record_task_cleanup(adapter.services.database(), current)
    return confirmed
