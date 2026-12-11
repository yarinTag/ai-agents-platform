"""Run an actual repository script and route its output on a disposable Docker host."""
import json
import os
from pathlib import Path
from textwrap import dedent

import pytest

from backend.dependencies import get_workflow_engine
from integrations import repo_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_repo_cache import git
from workflows.engine import WorkflowEngine
from workflows.repo_sandbox import require_docker
from workflows.sandbox import SandboxManager


REPOSITORY = 'team/script-fixture'


@pytest.fixture
def docker_image(monkeypatch):
    image = os.getenv('WORKFLOW_SCRIPT_TEST_IMAGE')
    if not image:
        pytest.skip('Requires a disposable POSIX Docker host and a pinned local image.')
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', image)
    require_docker()
    return image


def _fixture_repository(tmp_path, monkeypatch):
    source = tmp_path / 'origin'
    repo_workspace._run(['git', 'init', '--template=', '--initial-branch=main', str(source)],
                        repo_workspace._git_env(source))
    (source / 'verify.py').write_text(dedent('''
        import json
        import os
        import socket
        import sys
        from pathlib import Path

        assert os.getuid() != 0
        assert {name for _, name in socket.if_nameindex()} == {"lo"}
        assert not Path(".git").exists()
        assert "WORKFLOW_TEST_HOST_SECRET" not in os.environ
        try:
            Path("forbidden-write").write_text("unexpected")
        except OSError:
            pass
        else:
            raise AssertionError("repository mount accepted a write")

        output = '[]' if sys.argv[1] == "invalid" else json.dumps(
            {"checked": True, "token": "fixture-output-secret"})
        Path(os.environ["PLATFORM_OUTPUT_FILE"]).write_text(output, encoding="utf-8")
        sys.exit(3)
    '''), encoding='utf-8')
    git(source, 'add', '--', 'verify.py')
    git(source, '-c', 'user.name=Script fixture', '-c', 'user.email=fixture@example.test',
        'commit', '--no-gpg-sign', '-m', 'Add verification fixture')
    commit = git(source, 'rev-parse', 'HEAD')
    git_env = repo_workspace._git_env

    def isolated_git_env(worktree, token=None):
        env = git_env(worktree, token)
        start = int(env['GIT_CONFIG_COUNT'])
        local_only = [('protocol.file.allow', 'always'), ('protocol.https.allow', 'never'),
                      (f'url.{source.as_uri()}.insteadOf', f'https://github.com/{REPOSITORY}.git')]
        for index, (key, value) in enumerate(local_only, start):
            env[f'GIT_CONFIG_KEY_{index}'], env[f'GIT_CONFIG_VALUE_{index}'] = key, value
        env['GIT_CONFIG_COUNT'] = str(start + len(local_only))
        return env

    monkeypatch.setattr(repo_workspace, '_git_env', isolated_git_env)
    monkeypatch.setattr(repo_workspace, '_ROOT', tmp_path / 'workspaces')
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('WORKFLOW_TEST_HOST_SECRET', 'host-only-fixture')
    return commit


@pytest.mark.parametrize('script_mode', ['valid', 'invalid'])
def test_script_runs_in_repository_sandbox_and_routes_by_json(
    docker_image, script_mode, access_lab, tmp_path, monkeypatch,
):
    commit = _fixture_repository(tmp_path, monkeypatch)
    db, api, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    agent_id = 'atlas_engineering_agent'
    department = 'atlas_engineering'
    db.save_mcp_connector({'id': 'script-fixture', 'name': 'Script fixture', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access(department, 'script-fixture', ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    wait_for_decision = {'dag_approval': {'mode': 'CONTINUATION'}}
    raw = {'steps': [
        {'key': 'verify', 'type': 'script.run', 'agent_id': agent_id, 'timeout_seconds': 45,
         'params': {'workspace': {'connector_id': 'script-fixture', 'repository': REPOSITORY,
                                 'ref': 'main', 'mode': 'read'},
                    'script': {'interpreter': 'python', 'path': 'verify.py',
                               'args': [script_mode], 'success_exit_codes': [3]}}},
        {'key': 'checked', 'agent_id': agent_id, 'params': wait_for_decision},
        {'key': 'unchecked', 'agent_id': agent_id, 'params': wait_for_decision},
    ], 'flow': [
        {'from': 'verify', 'to': 'checked', 'condition': 'outputs.verify.exit_code == 3 and outputs.verify.data.checked'},
        {'from': 'verify', 'to': 'unchecked', 'condition': 'outputs.verify.data.checked == false'},
    ]}
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
    sandbox = SandboxManager(str(tmp_path / 'dag-sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    api.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)
    created = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', json={}, headers=auth)
    assert created.status_code == 200, created.text
    execution_id = created.json()['id']
    path = f'/api/v1/workflows/executions/{execution_id}'
    observed = api.get(path, headers=auth)
    assert observed.status_code == 200, observed.text
    result = observed.json()
    steps = {step['step_key']: step for step in result['step_runs']}
    verify = steps['verify']
    workspace = repo_workspace.load_workspace(db, verify['task_run_id'])
    assert workspace['image'] == docker_image and workspace['commit'] == commit
    assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
    if script_mode == 'invalid':
        assert result['status'] == verify['status'] == 'FAILED'
        assert 'successful script result' in verify['error_message']
        assert not {'checked', 'unchecked'}.intersection(steps)
        return

    assert verify['status'] == 'COMPLETED', result
    assert json.loads(verify['output_data']) == {'exit_code': 3, 'data': {'checked': True, 'token': '[REDACTED]'}}
    assert steps['unchecked']['status'] == 'SKIPPED' and steps['unchecked']['task_run_id'] is None
    assert result['status'] == 'WAITING_APPROVAL'
    approval_path = '/api/v1/workflows/dag-approvals'
    scope = {'department_id': department, 'execution_id': execution_id}
    response = api.get(approval_path, params=scope, headers=auth)
    assert response.status_code == 200, response.text
    pending, = [item for item in response.json()['items'] if item['status'] == 'PENDING']
    assert pending['step_key'] == 'checked'
    decision = api.post(f"{approval_path}/{pending['id']}/decision", params=scope, headers=auth,
                        json={'approve': True})
    assert decision.status_code == 200, decision.text
    completed = engine.execute_workflow(workflow.id, dag_approval_id=pending['id'])
    assert completed.status == 'COMPLETED', completed.error_message
    final = api.get(path, headers=auth)
    assert final.status_code == 200, final.text
    assert {row['step_key']: row['status'] for row in final.json()['step_runs']} == {
        'verify': 'COMPLETED', 'checked': 'COMPLETED', 'unchecked': 'SKIPPED',
    }
