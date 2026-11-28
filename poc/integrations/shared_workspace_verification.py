"""Host-only checkout copies and verifier evidence for shared workspaces."""
from dataclasses import dataclass
from pathlib import Path
import shutil

from .repo_cache import _lock
from .shared_workspace_tree import WorkspaceTree, copy_workspace_revision


@dataclass(frozen=True)
class VerificationAttempt:
    receipt_id: int
    execution_id: str
    organization_id: str
    generation: int
    step_key: str
    attempt: str
    worktree: Path


@dataclass(frozen=True)
class VerificationResult:
    exit_code: int
    sanitized_log: str = ''


def _attempt(path, row, receipt_id, generation, step_key, attempt):
    return VerificationAttempt(receipt_id, row['execution_id'], row['organization_id'],
                               generation, step_key, attempt, path / f'verify-{receipt_id}')


def _remove_copy(worktree):
    if worktree.is_symlink():
        raise ValueError('Shared verification directory is invalid.')
    if worktree.exists():
        shutil.rmtree(worktree)


def _authority(controller, row, step_key):
    authority, _ = controller._authorized(row['execution_id'], row['organization_id'], verifier=step_key)
    agent = authority.pop('verifier_agent')
    if any(row[key] != value for key, value in authority.items()):
        raise ValueError('Shared verification ownership changed.')
    return agent


def verify_workspace(controller, execution_id, organization_id, step_key, attempt, *, launch, wait, stopped):
    """Run a trusted host adapter and record its actual exit, after stop proof.

    Launch must dispatch synchronously under the ownership lock. The adapter
    may mount only the independent copy and never schedule a deferred launch.
    An exception after dispatch retains the durable claim and the copy.
    """
    path, lock = controller._paths(execution_id, organization_id)
    with _lock(lock):
        row = controller._record(execution_id, organization_id, path)
        if row['state'] != 'READY' or row['writer_attempt'] or not row['frozen_digest']:
            raise ValueError('Shared verification requires an active frozen revision.')
        controller._require_files(row, path)
        agent = _authority(controller, row, step_key)
        receipt_id = controller.verifications.reserve(row, step_key, attempt, agent)
        claim = _attempt(path, row, receipt_id, row['generation'], step_key, attempt)
        expected = WorkspaceTree(row['base_commit'], row['frozen_digest'], row['frozen_files'], row['frozen_bytes'])
        try:
            copy_workspace_revision(path / f'revision-{row["generation"]}', claim.worktree, expected)
            _authority(controller, row, step_key)
        except Exception:
            _remove_copy(claim.worktree)
            controller.verifications.conclude(row, receipt_id, None)
            raise
        handle = launch(claim)

    # The persisted PENDING receipt blocks checkout cleanup, publication and
    # writer replacement while the host controller runs the independent copy.
    result = wait(handle)

    with _lock(lock):
        current = controller._record(execution_id, organization_id, path)
        if not any(item['id'] == receipt_id for item in controller.verifications.pending(current)):
            raise ValueError('Shared verification attempt is no longer pending.')
        if stopped(claim) is not True:
            raise ValueError('Shared verifier termination remains unconfirmed.')
        _remove_copy(claim.worktree)
        if not isinstance(result, VerificationResult) or type(result.exit_code) is not int:
            controller.verifications.conclude(row, receipt_id, None)
            raise ValueError('Shared verifier did not return a trusted process result.')
        try:
            _authority(controller, row, step_key)
            log = result.sanitized_log[:8192].encode('utf-8')[:8192].decode('utf-8', errors='ignore')
            controller.verifications.conclude(row, receipt_id, result.exit_code, log)
        except Exception:
            controller.verifications.conclude(row, receipt_id, None)
            raise
        return result.exit_code


def abort_verifications(controller, execution_id, organization_id, *, stopped):
    """Reconcile interrupted attempts after independently proving no future mount."""
    path, lock = controller._paths(execution_id, organization_id)
    with _lock(lock):
        row = controller._record(execution_id, organization_id, path)
        for receipt in controller.verifications.pending(row):
            claim = _attempt(path, row, receipt['id'], receipt['generation'],
                             receipt['step_key'], receipt['attempt'])
            if stopped(claim) is not True:
                raise ValueError('Shared verifier termination remains unconfirmed.')
            _remove_copy(claim.worktree)
            controller.verifications.conclude({
                **row,
                'generation': receipt['generation'], 'frozen_digest': receipt['frozen_digest'],
            }, receipt['id'], None)
