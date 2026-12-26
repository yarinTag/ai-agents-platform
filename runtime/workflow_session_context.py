"""Recognize interactive workflow turns from persisted task lineage."""
from storage.workflow_agent_sessions import authorize_start
from workflows.agent_session_config import session_configuration
from workflows.parser import WorkflowParser


def interactive_task(db, task_id):
    if not task_id or not task_id.startswith('wf_task_'):
        return None
    with db._get_connection() as connection:
        row = connection.execute("""SELECT x.id AS execution_id,w.organization_id,s.step_key,w.definition_json,
                EXISTS(SELECT 1 FROM workflow_agent_turns t WHERE t.task_id=s.task_run_id) AS session_admitted
            FROM workflow_step_runs s JOIN workflow_executions x ON x.id=s.execution_id
            JOIN workflows w ON w.id=x.workflow_id WHERE s.task_run_id=?""", (task_id,)).fetchone()
    if not row:
        return None
    definition = WorkflowParser.from_json(row['definition_json'])
    step = next((item for item in definition.steps if item.key == row['step_key']), None)
    if step and session_configuration(step):
        return dict(row)
    return {**dict(row), 'revoked': True} if row['session_admitted'] else None


def validate_interactive_launch(adapter, task_id, session_id, token, *, fork=False, explicit_prompt=True):
    if not task_id or not task_id.startswith('wf_task_'):
        if token:
            raise ValueError('Interactive claim requires its persisted task.')
        return
    db = adapter.services.database()
    identity = interactive_task(db, task_id)
    if identity:
        if identity.get('revoked') or fork or not explicit_prompt:
            raise ValueError('Interactive workflow history cannot be forked or resumed generically.')
        return identity
    elif token:
        raise ValueError('Interactive claim requires its persisted workflow step.')


def reserve_interactive_launch(adapter, identity, task_id, session_id, token):
    """Reserve only after synchronous runtime/configuration checks have passed."""
    if not identity:
        return None
    if (task_id in adapter._processes or task_id in adapter._execution_threads.values()
            or task_id in adapter._stop_events):
        raise ValueError('The prior interactive runtime owner has not settled.')
    return authorize_start(adapter.services.database(), task_id, identity['organization_id'],
                           identity['execution_id'], session_id, token)


def launch_worker_thread(adapter, run, agent, project, prompt, session_id, fork, turn):
    import threading
    from datetime import datetime
    from runtime.models import TaskStatus
    from storage.workflow_agent_sessions import record_turn

    thread = threading.Thread(target=adapter._execute_task,
        args=(run.run_id, agent, project, prompt, session_id, fork), daemon=True)
    adapter._execution_threads[thread] = run.run_id
    try:
        thread.start()
    except RuntimeError:
        if thread.ident is None:
            adapter._execution_threads.pop(thread, None)
            if turn is not None:
                # Thread.start rejected before a worker existed. Keep the
                # receipt active if durable failure settlement itself fails.
                db = adapter.services.database()
                run.status, run.error, run.ended_at = TaskStatus.FAILED, 'Interactive worker could not start.', datetime.now()
                db.save_task_run(run)
                record_turn(db, run.run_id, turn)
        raise
