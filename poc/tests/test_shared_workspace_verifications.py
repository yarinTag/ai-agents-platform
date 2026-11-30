"""Receipt fencing against SQLite's real workflow and task tables."""
from persistence import DatabaseManager
from config import AgentConfig

import pytest

from backend.api.workflow_shared_workspace_evidence import shared_workspace_evidence
from integrations.shared_run_workspace import WorkspaceWriter
from integrations.shared_workspace_commit import WorkspaceCommit
from storage.shared_workflow_runs import finish_shared_task
from storage.shared_workspace import SharedWorkspaceStore, install_shared_workspace_schema, require_shared_workspace_schema
from storage.shared_workspace_docker import WorkspaceDockerJournal
from storage.shared_workspace_publication import WorkspacePublication
from storage.shared_workspace_verification import WorkspaceVerifications


def test_latest_required_receipts_are_bound_to_the_current_generation(tmp_path):
    db = DatabaseManager(str(tmp_path / 'verification.db'))
    with db._get_connection() as conn:
        with pytest.raises(ValueError, match='Install the shared workspace schema'):
            require_shared_workspace_schema(conn)
        install_shared_workspace_schema(conn)
        require_shared_workspace_schema(conn)
        conn.execute("INSERT INTO organizations (id, name, slug) VALUES ('org', 'Example', 'example')")
        conn.execute("INSERT INTO departments (id, name, organization_id) VALUES ('dept', 'Engineering', 'org')")
        conn.execute("INSERT INTO workflows (id, name, definition_json, organization_id, department_id) "
                     "VALUES ('wf', 'Example', '{}', 'org', 'dept')")
        conn.execute("INSERT INTO workflow_executions (id, workflow_id, trigger_type, status, department_id) "
                     "VALUES ('run', 'wf', 'MANUAL', 'RUNNING', 'dept')")
        conn.execute("""
            INSERT INTO shared_run_workspaces (
                execution_id, organization_id, department_id, workflow_id, workflow_revision,
                connector_id, repository, host_id, local_root, editor_step, editor_agent_id, state, base_commit,
                base_branch, generation, frozen_digest
            ) VALUES ('run', 'org', 'dept', 'wf', 1, 'connector', 'owner/repo', 'host',
                      '/private/workspace', 'edit', 'editor', 'READY', 'base', 'main', 1, 'digest-1')
        """)
        for attempt, state, exit_code in [('attempt-1', 'PASSED', 0), ('attempt-2', 'FAILED', 1)]:
            conn.execute("""
                INSERT INTO shared_workspace_verifications (
                    execution_id, generation, base_commit, frozen_digest, step_key, attempt, state, exit_code
                ) VALUES ('run', 1, 'base', 'digest-1', 'verify', ?, ?, ?)
            """, (attempt, state, exit_code))
        row = dict(conn.execute("SELECT * FROM shared_run_workspaces WHERE execution_id = 'run'").fetchone())

    receipts = WorkspaceVerifications(db)
    execution = db.get_workflow_execution('run')
    evidence = shared_workspace_evidence(db, execution, 'org').model_dump()
    assert evidence['verifications'] == [{'step_key': 'verify', 'state': 'FAILED', 'exit_code': 1}]
    assert 'local_root' not in evidence
    assert shared_workspace_evidence(db, execution, 'other-org') is None
    with pytest.raises(ValueError, match='missing passed checks'):
        receipts.require_passed(row, {'verify'})

    with db._get_connection() as conn:
        conn.execute("UPDATE shared_run_workspaces SET writer_attempt = 'writer'")
    owner = WorkspaceWriter('run', 'org', 'writer', 1, tmp_path / 'repo')
    journal = WorkspaceDockerJournal(db, owner)
    name = 'repo_sbx_' + ('a' * 24)
    journal.plan('container', name)
    assert journal.pending()[0]['state'] == 'CREATING'
    with pytest.raises(ValueError, match='unclaimed attempt'):
        journal.plan('container', name)
    journal.created(name, 'b' * 64)
    assert journal.pending()[0]['docker_id'] == 'b' * 64
    with pytest.raises(ValueError, match='evidence was recorded'):
        journal.removed(name, 'c' * 64)
    journal.removed(name, 'b' * 64)
    assert journal.pending() == []
    with db._get_connection() as conn:
        conn.execute("UPDATE shared_run_workspaces SET writer_attempt = NULL")
        conn.execute("DELETE FROM shared_workspace_verifications WHERE attempt = 'attempt-2'")
    assert receipts.require_passed(row, {'verify'})[0]['attempt'] == 'attempt-1'
    with pytest.raises(ValueError, match='missing passed checks'):
        receipts.require_passed(row, {'verify', 'another-check'})
    with db._get_connection() as conn:
        conn.execute("UPDATE shared_run_workspaces SET generation = 2, frozen_digest = 'digest-2'")
    assert shared_workspace_evidence(db, execution, 'org').verifications == []
    with pytest.raises(ValueError, match='missing passed checks'):
        receipts.require_passed(row, {'verify'})

    with db._get_connection() as conn:
        current = dict(conn.execute("SELECT * FROM shared_run_workspaces WHERE execution_id = 'run'").fetchone())
    db.save_agent(AgentConfig(id='publisher', name='Publisher', description='', system_prompt='',
                              organization_id='org', department_id='dept'))
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO task_runs (run_id, agent_id, prompt, status, created_at, organization_id)
                      VALUES ('publish-task', 'publisher', '', 'running', CURRENT_TIMESTAMP, 'org')""")
        conn.execute("""INSERT INTO workflow_step_runs (id, execution_id, step_key, agent_id, task_run_id, status)
                      VALUES ('publish-step', 'run', 'publish', 'publisher', 'publish-task', 'RUNNING')""")
        conn.execute("""INSERT INTO workflow_step_runs (id, execution_id, step_key, agent_id, task_run_id, status)
                      VALUES ('wrong-edit-step', 'run', 'edit', 'publisher', 'publish-task', 'RUNNING')""")
    store = SharedWorkspaceStore(db)
    with pytest.raises(ValueError, match='ownership changed'):
        store.claim_writer(current, 'publish-task')
    assert store.get('run', 'org')['writer_attempt'] is None
    publication = WorkspacePublication(db)
    candidate = WorkspaceCommit('c' * 40, 'd' * 40, 1)
    publication.reserve(current, step_key='publish', publisher_agent_id='publisher', publisher_task_id='publish-task',
                        branch='agent/shared/run', candidate=candidate)
    intent = publication.get('run', 'org')
    publication.start_push(intent)
    with pytest.raises(ValueError, match='no longer permits'):
        publication.start_push(intent)
    with db._get_connection() as conn:
        conn.execute("UPDATE task_runs SET status='cancelled' WHERE run_id='publish-task'")
    cancelled = db.get_task_run('publish-task')
    assert finish_shared_task(db, cancelled, error='Late cleanup failure.').status.value == 'cancelled'
    with pytest.raises(ValueError, match='does not match'):
        publication.confirm_push(intent, 'f' * 40)
    publication.confirm_push(intent, candidate.commit)
    with pytest.raises(ValueError, match='no longer permits'):
        publication.start_pr(intent)
    with db._get_connection() as conn:
        conn.execute("UPDATE task_runs SET status='running' WHERE run_id='publish-task'")
    db.update_workflow_execution('run', status='FAILED')
    with pytest.raises(ValueError, match='no longer permits'):
        publication.start_pr(intent)
    assert publication.get('run', 'org')['state'] == 'PUSH_CONFIRMED'
