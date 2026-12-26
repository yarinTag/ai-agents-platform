"""Deterministic workflow dispatch over the owned repository sandbox."""
import json
import time
from datetime import datetime
from pathlib import Path

from integrations.repo_workspace import authorize_workspace, close_workspace, open_workspace, workspace_configuration
from integrations.tool_definitions import ToolAccessError
from runtime.mcp_bridge import redact_result
from runtime.models import TaskStatus
from storage.repository_authorization import repository_authorization

from .repo_sandbox import capture_container_output
from .git_clone_runner import require_running
from .script_attempts import exit_event, image_digest, source_digest
from .script_config import checkout_input
from .script_sandbox_worker import OUTPUT_BYTES, invalid_constant, unique_object

_WRAPPER = Path(__file__).with_name('script_sandbox_worker.py')
WIRE_BYTES = 160_000  # JSON escaping can expand one UTF-8 input byte into several ASCII bytes.


def decode_script_result(raw):
    try:
        if len(raw) > WIRE_BYTES:
            raise ValueError('Result size.')
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=invalid_constant)
        if (not isinstance(result, dict) or set(result) != {'exit_code', 'data'}
                or type(result['exit_code']) is not int or not -255 <= result['exit_code'] <= 255
                or not isinstance(result['data'], dict)):
            raise ValueError('Result shape.')
        result['data'] = redact_result(result['data'], ())
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if len(encoded.encode()) > OUTPUT_BYTES + 128:
            raise ValueError('Projected size.')
        return result, encoded
    except (UnicodeError, ValueError, RecursionError):
        raise ToolAccessError('Script did not return a bounded JSON object.') from None


def execute_script(db, step, run, execution_id, config, *, output_sanitizer=None, attempt=0, retry_source=None):
    target = workspace_configuration(step)
    source = checkout_input(step)
    deadline = time.monotonic() + min(max(step.timeout_seconds, 1), 1800)

    def authorize():
        with repository_authorization(db) as current:
            require_running(current, execution_id, run.run_id, deadline)
            check_scope(current)

    def authorize_scope():
        with repository_authorization(db) as current:
            check_scope(current)

    options = config.model_dump()
    if attempt:
        options['attempt'] = attempt + 1
    if source:
        from integrations.git_clone_step import authorize_sources
        from .git_clone_runner import open_checkout_workspace, read_checkout
        producer, repositories, commits = read_checkout(db, execution_id, source.step)

        def check_scope(current):
            authorize_sources(current, execution_id, producer, repositories)
            authorize_sources(current, execution_id, step, repositories)

        cache_inputs = commits
        if retry_source and source_digest(cache_inputs) != retry_source['source_sha256']:
            raise ToolAccessError('The pinned script sources changed before retry.')
        options['repository'] = source.repository
        require_running(db, execution_id, run.run_id, deadline)
        check_scope(db)  # Establish operation metadata before read-only rechecks.
        workspace = open_checkout_workspace(db, execution_id, run, step, repositories, commits, authorize)
    else:
        def check_scope(current):
            authorize_workspace(current, execution_id, step, target)

        require_running(db, execution_id, run.run_id, deadline)
        check_scope(db)  # Establish operation metadata before read-only rechecks.
        workspace = open_workspace(db, run.run_id, execution_id, step, target,
                                   pinned_commit=retry_source.get('commit') if retry_source else None)
        cache_inputs = {'repository': target.repository, 'commit': workspace.get('commit')}
    archive, payload, hit = b'', None, False
    try:
        if retry_source and (source_digest(cache_inputs) != retry_source['source_sha256']
                             or image_digest(workspace['image']) != retry_source['image_sha256']):
            raise ToolAccessError('The script source or sandbox image changed before retry.')
        if config.dependency_cache:
            from .script_dependencies import collect_dependencies, prepare_dependencies, save_dependencies
            cache, command, payload = prepare_dependencies(db, execution_id, step, config.dependency_cache, options,
                workspace, cache_inputs, authorize=authorize)
        wrapper = _WRAPPER.read_text(encoding='utf-8')
        if config.dependency_cache:
            wrapper = command[-1] + '\n' + wrapper
        argv = ['python3', '-I', '-B', '-c', wrapper, json.dumps(options)]
        raw = capture_container_output(workspace['container'], argv, deadline=deadline, authorize=authorize,
                                       max_bytes=WIRE_BYTES + (5 if config.dependency_cache else 0),
                                       stdin_data=payload)
        if config.dependency_cache:
            status, _, raw = raw.partition(b'\n')
            if status not in {b'hit', b'miss'} or status == b'hit' and payload is None:
                raise ToolAccessError('Script did not return a valid dependency cache status.')
            hit = status == b'hit'
        result, encoded = decode_script_result(raw)
        if output_sanitizer is not None and output_sanitizer(step.key, encoded) != encoded:
            raise ToolAccessError('Script output did not pass the workflow security filter.')
        if config.dependency_cache and not hit and result['exit_code'] in config.success_exit_codes:
            archive = collect_dependencies(workspace['container'], command, config.dependency_cache.kind,
                                           deadline=deadline, authorize=authorize)
    finally:
        if not close_workspace(db, workspace):
            raise ToolAccessError('Script sandbox cleanup could not be confirmed.')
    authorize()
    run.ended_at = datetime.now()
    run.exit_code = result['exit_code']
    if run.exit_code in config.success_exit_codes:
        run.status, run.result, run.structured_result = TaskStatus.COMPLETED, encoded, result
    else:
        run.status, run.error = TaskStatus.FAILED, f'Script exited with status {run.exit_code}.'
    run.events.append(exit_event(attempt + 1, run.exit_code, run.status.value.upper(), cache_inputs, workspace['image']))
    with db._get_connection() as connection:
        connection.execute('BEGIN IMMEDIATE')
        active = connection.execute("""SELECT 1 FROM workflow_executions x JOIN workflows w ON w.id=x.workflow_id
            JOIN workflow_execution_tool_contexts c ON c.execution_id=x.id
            JOIN workflow_step_runs s ON s.execution_id=x.id JOIN task_runs t ON t.run_id=s.task_run_id
            WHERE x.id=? AND s.step_key=? AND t.run_id=? AND x.status='RUNNING' AND t.status='running'
              AND t.organization_id=w.organization_id AND json_extract(c.context_json,'$.workflow_revision')=w.revision""",
            (execution_id, step.key, run.run_id)).fetchone()
        if not active:
            raise ToolAccessError('Script task was cancelled before committing its result.')
        db.save_task_run(run, connection=connection)
        connection.commit()
    if archive:
        save_dependencies(db, execution_id, cache, archive, authorize_scope)
    return run
