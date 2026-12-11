"""Workflow authorization and GitLab snapshot protocol replay in isolated services."""
import hashlib
import json
import shutil

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from governance.registry import capability
from integrations.gitlab_checkout import stage_gitlab_checkout
from integrations.gitlab_read import GitLabProjectTransport
from integrations.tool_definitions import ToolAccessError
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.test_generic_governance_api import auth, baseline
from runtime.env_hygiene import strip_secrets
from workflows.engine import WorkflowEngine
from workflows.execution_models import MCPGovernanceViolationError
from workflows.git_clone_runner import read_checkout
from workflows.parser import WorkflowParser
from workflows.sandbox import SandboxManager

FLAG = 'PLATFORM_WORKFLOW_GITLAB_CHECKOUTS'
PROFILES = 'PLATFORM_GITLAB_CHECKOUT_PROFILES'
CONNECTOR = 'atlas-gitlab'
REPOSITORY = 'team/platform/service'
TOKEN = 'isolated-project-token'
COMMIT = 'a' * 40
CHILD = 'b' * 40
CONTENT = b'print("checkout")\n'
BLOB = hashlib.sha1(f'blob {len(CONTENT)}\0'.encode() + CONTENT).hexdigest()


@pytest.fixture
def gitlab_workspace(baseline, monkeypatch, tmp_path):
    db, client = baseline
    monkeypatch.setenv(FLAG, '1')
    _, certificate = authority_certificate()
    profile = {'connection': {'server': 'https://gitlab.example.test',
                              'ca_pem': certificate.public_bytes(serialization.Encoding.PEM).decode()},
               'projects': {'17': {'repository': REPOSITORY, 'token': TOKEN}}}
    monkeypatch.setenv(PROFILES, json.dumps({'atlas': {CONNECTOR: profile}}))
    db.save_mcp_connector({'id': CONNECTOR, 'provider': 'gitlab', 'status': 'CONNECTED',
        'name': 'Bound GitLab', 'organization_id': 'atlas', 'configuration': {'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access('atlas_engineering', CONNECTOR, ['clone_repository', 'run_repository_script'])
    source = {'provider': 'gitlab', 'alias': 'app', 'connector_id': CONNECTOR, 'project_id': 17,
              'repository': REPOSITORY, 'ref': 'main', 'sparse_paths': ['ci']}
    definition = {'steps': [{'key': 'checkout', 'type': 'git.clone', 'agent_id': 'atlas_engineering',
                            'params': {'repos': [source]}}]}
    workflow = db.create_workflow(id='gitlab-checkout', name='Bound project', organization_id='atlas',
                                  department_id='atlas_engineering', definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    return db, client, profile, workflow, WorkflowEngine(db, sandbox_manager=sandbox)


@pytest.fixture
def gitlab_replay(monkeypatch):
    provider = FastAPI()
    observed = []
    change = {}

    @provider.get('/api/v4/projects/{project_id}/{operation:path}')
    @provider.get('/api/v4/projects/{project_id}')
    def read(request: Request, project_id: int, operation: str = ''):
        assert project_id == 17 or project_id == 18 and change.get('submodule')
        assert request.headers['private-token'] == (TOKEN if project_id == 17 else TOKEN + '-child')
        observed.append((request.url.path, dict(request.query_params)))
        if operation == '':
            callback = change.get('on_project')
            if callback:
                callback()
            repository = change.get('repository', REPOSITORY) if project_id == 17 else REPOSITORY + '-child'
            return {'id': project_id, 'path_with_namespace': repository}
        if project_id == 18 and operation == f'repository/commits/{CHILD}':
            return {'id': CHILD}
        if operation in ('repository/commits/main', f'repository/commits/{COMMIT}'):
            return {'id': COMMIT}
        if operation == 'repository/tree':
            assert request.query_params['ref'] == (COMMIT if project_id == 17 else CHILD)
            tree = [
                {'type': 'tree', 'mode': '040000', 'id': 'c' * 40, 'path': 'ci'},
                {'type': 'blob', 'mode': '100644', 'id': BLOB, 'path': 'ci/check.py'},
                {'type': 'blob', 'mode': '100644', 'id': 'd' * 40, 'path': 'ignored.txt'},
            ]
            if project_id == 17 and change.get('submodule'):
                tree.append({'type': 'commit', 'mode': '160000', 'id': CHILD, 'path': 'ci/vendor'})
            return Response(json.dumps(tree), media_type='application/json',
                            headers={'x-page': '1', 'x-per-page': '100', 'x-next-page': ''})
        if operation == f'repository/blobs/{BLOB}/raw':
            return Response(change.get('blob', CONTENT), media_type='application/octet-stream')
        pytest.fail(f'Unexpected GitLab request: {operation}')

    original_init = GitLabProjectTransport.__init__
    with TestClient(provider) as http:
        def connect(self, connection, project_id, token_provider):
            original_init(self, connection, project_id, token_provider)
            self.client.close()

            def replay(request):
                assert request.url.host == 'gitlab.example.test'
                result = http.get(request.url.raw_path.decode(), headers=dict(request.headers))
                return httpx.Response(result.status_code, headers=result.headers, stream=httpx.ByteStream(result.content))

            self.client = httpx.Client(base_url=connection.server, transport=httpx.MockTransport(replay))

        monkeypatch.setattr(GitLabProjectTransport, '__init__', connect)
        yield observed, change


def test_gitlab_workflow_checks_pinned_content_and_replays_its_own_receipt(gitlab_workspace, gitlab_replay, tmp_path):
    db, client, _, workflow, engine = gitlab_workspace
    observed, _ = gitlab_replay
    run = engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert run.status == 'COMPLETED', run.error_message
    response = client.get(f'/api/v1/workflows/executions/{run.id}', headers=auth())
    assert response.status_code == 200 and TOKEN not in response.text and 'gitlab.example.test' not in response.text
    db.update_workflow_execution(run.id, status='RUNNING')
    step, configuration, pins = read_checkout(db, run.id, 'checkout')
    assert pins['app']['commit'] == COMMIT
    directory = tmp_path / 'materialized'
    stage_gitlab_checkout(db, run.id, step, configuration.repos[0], directory, lambda: None, pins['app'])
    assert (directory / 'ci/check.py').read_bytes() == CONTENT
    assert not (directory / 'ignored.txt').exists() and not (directory / '.git').exists()
    assert observed[-3][0] == f'/api/v4/projects/17/repository/commits/{COMMIT}'
    assert len(observed) == 8
    shutil.rmtree(directory)


def test_gitlab_receipt_cannot_transfer_to_a_different_origin(gitlab_workspace, gitlab_replay, monkeypatch, tmp_path):
    db, _, profile, workflow, engine = gitlab_workspace
    run = engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert run.status == 'COMPLETED', run.error_message
    db.update_workflow_execution(run.id, status='RUNNING')
    step, configuration, pins = read_checkout(db, run.id, 'checkout')
    profile['connection']['server'] = 'https://elsewhere.example.test'
    monkeypatch.setenv(PROFILES, json.dumps({'atlas': {CONNECTOR: profile}}))
    with pytest.raises(ToolAccessError, match='origin or CA differs'):
        stage_gitlab_checkout(db, run.id, step, configuration.repos[0], tmp_path / 'unused',
                              lambda: None, pins['app'])
    assert len(gitlab_replay[0]) == 4


def test_gitlab_submodule_uses_parent_commit_and_its_own_credentials(
        gitlab_workspace, gitlab_replay, monkeypatch, tmp_path):
    from integrations.git_clone_step import prepare_repositories

    db, _, profile, workflow, engine = gitlab_workspace
    observed, change = gitlab_replay
    change['submodule'] = True
    child_repository = REPOSITORY + '-child'
    profile['projects']['18'] = {'repository': child_repository, 'token': TOKEN + '-child'}
    monkeypatch.setenv(PROFILES, json.dumps({'atlas': {CONNECTOR: profile}}))
    connector = db.get_mcp_connector(CONNECTOR)
    connector.configuration['allowed_repos'].append(child_repository)
    db.save_mcp_connector(connector)
    raw = json.loads(workflow.definition_json)
    repos = raw['steps'][0]['params']['repos']
    repos[0].update(submodules=True, submodule_paths={'ci/vendor': 'child'})
    repos.append({'provider': 'gitlab', 'alias': 'child', 'connector_id': CONNECTOR,
                  'project_id': 18, 'repository': child_repository, 'sparse_paths': ['ci']})
    db.update_workflow(workflow.id, definition_json=json.dumps(raw))
    run = engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert run.status == 'COMPLETED', run.error_message
    db.update_workflow_execution(run.id, status='RUNNING')
    step, configuration, pins = read_checkout(db, run.id, 'checkout')
    assert pins['child']['commit'] == CHILD
    root = tmp_path / 'sources-replay'
    result = prepare_repositories(db, run.id, step, configuration, root, require_active=lambda: None, pinned=pins)
    assert result['repositories']['app']['submodules'] == {'ci/vendor': CHILD}
    assert (root / 'sources/app/ci/vendor/ci/check.py').read_bytes() == CONTENT
    assert not (root / 'sources/child').exists()
    assert sum(path == f'/api/v4/projects/18/repository/commits/{CHILD}' for path, _ in observed) == 2
    with db._get_connection() as connection:
        connection.execute("""UPDATE task_runs SET result=json_set(result, '$.repositories.child.commit', ?)
            WHERE run_id=(SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND step_key='checkout')""",
            ('f' * 40, run.id))
    with pytest.raises(ToolAccessError, match='receipt does not match'):
        read_checkout(db, run.id, 'checkout')


@pytest.mark.parametrize('reason', ['flag', 'wildcard', 'wrong-id'])
def test_gitlab_workflow_denies_unconfigured_scope_before_transport(gitlab_workspace, gitlab_replay, monkeypatch, reason):
    db, _, _, workflow, engine = gitlab_workspace
    if reason == 'flag':
        monkeypatch.delenv(FLAG)
        assert capability('gitlab.clone_repository') is None
    elif reason == 'wildcard':
        db.grant_department_mcp_access('atlas_engineering', CONNECTOR, '*')
    else:
        raw = json.loads(workflow.definition_json)
        raw['steps'][0]['params']['repos'][0]['project_id'] = 18
        db.update_workflow(workflow.id, definition_json=json.dumps(raw))
    with pytest.raises(MCPGovernanceViolationError):
        engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert gitlab_replay[0] == []


@pytest.mark.parametrize('failure', ['namespace', 'blob', 'revocation'])
def test_gitlab_workflow_never_completes_on_changed_authority_or_data(gitlab_workspace, gitlab_replay, failure):
    db, _, _, workflow, engine = gitlab_workspace
    observed, change = gitlab_replay
    if failure == 'namespace':
        change['repository'] = 'other/project'
    elif failure == 'blob':
        change['blob'] = b'tampered'
    else:
        change['on_project'] = lambda: db.revoke_department_mcp_access('atlas_engineering', CONNECTOR)
    run = engine.execute_workflow(workflow.id, user_context={'sub': 'atlas_ORG_ADMIN'})
    assert run.status == 'FAILED', run.error_message
    assert len(observed) == (4 if failure == 'blob' else 1)
    assert TOKEN not in (run.error_message or '')


def test_gitlab_opts_into_snapshot_only_and_keeps_profile_out_of_worker_env(monkeypatch):
    step = {'key': 'checkout', 'type': 'git.clone', 'params': {'repos': [{
        'alias': 'app', 'provider': 'gitlab', 'connector_id': CONNECTOR, 'project_id': 17,
        'repository': REPOSITORY, 'ref': 'main', 'depth': 2,
    }]}}
    with pytest.raises(ValueError, match='depth 1'):
        WorkflowParser.from_dict({'steps': [step]})
    monkeypatch.setenv('PLATFORM_AGENT_ENV_PASSTHROUGH', PROFILES)
    assert PROFILES not in strip_secrets({PROFILES: TOKEN})
