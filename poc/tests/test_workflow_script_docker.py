"""Run an actual repository script and route its output on a disposable Docker host."""
import base64
import json
import os
from pathlib import Path
from textwrap import dedent
from threading import Barrier
from time import perf_counter_ns
from zipfile import ZipFile

import pytest

from backend.dependencies import get_workflow_engine
from integrations import git_clone_step, repo_workspace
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
    _use_local_origin(tmp_path, monkeypatch, source)
    monkeypatch.setenv('WORKFLOW_TEST_HOST_SECRET', 'host-only-fixture')
    return commit


def _use_local_origin(tmp_path, monkeypatch, source):
    git_run = repo_workspace._run
    def isolated_git(args, env, timeout=180, *, stdin=None):
        return git_run([args[0], '-c', 'protocol.file.allow=always', '-c', 'protocol.https.allow=never',
                        '-c', f'url.{source.as_uri()}.insteadOf=https://github.com/{REPOSITORY}.git',
                        *args[1:]], env, timeout, stdin=stdin)

    monkeypatch.setattr(repo_workspace, '_run', isolated_git)
    monkeypatch.setattr(repo_workspace, '_ROOT', tmp_path / 'workspaces')
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))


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
    final_steps = {row['step_key']: row for row in final.json()['step_runs']}
    assert {key: row['status'] for key, row in final_steps.items()} == {
        'verify': 'COMPLETED', 'checked': 'COMPLETED', 'unchecked': 'SKIPPED',
    }
    assert final_steps['unchecked']['task_run_id'] is None


