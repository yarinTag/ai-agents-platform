"""Complete a deterministic clone step and admit only its saved commit receipts."""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory, mkdtemp
import time
import uuid

from integrations.git_clone_step import authorize_sources, prepare_repositories
from integrations.tool_definitions import ToolAccessError
from runtime.models import TaskStatus
from .git_clone_config import clone_configuration

_COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def require_running(db, execution_id, task_id, deadline):
    if time.monotonic() >= deadline:
        raise ToolAccessError('Repository checkout exceeded its step deadline.')
    with db._get_connection() as conn:
        active = conn.execute("""SELECT 1 FROM workflow_executions x JOIN workflows w ON w.id=x.workflow_id
            JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id
            JOIN workflow_step_runs s ON s.execution_id=x.id JOIN task_runs t ON t.run_id=s.task_run_id
            WHERE x.id=? AND t.run_id=? AND x.status='RUNNING' AND t.status='running'
              AND t.organization_id=w.organization_id AND json_extract(c.context_json,'$.workflow_revision')=w.revision""",
            (execution_id, task_id)).fetchone()
    if not active:
        raise ToolAccessError('Repository checkout task, execution or revision is no longer current.')


def execute_clone(db, execution_id, step, task, configuration, *, output_sanitizer=None):
    deadline = time.monotonic() + min(step.timeout_seconds, 900)

    def authorize():
        require_running(db, execution_id, task.run_id, deadline)

    authorize()
    with TemporaryDirectory(prefix='platform-checkout-') as staging:
        result = prepare_repositories(db, execution_id, step, configuration, Path(staging) / 'checkout',
                                      require_active=authorize)
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if output_sanitizer is not None and output_sanitizer(step.key, encoded) != encoded:
        raise ToolAccessError('Checkout receipt did not pass the workflow security filter.')
    authorize_sources(db, execution_id, step, configuration)
    authorize()
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        current = connection.execute("""SELECT 1 FROM workflow_executions x JOIN workflows w ON w.id=x.workflow_id
            JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id JOIN task_runs t ON t.run_id=?
            WHERE x.id=? AND x.status='RUNNING' AND t.status='running'
              AND json_extract(c.context_json,'$.workflow_revision')=w.revision""", (task.run_id, execution_id)).fetchone()
        if not current:
            raise ToolAccessError('Checkout receipt is no longer eligible for commit.')
        task.status, task.result, task.structured_result = TaskStatus.COMPLETED, encoded, result
        task.ended_at = datetime.now()
        db.save_task_run(task, connection=connection)
        connection.commit()
    return task


def read_checkout(db, execution_id, source_key):
    """Load the current definition and a successful predecessor in this exact execution."""
    from .parser import WorkflowParser

    with db._get_connection() as conn:
        row = conn.execute("""SELECT w.definition_json,t.result FROM workflow_executions x
            JOIN workflows w ON w.id=x.workflow_id JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id
            JOIN workflow_step_runs s ON s.execution_id=x.id JOIN task_runs t ON t.run_id=s.task_run_id
            WHERE x.id=? AND s.step_key=? AND x.status='RUNNING' AND s.status='COMPLETED'
              AND t.status='completed' AND t.organization_id=w.organization_id AND t.agent_id=s.agent_id
              AND json_extract(c.context_json,'$.workflow_revision')=w.revision""", (execution_id, source_key)).fetchone()
    if not row:
        raise ToolAccessError('The source checkout did not complete in this execution and revision.')
    definition = WorkflowParser.from_json(row['definition_json'])
    step = next((candidate for candidate in definition.steps if candidate.key == source_key), None)
    configuration = clone_configuration(step)
    try:
        result = json.loads(row['result'])
        if not configuration or set(result) != {'repositories'}:
            raise ValueError()
        receipts = result['repositories']
        if set(receipts) != {source.alias for source in configuration.repos}:
            raise ValueError()
        commits = {}
        for source in configuration.repos:
            receipt = receipts[source.alias]
            commit = receipt['commit']
            if receipt['repository'] != source.repository or receipt['ref'] != source.ref or not _COMMIT.fullmatch(commit):
                raise ValueError()
            if source.provider == 'gitlab':
                identity = receipt['source_sha256']
                if (receipt['provider'] != 'gitlab' or type(receipt['project_id']) is not int
                        or receipt['project_id'] != source.project_id
                        or not re.fullmatch(r'[0-9a-f]{64}', identity)):
                    raise ValueError()
                commits[source.alias] = {'commit': commit, 'source_sha256': identity}
            else:
                commits[source.alias] = commit
            links = receipt.get('submodules', {})
            if not isinstance(links, dict) or set(links) != set(source.submodule_paths):
                raise ValueError()
            for path, child in source.submodule_paths.items():
                if links[path] != receipts[child]['commit']:
                    raise ValueError()
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ToolAccessError('The checkout receipt does not match its declared repositories.') from None
    return step, configuration, commits


def open_checkout_workspace(db, execution_id, task, step, configuration, commits, require_active):
    """Restore exactly the recorded commits for one read-only script container."""
    from integrations.repo_workspace import close_workspace
    from .repo_sandbox import require_docker, sandbox_image, start_container
    from .settings import MACHINE_SIZES, settings_for_workflow

    require_active()
    require_docker()
    image = sandbox_image()
    execution = db.get_workflow_execution(execution_id)
    settings = settings_for_workflow(db.get_workflow(execution.workflow_id))
    root = Path(mkdtemp(prefix='platform-source-script-'))
    checkout = root / 'checkout'
    recorded = False
    workspace = {'task_id': task.run_id, 'execution_id': execution_id, 'step_key': step.key,
                 'root': str(root), 'worktree': str(checkout / 'sources'), 'mode': 'read', 'execution_backend': 'script.run',
                 'container': 'repo_sbx_' + uuid.uuid4().hex[:24], 'state': 'ACTIVE', 'image': image}
    try:
        prepare_repositories(db, execution_id, step, configuration, checkout, require_active=require_active, pinned=commits)
        require_active()
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            active = conn.execute("SELECT 1 FROM workflow_executions WHERE id=? AND status='RUNNING'",
                                  (execution_id,)).fetchone()
            if not active:
                raise ToolAccessError('Repository script was cancelled before container reservation.')
            conn.execute('INSERT INTO workflow_repo_workspaces(task_id,execution_id,workspace_json) VALUES (?,?,?)',
                         (task.run_id, execution_id, json.dumps(workspace)))
            conn.commit()
            recorded = True
        require_active()
        start_container(checkout / 'sources', image, MACHINE_SIZES[settings.machine_size],
                        read_only=True, multiple_sources=True, name=workspace['container'], dependency_mount=True)
        return workspace
    except Exception:
        if recorded:
            close_workspace(db, workspace)
        else:
            shutil.rmtree(root)
        raise
