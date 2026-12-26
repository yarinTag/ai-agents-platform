"""Scoped, metadata-only shared workspace evidence for execution detail."""
from typing import Literal

from pydantic import BaseModel, Field


class SharedVerificationEvidence(BaseModel):
    step_key: str
    state: Literal['PENDING', 'PASSED', 'FAILED', 'ABORTED']
    exit_code: int | None


class SharedPublicationEvidence(BaseModel):
    state: Literal['PREPARED', 'PUSH_IN_FLIGHT', 'PUSH_CONFIRMED', 'PR_IN_FLIGHT', 'PR_CONFIRMED']
    commit_oid: str
    changed_files: int
    pull_request_number: int | None
    pull_request_url: str | None


class SharedWorkspaceEvidence(BaseModel):
    repository: str
    state: Literal['PROVISIONING', 'READY', 'FENCED', 'RELEASED']
    base_commit: str | None
    base_branch: str | None
    generation: int
    frozen_digest: str | None
    approval_state: Literal['PENDING', 'APPROVED', 'REJECTED', 'TIMED_OUT', 'CLAIMED'] | None
    verifications: list[SharedVerificationEvidence] = Field(default_factory=list)
    verifications_truncated: bool
    publication: SharedPublicationEvidence | None


def shared_workspace_evidence(db, execution, organization_id):
    """Read only after the caller authorizes the execution and resolves its tenant."""
    if not organization_id or not execution.department_id:
        return None
    with db._get_connection() as conn:
        conn.execute('BEGIN')
        installed = conn.execute("""
            SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN (
                'shared_run_workspaces', 'shared_workspace_verifications', 'shared_workspace_publications'
            )
        """).fetchone()[0]
        if installed != 3:
            return None
        row = conn.execute("""
            SELECT repository, state, base_commit, base_branch, generation, frozen_digest
            FROM shared_run_workspaces
            WHERE execution_id = ? AND organization_id = ? AND department_id = ? AND workflow_id = ?
        """, (execution.id, organization_id, execution.department_id, execution.workflow_id)).fetchone()
        if row is None:
            return None
        checks = conn.execute("""
            SELECT v.step_key, v.state, v.exit_code
            FROM shared_workspace_verifications v
            WHERE v.execution_id = ? AND v.generation = ? AND v.base_commit = ? AND v.frozen_digest = ?
            AND NOT EXISTS (
                SELECT 1 FROM shared_workspace_verifications newer
                WHERE newer.execution_id = v.execution_id AND newer.step_key = v.step_key
                  AND newer.generation = v.generation AND newer.base_commit = v.base_commit
                  AND newer.frozen_digest = v.frozen_digest AND newer.id > v.id
            )
            ORDER BY v.step_key
            LIMIT 51
        """, (execution.id, row['generation'], row['base_commit'], row['frozen_digest'])).fetchall()
        publication = conn.execute("""
            SELECT state, commit_oid, changed_files, pull_request_number, pull_request_url
            FROM shared_workspace_publications
            WHERE execution_id = ? AND organization_id = ? AND generation = ?
              AND base_commit = ? AND frozen_digest = ? AND repository = ? AND base_branch = ?
        """, (execution.id, organization_id, row['generation'], row['base_commit'], row['frozen_digest'],
              row['repository'], row['base_branch'])).fetchone()
        approval = conn.execute("""
            SELECT status FROM workflow_dag_approvals
            WHERE execution_id = ? AND organization_id = ? AND department_id = ?
              AND json_extract(checkpoint_json, '$.approved_shared_workspace.generation') = ?
              AND json_extract(checkpoint_json, '$.approved_shared_workspace.digest') = ?
            ORDER BY id LIMIT 1
        """, (execution.id, organization_id, execution.department_id, row['generation'],
              row['frozen_digest'])).fetchone()
    return SharedWorkspaceEvidence(
        **dict(row), verifications=[dict(check) for check in checks[:50]],
        verifications_truncated=len(checks) > 50,
        approval_state=approval['status'] if approval else None,
        publication=dict(publication) if publication else None,
    )