def _wheel(wheels, version):
    name = f'verify_dep-{version}'
    dist_info = f'{name}.dist-info'
    files = {
        'verify_dep.py': f'VERSION = "{version}"\n',
        f'{dist_info}/METADATA': f'Metadata-Version: 2.1\nName: verify-dep\nVersion: {version}\n',
        f'{dist_info}/WHEEL': 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    record = f'{dist_info}/RECORD'
    files[record] = ''.join(f'{path},,\n' for path in [*files, record])
    with ZipFile(wheels / f'{name}-py3-none-any.whl', 'w') as wheel:
        for path, data in files.items():
            wheel.writestr(path, data)


def test_dependency_cache_restores_installed_package_and_invalidates_on_lock_change(
    docker_image, access_lab, tmp_path, monkeypatch, record_property,
):
    source = tmp_path / 'origin'
    repo_workspace._run(['git', 'init', '--template=', '--initial-branch=main', str(source)],
                        repo_workspace._git_env(source))
    wheels = source / 'wheels'
    wheels.mkdir()
    for version in ('1.0', '2.0'):
        _wheel(wheels, version)
    lockfile = source / 'requirements.txt'
    lockfile.write_text('verify-dep==1.0\n', encoding='utf-8')
    (source / 'verify.py').write_text(dedent('''
        import json
        import os
        import subprocess
        import sys
        import time
        from pathlib import Path

        directory = Path(os.environ["PLATFORM_DEPENDENCIES_DIR"])
        hit = os.environ["PLATFORM_DEPENDENCY_CACHE_HIT"] == "1"
        install_ns = 0
        if hit:
            assert (directory / "verify_dep.py").is_file()
        else:
            assert not directory.exists()
            start = time.perf_counter_ns()
            subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                            "--no-index", "--no-deps", "--no-compile", "--find-links=wheels",
                            "--target", str(directory), "-r", "requirements.txt"], check=True,
                           capture_output=True)
            install_ns = time.perf_counter_ns() - start
        sys.path.insert(0, str(directory))
        import verify_dep
        Path(os.environ["PLATFORM_OUTPUT_FILE"]).write_text(
            json.dumps({"version": verify_dep.VERSION, "cache_hit": hit, "install_ns": install_ns}), encoding="utf-8")
    '''), encoding='utf-8')
    original_commit = _commit(source, 'Add wheel fixtures')
    _use_local_origin(tmp_path, monkeypatch, source)
    monkeypatch.setenv('PLATFORM_REPO_DEPS_CACHE_KEY', base64.b64encode(b'k' * 32).decode('ascii'))

    db, api, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    department = 'atlas_engineering'
    db.save_mcp_connector({'id': 'script-fixture', 'name': 'Script fixture', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access(department, 'script-fixture', ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    raw = {'steps': [{'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent',
        'timeout_seconds': 45, 'params': {
            'workspace': {'connector_id': 'script-fixture', 'repository': REPOSITORY, 'ref': 'main', 'mode': 'read'},
            'script': {'interpreter': 'python', 'path': 'verify.py', 'dependency_cache': {'kind': 'python'}},
        }}]}
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
    sandbox = SandboxManager(str(tmp_path / 'dag-sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    api.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)

    def execute():
        start = perf_counter_ns()
        created = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&force_rerun=true',
                           json={}, headers=auth)
        elapsed = perf_counter_ns() - start
        assert created.status_code == 200, created.text
        response = api.get(f"/api/v1/workflows/executions/{created.json()['id']}", headers=auth)
        assert response.status_code == 200, response.text
        detail = response.json()
        assert detail['status'] == 'COMPLETED', detail
        step, = detail['step_runs']
        workspace = repo_workspace.load_workspace(db, step['task_run_id'])
        assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
        return workspace['commit'], json.loads(step['output_data'])['data'], elapsed

    cold_commit, cold, cold_ns = execute()
    warm_commit, warm, warm_ns = execute()
    assert cold_commit == warm_commit == original_commit
    assert cold['version'] == warm['version'] == '1.0'
    assert not cold['cache_hit'] and cold['install_ns'] > 0
    assert warm['cache_hit'] and warm['install_ns'] == 0

    lockfile.write_text('verify-dep==2.0\n', encoding='utf-8')
    changed_commit = _commit(source, 'Update the dependency lockfile')
    next_commit, refreshed, refreshed_ns = execute()
    assert next_commit == changed_commit != original_commit
    assert refreshed['version'] == '2.0' and not refreshed['cache_hit'] and refreshed['install_ns'] > 0
    caches = list((db.db_path.parent / 'repo_dependency_cache').rglob('*.enc'))
    assert len(caches) == 2
    assert all(b'verify_dep.py' not in cache.read_bytes() for cache in caches)
    for label, measurement in [('cold', (cold, cold_ns)), ('warm', (warm, warm_ns)),
                                ('changed', (refreshed, refreshed_ns))]:
        script, elapsed = measurement
        record_property(f'{label}_install_ms', round(script['install_ns'] / 1_000_000, 2))
        record_property(f'{label}_workflow_ms', round(elapsed / 1_000_000, 2))


def _commit(root, message):
    git(root, 'add', '--all')
    git(root, '-c', 'user.name=Script fixture', '-c', 'user.email=fixture@example.test',
        'commit', '--no-gpg-sign', '-m', message)
    return git(root, 'rev-parse', 'HEAD')


def test_multi_repo_script_uses_saved_commits_after_branch_moves(docker_image, access_lab, tmp_path, monkeypatch):
    origins = {alias: tmp_path / alias for alias in ('app', 'library')}
    for root in origins.values():
        repo_workspace._run(['git', 'init', '--template=', '--initial-branch=main', str(root)],
                            repo_workspace._git_env(root))
    (origins['app'] / 'checks').mkdir()
    (origins['app'] / 'omit.txt').write_text('excluded', encoding='utf-8')
    (origins['app'] / 'checks/verify.py').write_text(dedent('''
        import json
        import os
        from pathlib import Path

        library = Path("/workspace/library")
        assert not (library / ".git").exists()
        assert not Path(".git").exists()
        assert not Path("omit.txt").exists()
        value = (library / "version.txt").read_text(encoding="utf-8")
        Path(os.environ["PLATFORM_OUTPUT_FILE"]).write_text(json.dumps({"library_version": value}), encoding="utf-8")
    '''), encoding='utf-8')
    version = origins['library'] / 'version.txt'
    version.write_text('pinned', encoding='utf-8')
    commits = {alias: _commit(root, 'Initial fixture') for alias, root in origins.items()}

    run_git = git_clone_step._run
    rendezvous = Barrier(2, timeout=12)
    advanced = []
    urls = {alias: f'https://github.com/team/{alias}.git' for alias in origins}
    local = ['-c', 'protocol.file.allow=always', '-c', 'protocol.https.allow=never']
    for alias, root in origins.items():
        local.extend(['-c', f'url.{root.as_uri()}.insteadOf={urls[alias]}'])

    def isolated_git(args, env, timeout=180, *, stdin=None):
        if 'ls-remote' in args and any(url in args for url in urls.values()):
            rendezvous.wait()
        if 'fetch' in args and urls['library'] in args and f"+{commits['library']}:refs/cache/tip" in args:
            version.write_text('latest', encoding='utf-8')
            advanced.append(_commit(origins['library'], 'Move the branch before restoring sources'))
        return run_git([args[0], *local, *args[1:]], env, timeout, stdin=stdin)

    monkeypatch.setattr(git_clone_step, '_run', isolated_git)
    monkeypatch.setenv('PLATFORM_REPO_CACHE_DIR', str(tmp_path / 'cache'))

    db, api, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    agent_id, department, connector = 'atlas_engineering_agent', 'atlas_engineering', 'script-multirepo'
    db.save_mcp_connector({'id': connector, 'name': 'Local source fixture', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': ['team/app', 'team/library']}})
    db.grant_department_mcp_access(department, connector, ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    repositories = [
        {'alias': alias, 'connector_id': connector, 'repository': f'team/{alias}', 'ref': 'main'}
        for alias in origins
    ]
    repositories[0]['sparse_paths'] = ['checks']
    raw = {'steps': [
        {'key': 'checkout', 'type': 'git.clone', 'agent_id': agent_id, 'params': {'repos': repositories}},
        {'key': 'verify', 'type': 'script.run', 'agent_id': agent_id, 'depends_on': ['checkout'],
         'timeout_seconds': 45, 'params': {'checkout_sources': {'step': 'checkout', 'repository': 'app'},
                                         'script': {'interpreter': 'python', 'path': 'checks/verify.py'}}},
    ]}
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
    sandbox = SandboxManager(str(tmp_path / 'dag-sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    api.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)
    created = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', json={}, headers=auth)
    assert created.status_code == 200, created.text
    result = api.get(f"/api/v1/workflows/executions/{created.json()['id']}", headers=auth)
    assert result.status_code == 200, result.text
    detail = result.json()
    assert detail['status'] == 'COMPLETED', detail
    steps = {row['step_key']: row for row in detail['step_runs']}
    receipt = json.loads(steps['checkout']['output_data'])['repositories']
    assert {alias: row['commit'] for alias, row in receipt.items()} == commits
    new_commit, = advanced
    assert new_commit == git(origins['library'], 'rev-parse', 'HEAD') and new_commit != commits['library']
    assert json.loads(steps['verify']['output_data']) == {'exit_code': 0, 'data': {'library_version': 'pinned'}}
    workspace = repo_workspace.load_workspace(db, steps['verify']['task_run_id'])
    assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
