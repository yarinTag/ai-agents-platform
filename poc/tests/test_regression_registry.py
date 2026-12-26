"""Real JWT, department authorization, workflow parser and disposable SQLite."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.router_registry import register_routers
from backend.dependencies import get_db_manager
from backend.security import create_access_token
from persistence import DatabaseManager
from storage.regression_registry import install

ROOT = '/api/v1/regression'
ENV = {'name': 'Offline', 'profile': 'standard', 'image_digest': 'sha256:' + 'b' * 64}
SUITE = {'name': 'Smoke', 'workflow_id': 'wf', 'workflow_revision': 1,
         'cases': [{'key': 'check', 'adapter': 'json', 'assertions': ['ok']}]}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_REGRESSION_REGISTRY', '1')
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = DatabaseManager(str(tmp_path / 'registry.db'))
    for org in ('one', 'two'):
        db.create_organization(id=org, name=org, slug=org)
        db.create_department(id=org, name=org, organization_id=org)
        db.create_user(id=org, organization_id=org, email=org + '@example.test',
                       full_name=org, role='ORG_ADMIN')
    db.create_department(id='other', name='Other', organization_id='one')
    step = {'key': 'check', 'type': 'script.run', 'agent_id': 'tester', 'params': {
        'script': {'path': 'check.py', 'interpreter': 'python'},
        'workspace': {'connector_id': 'repo', 'repository': 'team/sample', 'ref': 'a' * 40}}}
    db.create_workflow('wf', 'Smoke', json.dumps({'steps': [step]}),
                       department_id='one', organization_id='one')
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    with TestClient(app, headers=auth('one')) as client:
        client.params = {'department_id': 'one'}
        yield db, client


def auth(org):
    return {'Authorization': 'Bearer ' + create_access_token({'sub': org, 'org_id': org, 'role': 'ORG_ADMIN'})}


def test_registry(api):
    db, client = api
    assert client.get(ROOT + '/suites').status_code == 503
    install(db)
    install(db)
    env = client.post(ROOT + '/environments', json=ENV)
    assert env.status_code == 201, env.text
    response = client.post(ROOT + '/suites', json=SUITE)
    assert response.status_code == 201, response.text
    url = ROOT + '/suites/' + response.json()['object_id']
    body = dict(suite_revision=1, environment_id=env.json()['object_id'],
                environment_revision=1, target_commit='a' * 40)
    first = client.post(url + '/preview', json=body)
    assert first.status_code == 200, first.text
    assert first.json()['dispatch_authorized'] is False
    assert first.json() == client.post(url + '/preview', json=body).json()
    assert client.post(url + '/preview', json=dict(body, target_commit='b' * 40)).status_code == 409
    headers = {'Idempotency-Key': 'test-1'}
    def freeze(_):
        result = client.post(url + '/plans', headers=headers, json=body)
        assert result.status_code == 200, result.text
        return result.json()
    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(freeze, range(2))
    assert left == right and left['plan_sha256'] == first.json()['plan_sha256']
    location = ROOT + '/plans/' + left['plan_id']
    assert client.get(location).json() == left
    assert client.get(location, params={'department_id': 'other'}).status_code == 404
    assert client.post(url + '/plans', headers=headers, json=dict(body, suite_revision=2)).status_code == 409
    history = url + '/revisions'
    assert client.get(history, headers=auth('two'), params={'department_id': 'two'}).status_code == 404
    assert client.get(history, headers={'X-Department-ID': 'other'}).status_code in (403, 404)
    def save(i):
        return client.post(history, params={'expected_revision': 1}, json=dict(SUITE, name=str(i))).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, [1, 2])) == [201, 409]
    assert [r['revision'] for r in client.get(history).json()] == [2, 1]
    assert client.get(ROOT + '/suites').json()[0]['revision'] == 2
    assert client.post(url + '/preview', json=body).status_code == 409
    assert freeze(0) == left
    with db._get_connection() as conn:
        assert conn.execute('SELECT count(*) FROM regression_plans').fetchone()[0] == 1
        assert not conn.execute('SELECT * FROM workflow_executions').fetchall()


def test_revocation_and_validation(api):
    db, client = api
    install(db)
    case = SUITE['cases'][0]
    for cases in ([case, case], [dict(case, depends_on=['check'])], [dict(case, depends_on=['missing'])]):
        assert client.post(ROOT + '/suites', json=dict(SUITE, cases=cases)).status_code == 422
    assert client.post(ROOT + '/environments', json=dict(ENV, password='x')).status_code == 422
    with db._get_connection() as conn:
        conn.execute("UPDATE users SET role='MEMBER' WHERE id='one'")
        conn.execute("INSERT INTO department_members VALUES ('m','one','one','MEMBER',CURRENT_TIMESTAMP)")
    assert client.get(ROOT + '/suites').status_code == 200
    assert client.post(ROOT + '/environments', json=ENV).status_code == 404
    assert client.get(ROOT + '/environments').json() == []
    with db._get_connection() as conn:
        conn.execute("DELETE FROM department_members WHERE id='m'")
    assert client.get(ROOT + '/suites').status_code == 403
