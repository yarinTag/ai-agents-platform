"""Real SQLite and host locking cases for shared run ownership."""
import pytest

from config import AgentConfig
from integrations.shared_run_workspace import SharedRunWorkspace
from integrations.shared_workspace_recovery import recover_stopped_workspace
from persistence import DatabaseManager
from storage.shared_workflow_runs import admit_shared_run, shared_run_recovery_status
from storage.shared_workspace import SharedWorkspaceStore, install_shared_workspace_schema
from workflows.shared_run_admission import shared_run_lock


def test_only_owning_host_can_recover_after_run_lock_is_released(tmp_path):
    db = DatabaseManager(str(tmp_path / 'ownership.db'))
    with db._get_connection() as conn:
        install_shared_workspace_schema(conn)
    db.create_organization(id='org', name='Example', slug='example')
    db.create_department(id='dept', name='Engineering', organization_id='org')
    workflow = db.create_workflow(id='wf', name='Shared', definition_json='{}',
                                  organization_id='org', department_id='dept')
    db.create_workflow_execution('run', workflow.id, 'MANUAL', department_id='dept', status='QUEUED')
    owner = SharedRunWorkspace(db, host_id='owner', root=tmp_path / 'owner')
    other = SharedRunWorkspace(db, host_id='other', root=tmp_path / 'other')
    admit_shared_run(owner, workflow, 'run', resume=False, channel_claimed=False)
    with pytest.raises(ValueError, match='owning dispatch'):
        admit_shared_run(other, workflow, 'run', resume=False, channel_claimed=False)
    db.update_workflow_execution('run', status='RUNNING')
    assert shared_run_recovery_status(db, db.get_workflow_execution('run'), 'org') is True
    assert shared_run_recovery_status(db, db.get_workflow_execution('run'), 'other-org') is None
    with pytest.raises(ValueError, match='recovery host'):
        recover_stopped_workspace(other, 'run', 'org', authorize_operator=lambda: None)
    with shared_run_lock(owner, 'run', 'org'):
        with pytest.raises(ValueError, match='busy'):
            recover_stopped_workspace(owner, 'run', 'org', authorize_operator=lambda: None)
        assert db.get_workflow_execution('run').status == 'RUNNING'
    recover_stopped_workspace(owner, 'run', 'org', authorize_operator=lambda: None)
    assert db.get_workflow_execution('run').status == 'FAILED'
    assert shared_run_recovery_status(db, db.get_workflow_execution('run'), 'org') is False

    db.create_workflow_execution('queued', workflow.id, 'MANUAL', department_id='dept',
                                 status='QUEUED', payload_hash='old-input')
    with pytest.raises(ValueError, match='saved revision changed'):
        admit_shared_run(owner, workflow, 'queued', resume=False, channel_claimed=False,
                         payload_hash='current-input')
    db.update_workflow(workflow.id, description='New revision')
    with pytest.raises(ValueError, match='saved revision changed'):
        admit_shared_run(owner, workflow, 'queued', resume=False, channel_claimed=False,
                         payload_hash='old-input')

    db.save_agent(AgentConfig(id='editor', name='Editor', description='', system_prompt='',
                              organization_id='org', department_id='dept'))
    workflow = db.get_workflow(workflow.id)
    db.create_workflow_execution('edit-run', workflow.id, 'MANUAL', department_id='dept')
    with db._get_connection() as conn:
        conn.execute("""
            INSERT INTO shared_run_workspaces (execution_id, organization_id, department_id, workflow_id,
                workflow_revision, connector_id, repository, host_id, local_root, editor_step, editor_agent_id,
                state, base_commit, base_branch)
            VALUES ('edit-run', 'org', 'dept', 'wf', ?, 'github', 'owner/repo', 'owner',
                '/private/worktree', 'edit', 'editor', 'READY', 'base', 'main')
        """, (workflow.revision,))
        conn.execute("""
            INSERT INTO task_runs (run_id, agent_id, prompt, status, created_at, organization_id)
            VALUES ('edit-task', 'editor', '', 'running', CURRENT_TIMESTAMP, 'org')
        """)
        conn.execute("""
            INSERT INTO workflow_step_runs (id, execution_id, step_key, agent_id, task_run_id, status)
            VALUES ('edit-step', 'edit-run', 'edit', 'editor', 'edit-task', 'RUNNING')
        """)
    store = SharedWorkspaceStore(db)
    assert store.claim_writer(store.get('edit-run', 'org'), 'edit-task') == 1
    store.settle_writer(store.get('edit-run', 'org'))
    with pytest.raises(ValueError, match='already claimed'):
        store.claim_writer(store.get('edit-run', 'org'), 'edit-task')
    current = store.get('edit-run', 'org')
    assert current['generation'] == 1
    assert current['writer_attempt'] is None
