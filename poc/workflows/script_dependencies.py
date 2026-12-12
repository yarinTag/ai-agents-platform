"""Keep dependency plaintext inside the workload and authorized process memory."""
from pathlib import Path
import logging
import os

from integrations.repo_deps_cache import DependencyCache, MAX_ARCHIVE_BYTES
from integrations.tool_definitions import ToolAccessError
from .dependency_cache_worker import lock_digest_at
from .repo_sandbox import capture_container_output

logger = logging.getLogger(__name__)
_WORKER = Path(__file__).with_name('dependency_cache_worker.py')


def prepare_dependencies(db, execution_id, step, config, options, workspace, inputs, *, deadline, authorize):
    execution = db.get_workflow_execution(execution_id)
    workflow = db.get_workflow(execution.workflow_id)
    command = ['python3', '-I', '-B', '-c', _WORKER.read_text(encoding='utf-8')]
    container = workspace['container']
    kind = config.kind
    repository = options.get('repository', 'repo')
    lockfile = config.selected_lockfile
    worktree = Path(workspace['worktree'])
    source = worktree / repository if 'repository' in options else worktree
    authorize()
    try:
        digest = lock_digest_at(source, lockfile)
    except (OSError, ValueError):
        raise ToolAccessError('Dependency lockfile must be an ordinary non-empty source file within the size limit.') from None
    cache = DependencyCache.for_step(db, workflow, step.key, {
        'lock_sha256': digest, 'inputs': inputs, 'image': workspace['image'],
        'machine': os.uname().machine if hasattr(os, 'uname') else os.environ.get('PROCESSOR_ARCHITECTURE'),
        'options': options,
    })
    authorize()
    payload = cache.restore()
    hit = False
    if payload is not None:
        try:
            capture_container_output(container, [*command, 'restore', kind, repository, lockfile, digest],
                                     deadline=deadline, authorize=authorize, max_bytes=32, stdin_data=payload)
            hit = True
        except ToolAccessError:
            authorize()
            logger.info('Dependency restore discarded for workflow %s step %s.', workflow.id, step.key)
    authorize()
    options['dependency_lock'] = [lockfile, digest]
    return cache, command, hit


def collect_dependencies(container, command, kind, *, deadline, authorize):
    try:
        return capture_container_output(container, [*command, 'export', kind], deadline=deadline, authorize=authorize,
                                        max_bytes=MAX_ARCHIVE_BYTES)
    except ToolAccessError:
        authorize()
        logger.info('Dependency cache export was discarded.')
        return b''


def save_dependencies(db, execution_id, cache, archive, authorize_scope):
    try:
        authorize_scope()
        execution = db.get_workflow_execution(execution_id)
        if execution and execution.status == 'RUNNING':
            cache.save(archive)
    except Exception:
        logger.info('Dependency cache publication was skipped.')
