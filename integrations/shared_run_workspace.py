"""Host-only coordinator for execution-owned checkout and writer ownership."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

from storage.shared_workspace import SharedWorkspaceStore
from storage.shared_workspace_verification import WorkspaceVerifications
from workflows.parser import WorkflowParser
from workflows.shared_workspace import validate_shared_workspace

from .repo_cache import _lock, _private_directory, checkout_repository
from .repo_workspace import RepositoryWorkspace, _git_env, _run, authorize_workspace
from .github_app_auth import CLONE_ACCESS, credential_for
from .shared_workspace_checkout import materialize_shared_checkout
from .shared_workspace_tree import capture_workspace_tree
from .tool_scopes import execution_context


@dataclass(frozen=True)
class WorkspaceWriter:
    execution_id: str
    organization_id: str
    attempt: str
    generation: int
    worktree: Path


class SharedRunWorkspace:
    """A trusted host controller owns this instance and all callbacks."""

    def __init__(self, db, *, host_id, root, admit_new=True):
        if not host_id or not Path(root).is_absolute():
            raise ValueError('Shared workspace requires an explicit host and absolute private root.')
        self.db = db
        self.store = SharedWorkspaceStore(db)
        self.verifications = WorkspaceVerifications(db)
        self.host_id = host_id
        self.root = Path(root)
        self.admit_new = admit_new

    def _paths(self, execution_id, organization_id):
        key = hashlib.sha256(f'{organization_id}\0{execution_id}'.encode()).hexdigest()
        locks = self.root / 'locks'
        _private_directory(self.root)
        _private_directory(locks)
        return self.root / key, locks / f'{key}.lock'

    def _authorized(self, execution_id, organization_id, *, verifier=None, publisher=None, base_branch=None,
                    approval_step=None, approval_check=None):
        execution = self.db.get_workflow_execution(execution_id)
        workflow = self.db.get_workflow(execution.workflow_id) if execution else None
        context = execution_context(self.db, execution_id)
        if (not workflow or not organization_id or workflow.organization_id != organization_id
                or execution.status != 'RUNNING' or execution.department_id != workflow.department_id
                or not context or not context.get('governance') or context.get('workflow_revision') != workflow.revision
                or context.get('organization_id') != organization_id
                or context.get('department_id') != workflow.department_id):
            raise ValueError('Shared workspace execution authority is missing or changed.')
        try:
            definition = WorkflowParser.from_json(workflow.definition_json)
        except ValueError:
            definition = WorkflowParser.from_yaml(workflow.definition_json)
        validate_shared_workspace(definition)
        target = definition.shared_workspace
        if target is None:
            raise ValueError('Execution did not declare a shared workspace.')
        editor = next(step for step in definition.steps
                      if (step.params.get('shared_workspace') or {}).get('role') == 'edit')
        config = RepositoryWorkspace(**target.model_dump(exclude={'version'}))
        step = editor
        if verifier is not None:
            step = next((item for item in definition.steps if item.key == verifier and
                         (item.params.get('shared_workspace') or {}).get('role') == 'verify'), None)
            if step is None:
                raise ValueError('Step is not a declared shared workspace verifier.')
        extra = {'verifier_agent': step.agent_id} if verifier is not None else {}
        authorized_config = config
        if publisher is not None:
            step = next((item for item in definition.steps if item.key == publisher and
                         (item.params.get('shared_workspace') or {}).get('role') == 'publish'), None)
            if step is None or not base_branch:
                raise ValueError('Step is not a declared shared workspace publisher.')
            if step.params['shared_workspace'].get('approval_step') != approval_step or (
                    approval_step is not None and approval_check is None):
                raise ValueError('Shared publication requires its declared approval barrier.')
            extra = {'publisher_agent': step.agent_id, 'required_checks': {
                item.key for item in definition.steps
                if (item.params.get('shared_workspace') or {}).get('role') == 'verify'
            }}
            authorized_config = config.model_copy(update={'mode': 'write', 'ref': base_branch})
        check = (lambda: approval_check(extra['required_checks'])) if approval_check is not None else None
        connector, _ = authorize_workspace(self.db, execution_id, step, authorized_config, approval_check=check)
        return {
            'execution_id': execution_id,
            'organization_id': organization_id,
            'department_id': workflow.department_id,
            'workflow_id': workflow.id,
            'workflow_revision': workflow.revision,
            'connector_id': connector.id,
            'repository': config.repository,
            'requested_ref': config.ref,
            'editor_step': editor.key,
            'editor_agent_id': editor.agent_id,
            **extra,
        }, credential_for(connector, config.repository)

    def _record(self, execution_id, organization_id, path):
        row = self.store.get(execution_id, organization_id)
        if not row or row['host_id'] != self.host_id or row['local_root'] != str(path):
            raise ValueError('Shared workspace does not belong to this execution host.')
        return row

    def _require_files(self, row, path):
        if any(item.is_symlink() or not item.is_dir() for item in (path, path / 'repo', path / 'git')):
            self.store.fence(row)
            raise ValueError('Shared workspace files are unavailable. Start a new execution.')

    def prepare(self, execution_id, organization_id):
        """Pin one branch checkout. An interrupted reserve is never reused."""
        path, lock = self._paths(execution_id, organization_id)
        with _lock(lock):
            authority, credential = self._authorized(execution_id, organization_id)
            prior = self.store.get(execution_id, organization_id)
            row = self.store.reserve({**authority, 'host_id': self.host_id, 'local_root': str(path)})
            if row['state'] == 'READY':
                self._require_files(row, path)
                return row['base_commit'], row['base_branch']
            if row['state'] != 'PROVISIONING':
                raise ValueError('Shared workspace is closed. Start a new execution.')
            if prior is not None:
                self.store.fence(row)
                raise ValueError('Shared workspace provisioning was interrupted. Start a new execution.')
            try:
                path.mkdir(mode=0o700)

                def authorize():
                    if self._authorized(execution_id, organization_id) != (authority, credential):
                        raise ValueError('Shared workspace target or credentials changed.')

                cache = os.environ.get('PLATFORM_REPO_CACHE_DIR') or str(Path(self.db.db_path).resolve().parent / 'repo_cache')
                result = checkout_repository(
                    cache, organization_id, row['connector_id'], row['repository'], row['requested_ref'],
                    path / 'repo', path / 'git', run=_run, git_env=_git_env,
                    token=lambda: credential.issue(CLONE_ACCESS, authorize)[0], authorize=authorize,
                    materialize=materialize_shared_checkout,
                )
                if not result['base_branch']:
                    raise ValueError('Shared publication requires a branch as its base.')
                authorize()
                self.store.ready(row, result['commit'], result['base_branch'])
                return result['commit'], result['base_branch']
            except Exception:
                self.store.fence(row)
                raise

    def start_writer(self, execution_id, organization_id, attempt, *, launch):
        """Reserve a writer and launch synchronously under the host lock.

        Launch receives the persisted generation. On dispatch ambiguity the
        lease stays owned until the controller proves the worker is stopped.
        """
        if not isinstance(attempt, str) or not attempt.strip():
            raise ValueError('Shared workspace requires an exact writer attempt identity.')
        path, lock = self._paths(execution_id, organization_id)
        with _lock(lock):
            row = self._record(execution_id, organization_id, path)
            authority, _ = self._authorized(execution_id, organization_id)
            if any(row[key] != value for key, value in authority.items()):
                raise ValueError('Shared workspace execution authority changed.')
            if row['state'] != 'READY' or row['writer_attempt'] is not None:
                raise ValueError('Shared workspace is unavailable for a new writer.')
            self._require_files(row, path)
            generation = self.store.claim_writer(row, attempt)
            writer = WorkspaceWriter(execution_id, organization_id, attempt, generation, path / 'repo')
            try:
                launch(writer)
            except Exception:
                self.store.fence({**row, 'generation': generation})
                raise
            return writer

    def _confirm_stop(self, row, path, *, stopped):
        writer = WorkspaceWriter(row['execution_id'], row['organization_id'], row['writer_attempt'],
                                 row['generation'], path / 'repo')
        try:
            confirmed = stopped(writer) is True
        except Exception:
            self.store.fence(row)
            raise
        if not confirmed:
            self.store.fence(row)
            raise ValueError('Shared workspace writer termination remains unconfirmed.')

    def _settle(self, row, path, *, stopped):
        self._confirm_stop(row, path, stopped=stopped)
        self.store.settle_writer(row)

    def freeze_writer(self, writer, *, stopped):
        """Capture only the stopped current writer and atomically attach its digest."""
        path, lock = self._paths(writer.execution_id, writer.organization_id)
        with _lock(lock):
            row = self._record(writer.execution_id, writer.organization_id, path)
            if row['state'] != 'READY' or (
                row['writer_attempt'], row['generation']
            ) != (writer.attempt, writer.generation):
                raise ValueError('Shared workspace writer receipt is stale.')
            self._confirm_stop(row, path, stopped=stopped)
            try:
                self._require_files(row, path)
                authority, _ = self._authorized(writer.execution_id, writer.organization_id)
                if any(row[key] != value for key, value in authority.items()):
                    raise ValueError('Shared workspace execution authority changed.')
                entries = _run(
                    ['git', f'--git-dir={path / "git"}', 'ls-tree', '-r', '--full-tree', row['base_commit']],
                    _git_env(path / 'repo'),
                )
                if any(line.split(' ', 1)[0] not in ('100644', '100755') for line in entries.splitlines()):
                    raise ValueError('Shared revision base contains unsupported Git entry modes.')
                with tempfile.TemporaryDirectory(prefix='capture-', dir=path) as temporary:
                    staging = Path(temporary) / 'tree'
                    tree = capture_workspace_tree(path / 'repo', staging, row['base_commit'])
                    if self._authorized(writer.execution_id, writer.organization_id)[0] != authority:
                        raise ValueError('Shared workspace execution authority changed during capture.')
                    staging.rename(path / f'revision-{writer.generation}')
                    self.store.freeze_writer(row, tree)
                return tree
            except Exception:
                self.store.fence(row)
                raise

    def finish_writer(self, writer, *, stopped):
        """Release only the matching attempt after independent host stop proof."""
        path, lock = self._paths(writer.execution_id, writer.organization_id)
        with _lock(lock):
            row = self._record(writer.execution_id, writer.organization_id, path)
            if (row['writer_attempt'], row['generation']) != (writer.attempt, writer.generation):
                raise ValueError('Shared workspace writer receipt is stale.')
            self._settle(row, path, stopped=stopped)

    def release(self, execution_id, organization_id, *, stopped):
        """Fence and clean up on the owning host after a trusted close decision."""
        path, lock = self._paths(execution_id, organization_id)
        with _lock(lock):
            row = self._record(execution_id, organization_id, path)
            if row['state'] == 'RELEASED':
                return
            self.store.fence(row)
            if self.verifications.pending(row):
                raise ValueError('Shared workspace still has an unsettled verification attempt.')
            if row['writer_attempt'] is not None:
                self._settle(row, path, stopped=stopped)
            if path.is_symlink():
                raise ValueError('Shared workspace root is invalid.')
            if path.exists():
                shutil.rmtree(path)
            self.store.released(row)
