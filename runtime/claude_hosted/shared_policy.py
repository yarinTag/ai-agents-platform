"""Generation-bound workspace grants for hosted Claude Code steps."""
from dataclasses import dataclass
from pathlib import Path

from integrations.repo_workspace import RepositoryWorkspace, authorize_workspace
from integrations.tool_scopes import execution_context
from storage.shared_workspace import SharedWorkspaceStore


@dataclass(frozen=True)
class SharedHostedBinding:
    role: str
    generation: int
    verifier_receipt_id: int | None = None


def validate_shared_role(step, settings, expected_role):
    role = (step.params.get('shared_workspace') or {}).get('role')
    if role != expected_role or role not in ('edit', 'verify') or step.mcp_servers:
        raise ValueError('Hosted shared step has an incompatible workspace role.')
    if settings.network_allowlist or step.params.get('reviewerAgentId'):
        raise ValueError('Hosted shared steps disallow tool-network egress and automatic reviewers.')


def shared_workspace(db, context, definition, step, settings):
    binding = context.shared
    validate_shared_role(step, settings, binding.role)
    target = definition.shared_workspace
    row = SharedWorkspaceStore(db).get(context.execution_id, context.organization_id)
    frozen = execution_context(db, context.execution_id)
    if (not target or not row or row['state'] != 'READY' or row['generation'] != binding.generation
            or row['workflow_id'] != context.workflow_id or row['department_id'] != context.department_id
            or row['connector_id'] != target.connector_id or row['repository'] != target.repository
            or row['requested_ref'] != target.ref or not row['base_branch']
            or not frozen or frozen.get('workflow_revision') != row['workflow_revision']):
        raise ValueError('Hosted shared workspace ownership or generation changed.')
    config = RepositoryWorkspace(connector_id=target.connector_id, repository=target.repository,
                                 ref=row['base_branch'])
    authorize_workspace(db, context.execution_id, step, config)
    root = Path(row['local_root'])
    if binding.role == 'edit':
        if (row['writer_attempt'] != context.task_id or row['editor_step'] != context.step_key
                or row['editor_agent_id'] != context.agent_id or binding.verifier_receipt_id is not None):
            raise ValueError('Hosted edit has no current writer lease.')
        worktree = root / 'repo'
    else:
        with db._get_connection() as conn:
            receipt = conn.execute("""
                SELECT 1 FROM shared_workspace_verifications
                WHERE id = ? AND execution_id = ? AND generation = ? AND attempt = ?
                  AND step_key = ? AND base_commit = ? AND frozen_digest = ? AND state = 'PENDING'
            """, (binding.verifier_receipt_id, context.execution_id, binding.generation,
                  context.task_id, context.step_key, row['base_commit'], row['frozen_digest'])).fetchone()
        if not receipt or row['writer_attempt'] is not None:
            raise ValueError('Hosted verifier has no current frozen revision reservation.')
        worktree = root / f'verify-{binding.verifier_receipt_id}'
    if not root.is_absolute() or root.is_symlink() or worktree.is_symlink() or not worktree.is_dir():
        raise ValueError('Hosted shared workspace files are missing or invalid.')
    return {'worktree': str(worktree), 'mode': 'write' if binding.role == 'edit' else 'read', 'shared_mode': True}
