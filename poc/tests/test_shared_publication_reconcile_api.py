"""Real HTTP admission for shared publication reconciliation."""
from poc.tests.test_generic_governance_api import auth, baseline


def test_reconciliation_requires_current_manager_and_stopped_run(baseline):
    db, client = baseline
    workflow = db.create_workflow(id='reconcile-workflow', name='Reconcile', definition_json='{}',
                                  organization_id='atlas', department_id='atlas_engineering')
    db.create_workflow_execution('reconcile-run', workflow.id, 'MANUAL',
                                 department_id='atlas_engineering', status='RUNNING')
    path = '/api/v1/workflows/executions/reconcile-run/shared-publication/reconcile'
    assert client.post(path, headers=auth('MEMBER')).status_code in (403, 404)
    assert client.post(path, headers=auth('MANAGER', org='boreal')).status_code == 404
    assert client.post(path, headers=auth('MANAGER')).status_code == 409
    db.update_user('atlas_MANAGER', role='OPERATOR')
    assert client.post(path, headers=auth('MANAGER')).status_code in (403, 404)


def test_shared_execution_responses_are_scoped_and_omit_private_paths(baseline):
    from storage.shared_workspace import install_shared_workspace_schema

    db, client = baseline
    workflow = db.create_workflow(
        id='shared-evidence-wf', name='Evidence', definition_json='{}',
        organization_id='atlas', department_id='atlas_engineering',
    )
    db.create_workflow_execution(
        'shared-evidence-run', workflow.id, 'MANUAL', status='FAILED',
        department_id='atlas_engineering', sandbox_path='/private/shared-sandbox',
    )
    db.create_workflow_execution(
        'legacy-evidence-run', workflow.id, 'MANUAL', status='FAILED',
        department_id='atlas_engineering', sandbox_path='/legacy/sandbox',
    )
    with db._get_connection() as conn:
        install_shared_workspace_schema(conn)
        conn.execute("""
            INSERT INTO shared_run_workspaces (
                execution_id, organization_id, department_id, workflow_id, workflow_revision,
                connector_id, repository, host_id, local_root, editor_step, editor_agent_id,
                state, base_commit, base_branch, generation, frozen_digest
            ) VALUES ('shared-evidence-run', 'atlas', 'atlas_engineering', ?, 1,
                      'atlas_github', 'owner/repository', 'host', '/private/shared-root',
                      'edit', 'atlas_engineering', 'FENCED', 'base', 'main', 1, 'digest')
        """, (workflow.id,))
        conn.execute("""
            INSERT INTO shared_workspace_verifications (
                execution_id, generation, base_commit, frozen_digest,
                step_key, attempt, state, exit_code, log_excerpt
            ) VALUES ('shared-evidence-run', 1, 'base', 'digest', 'verify',
                      'private-attempt', 'PASSED', 0, 'private-verifier-output')
        """)

    path = '/api/v1/workflows/executions'
    listed = client.get(path, params={'workflow_id': workflow.id}, headers=auth('MANAGER'))
    assert listed.status_code == 200, listed.text
    runs = {run['id']: run for run in listed.json()}
    assert runs['shared-evidence-run']['sandbox_path'] is None
    assert runs['legacy-evidence-run']['sandbox_path'] == '/legacy/sandbox'

    shared = client.get(f'{path}/shared-evidence-run', headers=auth('MANAGER'))
    assert shared.status_code == 200, shared.text
    detail = shared.json()
    assert detail['sandbox_path'] is None
    evidence = detail['shared_workspace']
    assert evidence['base_commit'] == 'base'
    assert evidence['frozen_digest'] == 'digest'
    assert evidence['verifications'] == [{'step_key': 'verify', 'state': 'PASSED', 'exit_code': 0}]
    for private in ('/private/shared', 'private-verifier-output', 'private-attempt'):
        assert private not in shared.text
    assert client.get(f'{path}/shared-evidence-run', headers=auth(org='boreal')).status_code == 404
