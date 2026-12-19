"""Manual-only GitHub App read acceptance for two explicitly isolated repositories."""
import json
import os
from pathlib import Path
import re

import pytest

from backend.dependencies import get_workflow_engine
from integrations.repo_workspace import validate_repository_target
from poc.tests.test_generic_governance_api import auth, baseline
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager


def app_profile(sources):
    names = ('GITHUB_APP_TEST_APP_ID', 'GITHUB_APP_TEST_INSTALLATION_ID', 'GITHUB_APP_TEST_PRIVATE_KEY_FILE')
    if any(not os.getenv(name) for name in names):
        pytest.fail('Explicit isolated App, installation and key file are required.')
    return {
        'app_id': int(os.environ['GITHUB_APP_TEST_APP_ID']),
        'installation_id': int(os.environ['GITHUB_APP_TEST_INSTALLATION_ID']),
        'private_key': Path(os.environ['GITHUB_APP_TEST_PRIVATE_KEY_FILE']).read_text(encoding='utf-8'),
        'repositories': {source['repository']: source['repository_id'] for source in sources},
    }


def _repositories():
    if not os.getenv('GITHUB_APP_TEST_REPOSITORIES'):
        pytest.fail('Explicit isolated repository targets are required.')
    repositories = json.loads(os.environ['GITHUB_APP_TEST_REPOSITORIES'])
    if not isinstance(repositories, list) or len(repositories) != 2:
        pytest.fail('Supply exactly two isolated repository targets.')
    for source in repositories:
        if not isinstance(source, dict) or set(source) != {
                'repository', 'repository_id', 'ref', 'expected_commit', 'sparse_paths'}:
            pytest.fail('Each target requires repository, repository_id, ref, expected_commit and sparse_paths.')
        validate_repository_target(source['repository'], source['ref'])
        if not source['ref'] or not re.fullmatch('[0-9a-f]{40}', source['expected_commit']):
            pytest.fail('Supply a branch and its exact expected commit.')
        if type(source['repository_id']) is not int or source['repository_id'] <= 0:
            pytest.fail('Supply a positive numeric repository ID.')
        if not isinstance(source['sparse_paths'], list) or not source['sparse_paths']:
            pytest.fail('Supply explicit bounded paths from the isolated repository.')
    if len({source['repository'] for source in repositories}) != 2 or len({
            source['repository_id'] for source in repositories}) != 2:
        pytest.fail('The two repositories and their numeric IDs must be distinct.')
    return repositories


def test_real_github_app_branches_and_parallel_pinned_checkout(baseline, monkeypatch, tmp_path, record_property):
    if os.getenv('GITHUB_APP_TEST_READS') != 'isolated-repositories-only':
        pytest.skip('Requires explicit isolated GitHub repositories and App read authorization.')
    if os.name != 'posix':
        pytest.fail('Run this acceptance on a POSIX backend with Git.')
    sources = _repositories()
    db, client = baseline
    org, department, connector_id = 'atlas', 'atlas_engineering', 'atlas_github'
    profile = app_profile(sources)
    monkeypatch.setenv('PLATFORM_GITHUB_APP_PRIVATE_PROFILES', json.dumps({org: {connector_id: profile}}))
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))
    db.save_mcp_connector({'id': connector_id, 'name': 'Isolated GitHub App test', 'provider': 'github',
        'status': 'CONNECTED', 'organization_id': org, 'configuration': {
            'github_auth_mode': 'app', 'allowed_repos': [source['repository'] for source in sources],
        }})
    db.grant_department_mcp_access(department, connector_id, allowed_tools=['clone_repository'], organization_id=org)
    for source in sources:
        path = f'/api/v1/mcp/connectors/{connector_id}/repos/{source["repository"]}/branches'
        branches = client.get(path, headers=auth('MEMBER'))
        assert branches.status_code == 200 and source['ref'] in branches.json()['branches']
    repos = [{'alias': f'repo{index}', 'connector_id': connector_id, 'repository': source['repository'],
              'ref': source['ref'], 'sparse_paths': source['sparse_paths']}
             for index, source in enumerate(sources)]
    definition = {'steps': [{'key': 'checkout', 'type': 'git.clone', 'agent_id': department, 'timeout_seconds': 180,
                             'params': {'repos': repos}}]}
    workflow = db.create_workflow(id='live-github-app', name='Isolated GitHub App checkout',
        organization_id=org, department_id=department, is_active=True, definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    client.app.dependency_overrides[get_workflow_engine] = lambda: engine
    response = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', headers=auth(), json={})
    assert response.status_code == 200 and response.json()['status'] == 'COMPLETED'
    execution_id = response.json()['id']
    detail = client.get(f'/api/v1/workflows/executions/{execution_id}', headers=auth('MEMBER')).json()
    step, = detail['step_runs']
    assert step['status'] == 'COMPLETED'
    receipts = json.loads(step['output_data'])['repositories']
    assert receipts == {repo['alias']: {'repository': source['repository'], 'commit': source['expected_commit'],
                                      'ref': source['ref'], 'branch': source['ref']}
                        for repo, source in zip(repos, sources)}
    assert not list(sandbox.base_dir.iterdir())
    for alias, receipt in receipts.items():
        record_property(alias + '_commit', receipt['commit'])
