"""Serialize personal hosted launch from admission through task finalization."""
import threading

from runtime.models import TaskStatus
from runtime.direct_pricing import pricing
from runtime.tool_activity import retain_tool_activity
from storage.hosted_budget import task_usage
from storage.runtime_settings import OrganizationRuntimeSettings
from .personal_policy import NATIVE_PROVIDER, personal_context
from .policy import configured_image
from .session_checkpoint import checkpoint_root, checkpoint_lease
from .session_wire import require_session_id
from .worker import CLI_VERSION, SDK_VERSION


def launch_personal(adapter, task_id, agent_id, project_id, prompt, session_id, *, fork=False):
    if fork:
        raise ValueError('Personal hosted tasks cannot fork.')
    db = adapter.services.database()
    task = db.get_task_run(task_id) if task_id else None
    if (not task or (agent_id is not None and agent_id != task.agent_id)
            or (agent_id is not None and project_id != task.project_id)):
        raise ValueError('Personal hosted execution requires its original admitted task.')
    image = configured_image()
    root = checkpoint_root()
    if root is None:
        raise ValueError('Configure private hosted session storage before personal execution.')
    lease = checkpoint_lease(root, task_id)
    lease.__enter__()
    thread = None
    try:
        task = db.get_task_run(task_id)
        if task.status in (TaskStatus.RUNNING, TaskStatus.CANCELLED, TaskStatus.PENDING_APPROVAL):
            raise ValueError('The personal hosted task is unavailable for dispatch.')
        if session_id != task.session_id or (not session_id and task.status != TaskStatus.QUEUED):
            raise ValueError('Personal hosted history requires the exact saved session.')
        context, agent = personal_context(db, task, starting=True)
        credentials = OrganizationRuntimeSettings(db, context.organization_id)
        if not credentials.resolve_credential('direct_anthropic') or pricing('direct_anthropic', context.model)['rates'] is None:
            raise ValueError('Personal hosted execution requires an organization key and explicit token pricing.')
        if sum(process.poll() is None for process in adapter._processes.values()) >= adapter.max_concurrent_runs:
            raise ValueError('Platform concurrency limit reached. Try again later.')
        checkpoint = context.checkpoint(image, SDK_VERSION, CLI_VERSION)
        if session_id:
            if not isinstance(session_id, str) or not session_id.startswith('sdk_'):
                raise ValueError('The selected task does not own a native hosted session.')
            checkpoint.load(require_session_id(session_id.removeprefix('sdk_')))
            if task_usage(db, task_id)['uncertain']:
                raise ValueError('Hosted usage is unresolved for the selected task.')
        task.prompt = prompt if prompt is not None else task.prompt
        task.status = TaskStatus.QUEUED
        task.result = task.error = task.ended_at = None
        task.events = retain_tool_activity(task.events)
        db.save_task_run(task, replace_events=True)
        adapter._runs[task_id] = task

        def execute():
            try:
                adapter._executor.execute(task_id, agent, None, task.prompt, session_id, False, personal_hosted=context)
            finally:
                lease.__exit__(None, None, None)

        thread = threading.Thread(target=execute, daemon=True)
        adapter._execution_threads[thread] = task_id
        thread.start()
        return task_id
    except BaseException:
        if thread is not None:
            adapter._execution_threads.pop(thread, None)
        lease.__exit__(None, None, None)
        raise


def uses_personal_hosted(db, task_id, agent_id=None):
    if task_id and task_id.startswith(('wf_task_', 'pg_task_', 'review_')):
        return False
    task = db.get_task_run(task_id) if task_id else None
    if task and (task.session_id or '').startswith('sdk_'):
        return True
    agent = db.get_agent(task.agent_id if task else agent_id) if task or agent_id else None
    return bool(agent and agent.runtime_provider == NATIVE_PROVIDER)
