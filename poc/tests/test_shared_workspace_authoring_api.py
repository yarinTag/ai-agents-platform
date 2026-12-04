"""AI-81 authoring through real FastAPI routes and SQLite revision storage."""
import json

import pytest

from poc.tests.test_shared_workspace_contract import shared_definition
from poc.tests.test_workflow_revisions import state  # noqa: F401

DEPARTMENT = 'shared-eng'
CONNECTOR = 'github-connector'
TOOLS = ['clone_repository', 'open_pull_request']


@pytest.fixture
def authoring(state):
    db, client = state
    db.create_department(id=DEPARTMENT, name='Shared Engineering', organization_id='org-a')
    db.save_mcp_connector({
        'id': CONNECTOR, 'name': 'GitHub', 'provider': 'github', 'status': 'CONNECTED',
        'configuration': {
            'allowed_repos': ['example/repository'],
            'department_default_tools': ['clone_repository'],
        },
        'organization_id': 'org-a',
    })
    db.grant_department_mcp_access(DEPARTMENT, CONNECTOR, allowed_tools=TOOLS, organization_id='org-a')
    return db, client


def create(client, definition):
    return client.post('/workflows', json={
        'name': 'Shared workspace', 'department_id': DEPARTMENT, 'initially_active': False,
        'definition_json': json.dumps(definition),
    })


def test_definition_round_trips_through_yaml_and_revision_history(authoring):
    db, client = authoring
    definition = shared_definition()
    response = create(client, definition)
    assert response.status_code == 201, response.text
    workflow = response.json()
    assert workflow['is_active'] is False
    path = f"/workflows/{workflow['id']}"
    update = client.put(path, json={
        'definition_yaml': workflow['definition_yaml'].replace('ref: main', 'ref: release'),
        'expected_revision': 1,
    })
    assert update.status_code == 200, update.text
    persisted = json.loads(db.get_workflow(workflow['id']).definition_json)
    assert persisted['shared_workspace'] == {**definition['shared_workspace'], 'ref': 'release'}
    assert persisted['steps'] == definition['steps']
    assert persisted['flow'] == definition['flow']
    history = client.get(f'{path}/revisions')
    assert history.status_code == 200, history.text
    assert [revision['revision'] for revision in history.json()] == [2, 1]
    assert [
        json.loads(revision['snapshot']['definition_json'])['shared_workspace']['ref']
        for revision in history.json()
    ] == ['release', 'main']


def test_invalid_shared_graph_and_legacy_conflict_fail_before_save(authoring):
    db, client = authoring
    broken_graph = shared_definition()
    broken_graph['steps'][2]['depends_on'] = []
    legacy = shared_definition()
    legacy['steps'][0]['params']['workspace'] = {
        'connector_id': CONNECTOR, 'repository': 'example/repository', 'mode': 'read',
    }
    for definition, code in (
        (broken_graph, 'SHARED_WORKSPACE_DAG'),
        (legacy, 'SHARED_WORKSPACE_CONFLICT'),
    ):
        response = create(client, definition)
        assert response.status_code == 400, response.text
        assert code in response.json()['detail']
    assert [workflow.id for workflow in db.list_workflows()] == ['wf']


@pytest.mark.parametrize('tools', [['clone_repository'], ['*']])
def test_shared_publication_requires_explicit_department_grant(authoring, tools):
    db, client = authoring
    db.grant_department_mcp_access(DEPARTMENT, CONNECTOR, allowed_tools=tools, organization_id='org-a')
    response = create(client, shared_definition())
    assert response.status_code == 422, response.text
    assert 'SHARED_WORKSPACE_TARGET' in response.json()['detail']


def test_unlisted_repository_is_rejected(authoring):
    _, client = authoring
    definition = shared_definition()
    definition['shared_workspace']['repository'] = 'example/not-allowlisted'
    response = create(client, definition)
    assert response.status_code == 422, response.text
    assert 'SHARED_WORKSPACE_TARGET' in response.json()['detail']


def test_department_change_and_activation_recheck_saved_target(authoring):
    db, client = authoring
    response = create(client, shared_definition())
    assert response.status_code == 201, response.text
    workflow_id = response.json()['id']
    path = f'/workflows/{workflow_id}'
    db.create_department(id='other-eng', name='Other Engineering', organization_id='org-a')
    denied = client.put(path, json={'department_id': 'other-eng', 'expected_revision': 1})
    assert denied.status_code == 422, denied.text
    assert 'SHARED_WORKSPACE_TARGET' in denied.json()['detail']

    enabled = client.put(path, json={'is_active': True, 'expected_revision': 1})
    assert enabled.status_code == 200, enabled.text
    db.revoke_department_mcp_access(DEPARTMENT, CONNECTOR)
    disabled = client.put(path, json={'is_active': False, 'expected_revision': 2})
    assert disabled.status_code == 200, disabled.text
    denied = client.put(path, json={'is_active': True, 'expected_revision': 3})
    assert denied.status_code == 422, denied.text
    assert 'SHARED_WORKSPACE_TARGET' in denied.json()['detail']
    workflow = db.get_workflow(workflow_id)
    assert workflow.is_active is False
    assert workflow.revision == 3
    assert workflow.department_id == DEPARTMENT
