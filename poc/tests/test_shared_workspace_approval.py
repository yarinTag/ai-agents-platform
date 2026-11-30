"""Revision-bound approval checks against real SQLite receipts and votes."""
import pytest

from integrations.shared_run_workspace import SharedRunWorkspace
from poc.tests.test_generic_governance_api import baseline
from storage import dag_approvals
from storage.shared_workspace import install_shared_workspace_schema
from workflows.dag_approval_config import DagApprovalPolicy
from workflows.shared_workspace_approval import _manifest, require_claimed_approval


def test_shared_approval_cannot_follow_a_replaced_receipt_or_revoked_approver(baseline, tmp_path):
    db, _ = baseline
    department = 'atlas_engineering'
    workflow = db.create_workflow(id='approval-wf', name='Approval', definition_json='{}',
                                  organization_id='atlas', department_id=department)
    db.create_workflow_execution('approval-run', workflow.id, 'MANUAL', department_id=department)
    controller = SharedRunWorkspace(db, host_id='pilot', root=tmp_path / 'shared')

    with db._get_connection() as conn:
        install_shared_workspace_schema(conn)
        conn.execute("""
            INSERT INTO shared_run_workspaces (execution_id, organization_id, department_id, workflow_id,
                workflow_revision, connector_id, repository, host_id, local_root, editor_step, editor_agent_id,
                state, base_commit, base_branch, generation, frozen_digest)
            VALUES ('approval-run', 'atlas', ?, ?, ?, 'atlas_github', 'owner/repository', 'pilot',
                '/private/shared', 'edit', 'atlas_engineering', 'READY', 'base', 'main', 1, 'digest')
        """, (department, workflow.id, workflow.revision))
        conn.execute("""
            INSERT INTO shared_workspace_verifications (execution_id, generation, base_commit,
                frozen_digest, step_key, attempt, state, exit_code)
            VALUES ('approval-run', 1, 'base', 'digest', 'verify', 'check-1', 'PASSED', 0)
        """)

    row = controller.store.get('approval-run', 'atlas')
    identifier = dag_approvals.suspend(
        db, execution_id='approval-run', step_key='approve', revision=workflow.revision,
        initiator_id='atlas_OPERATOR', policy=DagApprovalPolicy().model_dump(),
        checkpoint={'outputs': {}, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0,
                    'approved_shared_workspace': _manifest(controller, row, 'publish', {'verify'})},
    )
    assert dag_approvals.decide(db, 'atlas', department, identifier, 'atlas_MANAGER', True) == 'APPROVED'
    assert dag_approvals.claim_resume(db, identifier, workflow.id, workflow.revision)
    require_claimed_approval(controller, row, 'approve', 'publish', {'verify'})

    with db._get_connection() as conn:
        conn.execute("""
            INSERT INTO shared_workspace_verifications (execution_id, generation, base_commit,
                frozen_digest, step_key, attempt, state, exit_code)
            VALUES ('approval-run', 1, 'base', 'digest', 'verify', 'check-2', 'PASSED', 0)
        """)
    with pytest.raises(ValueError, match='claimed revision approval'):
        require_claimed_approval(controller, row, 'approve', 'publish', {'verify'})
    with db._get_connection() as conn:
        conn.execute("DELETE FROM shared_workspace_verifications WHERE attempt='check-2'")
    db.update_user('atlas_MANAGER', role='OPERATOR')
    with pytest.raises(ValueError, match='eligible approval quorum'):
        require_claimed_approval(controller, row, 'approve', 'publish', {'verify'})
