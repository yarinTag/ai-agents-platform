"""Persist final run/chat state and release resources after execution."""

import logging
import subprocess
import threading
from datetime import datetime

from .models import AgentRun, TaskStatus
from .processes import terminate_process

logger = logging.getLogger(__name__)


def record_response(adapter, run: AgentRun, *, personal_hosted=False):
    database = adapter.services.database()
    database.save_task_run(run)
    if run.status not in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.WAITING_INPUT):
        return
    if not run.agent_id:
        return
    try:
        if personal_hosted:
            from .claude_hosted.personal_policy import personal_context
            personal_context(database, run, starting=True)
            with database._get_connection() as conn:
                matches = conn.execute('''SELECT id FROM agent_conversations
                    WHERE task_id=? AND agent_id=? AND project_id IS ? LIMIT 2''',
                    (run.run_id, run.agent_id, run.project_id)).fetchall()
            if len(matches) != 1:
                return
            conversation_id = matches[0]['id']
        else:
            from storage.sessions import task_conversation_ids
            matches = task_conversation_ids(database, run)
            if len(matches) > 1:
                return
            conversation_id = (matches[0] if matches else
                               database.get_or_create_conversation(run.agent_id, project_id=run.project_id)['id'])
        status = run.status.value if hasattr(run.status, "value") else str(run.status)
        content = (
            run.result if status in ("completed", "waiting_input") and run.result
            else run.error or "Task completed."
        )
        if database.has_chat_message_for_task(run.agent_id, run.run_id, "ASSISTANT", content=content):
            return
        message = database.save_chat_message({
            "conversation_id": conversation_id,
            "agent_id": run.agent_id,
            "task_id": run.run_id,
            "sender_type": "ASSISTANT",
            "message_type": "CHAT",
            "content": content,
            "metadata": {
                "task_id": run.run_id,
                "status": status,
                "prompt": run.prompt,
                "exit_code": run.exit_code,
                "started_at": run.started_at.isoformat() if run.started_at else None,
                "ended_at": run.ended_at.isoformat() if run.ended_at else None,
            },
        })
        try:
            if adapter.services.publish_chat:
                adapter.services.publish_chat(run, message)
        except Exception:
            logger.debug("Chat event publication unavailable", exc_info=True)
    except Exception as error:
        logger.warning("Failed to record task response to chat: %s", error)


def finalize_run(adapter, run: AgentRun, *, playground: bool = False, private_session=False, session_turn=None,
                 personal_hosted=False, hosted_session_clean=None):
    run_id = run.run_id
    terminal = (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED)
    # Only explicit cancellation sets this event before finalization. A reader
    # or provider failure concurrent with the stop must preserve that decision.
    stop_event = adapter._stop_events.get(run_id)
    if stop_event is not None and stop_event.is_set():
        run.status = TaskStatus.CANCELLED
        run.error = "Task cancelled"
    process = adapter._processes.get(run_id)
    if process is not None:
        try:
            if run.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            terminate_process(process)
            run.exit_code = process.poll()
            if run.exit_code is None:
                raise RuntimeError('Worker exit was not confirmed.')
            if stop_event is not None and stop_event.is_set():
                run.status, run.error = TaskStatus.CANCELLED, 'Task cancelled'
            elif run.status == TaskStatus.COMPLETED and run.exit_code != 0:
                run.status, run.error = TaskStatus.FAILED, 'Worker exited unsuccessfully after reporting a result.'
        except Exception:
            # A process that might remain alive must retain its runtime ownership.
            logger.warning('Could not confirm worker termination for %s', run_id, exc_info=True)
            run.status, run.error, run.ended_at = TaskStatus.RUNNING, 'Worker termination is unresolved.', None
            if stop_event is not None:
                stop_event.set()
            adapter._execution_threads.pop(threading.current_thread(), None)
            return
    run.ended_at = datetime.now() if run.status in terminal else None
    saved = False
    try:
        if playground or private_session:
            adapter.services.database().save_task_run(run)
        else:
            record_response(adapter, run, personal_hosted=personal_hosted)
        saved = True
    except Exception as error:
        logger.warning("Failed to save task run to DB: %s", error)

    if not playground and not private_session and run.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
        completion = adapter.on_task_completed or adapter.services.complete
        if completion:
            try:
                completion(run)
            except Exception as error:
                logger.error("Completion callback failed for %s: %s", run_id, error)

    if run_id in adapter._stop_events:
        adapter._stop_events[run_id].set()
    if run.status in terminal:
        adapter._subscriptions.close_run(run_id)
    stderr_thread = adapter._stderr_threads.pop(run_id, None)
    if stderr_thread is not None and stderr_thread.is_alive():
        stderr_thread.join(timeout=1)
    adapter._processes.pop(run_id, None)
    adapter._event_queues.pop(run_id, None)
    adapter._reader_threads.pop(run_id, None)
    adapter._stop_events.pop(run_id, None)
    stopped = (process is not None and process.poll() is not None
               if hosted_session_clean is None else hosted_session_clean)
    try:
        if saved and session_turn is not None and stopped:
            from storage.workflow_agent_sessions import record_turn
            record_turn(adapter.services.database(), run_id, session_turn)
        if saved and stopped and run.status in terminal:
            from storage.workflow_resource_recovery import record_task_cleanup
            try:
                record_task_cleanup(adapter.services.database(), run)
            except Exception:
                logger.warning('Resource cleanup evidence could not be saved for %s', run_id)
    finally:
        adapter._execution_threads.pop(threading.current_thread(), None)
