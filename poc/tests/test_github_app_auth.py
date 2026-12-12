"""GitHub App token scope with real RSA, FastAPI replay and SQLite connectors."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import base64
import json
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient
import pytest

from governance.policy import decide
from integrations import github_app_auth, github_prs
from integrations.tool_definitions import ToolAccessError
from integrations.tool_executor import WorkflowToolExecutor
from integrations.tool_scopes import prepare_execution_context, prepare_scope
from poc.tests.test_generic_governance_api import auth, baseline
from runtime.env_hygiene import strip_secrets
from runtime.models import AgentRun, TaskStatus
from workflows.parser import WorkflowParser

PROFILES = 'PLATFORM_GITHUB_APP_PRIVATE_PROFILES'
CONNECTOR = 'atlas_github'
REPOSITORY = 'owner/repository'
APP_TOKEN = 'ghs_fixture.signature_123'


@pytest.fixture(scope='module')
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def app_connector(baseline, monkeypatch, signing_key):
    db, client = baseline
    pem = signing_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                   serialization.NoEncryption()).decode()
    profile = {'app_id': 71, 'installation_id': 81, 'private_key': pem, 'repositories': {REPOSITORY: 901}}
    monkeypatch.setenv(PROFILES, json.dumps({'atlas': {CONNECTOR: profile}}))
    response = client.put(f'/api/v1/mcp/connectors/{CONNECTOR}', headers=auth(),
                          json={'configuration': {'github_auth_mode': 'app', 'allowed_repos': [REPOSITORY]}})
    assert response.status_code == 200, response.text
    assert 'PRIVATE KEY' not in response.text and APP_TOKEN not in response.text
    validation = client.post(f'/api/v1/mcp/connectors/{CONNECTOR}/test', headers=auth())
    assert validation.status_code == 200 and validation.json()['status'] == 'CONFIGURED'
    return db, profile


def _decode(part):
    return base64.urlsafe_b64decode(part + b'=' * (-len(part) % 4))


@contextmanager
def _github_token_replay(monkeypatch, signing_key, repositories):
    provider = FastAPI()
    seen = []
    override = {}

    @provider.post('/app/installations/81/access_tokens', status_code=201)
    def create_token(payload: dict, authorization: str = Header()):
        first, second, signature = authorization.removeprefix('Bearer ').encode().split(b'.')
        assert json.loads(_decode(first))['alg'] == 'RS256'
        now = int(time.time())
        claims = json.loads(_decode(second))
        assert claims['iss'] == '71' and now - 75 <= claims['iat'] <= now and now < claims['exp'] <= now + 600
        signing_key.public_key().verify(_decode(signature), first + b'.' + second, padding.PKCS1v15(), hashes.SHA256())
        identifier, = payload['repository_ids']
        repository, token = repositories[identifier]
        seen.append((identifier, payload['permissions']))
        expires = datetime.now(timezone.utc) + timedelta(minutes=50)
        return {'token': token, 'expires_at': expires.isoformat(timespec='seconds'),
                'repositories': [{'id': identifier, 'full_name': repository}],
                'permissions': {**payload['permissions'], 'metadata': 'read'}, **override}

    @provider.get('/repos/owner/repository/pulls')
    def pulls(authorization: str = Header()):
        assert authorization == 'Bearer ' + APP_TOKEN
        return []

    with TestClient(provider) as client:
        def replay(host, path, headers, params=None, payload=None, accepted=(200,), method=None):
            assert host == 'api.github.com'
            result = client.request(method or ('POST' if payload else 'GET'), path,
                                    headers=headers, params=params, json=payload)
            assert result.status_code in accepted, result.text
            return result.json()

        monkeypatch.setattr(github_app_auth, 'request_json', replay)
        monkeypatch.setattr(github_prs, 'request_json', replay)
        yield seen, override


@pytest.fixture
def github_replay(monkeypatch, signing_key):
    with _github_token_replay(monkeypatch, signing_key, {901: (REPOSITORY, APP_TOKEN)}) as replay:
        yield replay


@pytest.fixture
def github_parallel_app(monkeypatch, signing_key):
    repositories = {901: ('team/app', 'ghs_fixture.app_read'), 902: ('team/library', 'ghs_fixture.library_read')}
    pem = signing_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                   serialization.NoEncryption()).decode()
    monkeypatch.setenv(PROFILES, json.dumps({'atlas': {'script-multirepo': {
        'app_id': 71, 'installation_id': 81, 'private_key': pem,
        'repositories': {repository: identifier for identifier, (repository, _) in repositories.items()},
    }}}))
    with _github_token_replay(monkeypatch, signing_key, repositories) as (seen, _):
        yield {f'https://github.com/{repository}.git': token for repository, token in repositories.values()}, seen


def test_github_app_mints_one_repository_token_and_reuses_it_for_reads(app_connector, github_replay):
    db, _ = app_connector
    seen, _ = github_replay
    client = github_prs.GitHubReads(REPOSITORY, lambda: db.get_mcp_connector(CONNECTOR), github_app_auth.PR_ACCESS)
    assert client.open_pulls()['pull_requests'] == []
    assert client.open_pulls()['pull_requests'] == []
    client.write_headers({'contents': 'write'})
    assert seen == [(901, {'pull_requests': 'read'}), (901, {'contents': 'write'})]
    assert decide(db, 'atlas', 'atlas_engineering', CONNECTOR, 'github.get_pull_request',
                  REPOSITORY, user_id='atlas_ORG_ADMIN')['decision'] == 'allowed'


@pytest.mark.parametrize('override', [
    {'repositories': []}, {'repositories': [{'id': 902, 'full_name': REPOSITORY}]},
    {'repositories': [{'id': 901, 'full_name': REPOSITORY}, {'id': 2, 'full_name': 'owner/other'}]},
    {'permissions': {'pull_requests': 'write'}}, {'repository_selection': 'all'},
    {'expires_at': '2025-01-01T00:00:00Z'},
    {'expires_at': '2100-01-01T00:00:00Z'}, {'token': 'bad\r\nHeader'},
])
def test_github_app_rejects_unconfirmed_provider_scope(app_connector, github_replay, override):
    db, _ = app_connector
    github_replay[1].update(override)
    connector = lambda: db.get_mcp_connector(CONNECTOR)
    client = github_prs.GitHubReads(REPOSITORY, connector, github_app_auth.PR_ACCESS)
    with pytest.raises(ToolAccessError, match='did not confirm'):
        client.get('pulls')


def test_github_app_rotation_during_issuance_prevents_token_release(app_connector, github_replay, monkeypatch):
    db, profile = app_connector
    credential = github_app_auth.credential_for(db.get_mcp_connector(CONNECTOR), REPOSITORY)
    seen, _ = github_replay

    def check():
        if seen:
            monkeypatch.setenv(PROFILES, json.dumps({'atlas': {CONNECTOR: {**profile, 'installation_id': 82}}}))
        credential.require_current(db.get_mcp_connector(CONNECTOR))

    with pytest.raises(ToolAccessError, match='credentials changed'):
        credential.issue(github_app_auth.CLONE_ACCESS, check)
    assert seen == [(901, {'contents': 'read'})]


def test_github_app_profile_is_repo_and_tenant_bound_and_pat_remains_supported(app_connector, monkeypatch):
    db, _ = app_connector
    with pytest.raises(ToolAccessError, match='not bound'):
        github_app_auth.credential_for(db.get_mcp_connector(CONNECTOR), 'owner/other')
    connector = db.get_mcp_connector(CONNECTOR)
    connector.organization_id = 'boreal'
    connector.configuration['token'] = 'legacy-pat'
    with pytest.raises(ToolAccessError, match='profile is missing'):
        github_app_auth.credential_for(connector, REPOSITORY)
    connector.configuration['github_auth_mode'] = 'pat'
    credential = github_app_auth.credential_for(connector, REPOSITORY)
    assert credential.issue(github_app_auth.CLONE_ACCESS, lambda: None) == ('legacy-pat', None)
    monkeypatch.setenv('PLATFORM_AGENT_ENV_PASSTHROUGH', PROFILES)
    assert PROFILES not in strip_secrets({PROFILES: 'private'}, keep={PROFILES})


def test_github_app_mode_requires_explicit_permissions(app_connector, github_replay):
    db, _ = app_connector
    connector = lambda: db.get_mcp_connector(CONNECTOR)
    credential = github_app_auth.credential_for(connector(), REPOSITORY)
    for permissions in ({}, {'administration': 'write'}):
        with pytest.raises(ToolAccessError, match='explicit supported repository permissions'):
            credential.issue(permissions, lambda: credential.require_current(connector()))
    assert github_replay[0] == []


def test_github_app_workflow_tool_dispatch_and_receipt(app_connector, github_replay):
    db, _ = app_connector
    resource = {'connector_id': CONNECTOR, 'repository': REPOSITORY, 'tool_name': 'list_open_pull_requests'}
    raw = {'steps': [{'key': 'review', 'agent_id': 'atlas_engineering', 'mcp_servers': [CONNECTOR],
                      'params': {'authorized_resources': [resource]}}]}
    definition = WorkflowParser.from_dict(raw)
    workflow = db.create_workflow(id='app-auth-workflow', name='PR review', organization_id='atlas',
                                  department_id='atlas_engineering', definition_json=json.dumps(raw))
    execution = db.create_workflow_execution('app-auth-run', workflow.id, 'MANUAL',
                                             department_id=workflow.department_id, status='RUNNING')
    prepare_execution_context(db, execution, workflow, definition, {'sub': 'atlas_ORG_ADMIN'})
    task_id = 'wf_task_app'
    db.save_task_run(AgentRun(task_id, 'atlas_engineering', None, 'Review', TaskStatus.RUNNING,
                              datetime.now(), organization_id='atlas'))
    prepare_scope(db, task_id, execution.id, definition.steps[0])
    executor = WorkflowToolExecutor(db, task_id)
    tool = next(iter(executor.entries))
    assert executor.call(tool, {'repository': REPOSITORY})['pull_requests'] == []
    assert executor.call(tool, {'repository': REPOSITORY})['pull_requests'] == []
    assert github_replay[0] == [(901, {'pull_requests': 'read'})]
    receipts = db.list_mcp_tool_calls(task_id=task_id)
    assert len(receipts) == 1 and receipts[0].status == 'COMPLETED'
    assert APP_TOKEN not in receipts[0].result and 'PRIVATE KEY' not in repr(receipts[0].arguments)
