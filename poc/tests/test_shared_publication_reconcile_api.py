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
