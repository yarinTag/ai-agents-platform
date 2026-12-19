"""Run an actual repository script and route its output on a disposable Docker host."""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
import os
from pathlib import Path
from textwrap import dedent
from threading import Barrier
from time import monotonic, sleep

import pytest

from backend.dependencies import get_workflow_engine
from integrations import git_clone_step, repo_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_github_app_auth import github_parallel_app, signing_key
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
    # The governed script has its own Docker container; the execution's
    # tracking directory must never probe or start an extra idle container.
    assert sandbox._docker_available is None
    assert not Path(result['sandbox_path']).exists()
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


def _commit(root, message):
    git(root, 'add', '--all')
    git(root, '-c', 'user.name=Script fixture', '-c', 'user.email=fixture@example.test',
        'commit', '--no-gpg-sign', '-m', message)
    return git(root, 'rev-parse', 'HEAD')


def _retry_origin(tmp_path):
    root = tmp_path / 'retry-origin'
    repo_workspace._run(['git', 'init', '--template=', '--initial-branch=main', str(root)],
                        repo_workspace._git_env(root))
    (root / 'version.txt').write_text('original', encoding='utf-8')
    (root / 'verify.py').write_text(dedent('''
        import json
        import os
        import sys
        from pathlib import Path

        mode, = sys.argv[1:]
        attempt = int(os.environ["PLATFORM_STEP_ATTEMPT"])
        output = Path(os.environ["PLATFORM_OUTPUT_FILE"])
        if mode == "invalid":
            output.write_text("[]", encoding="utf-8")
            sys.exit(7)
        output.write_text(json.dumps({"attempt": attempt, "version": Path("version.txt").read_text()}), encoding="utf-8")
        sys.exit(7 if mode == "fail" or mode == "retry" and attempt == 1 else 0)
    '''), encoding='utf-8')
    return root, _commit(root, 'Pinned retry fixture')


def _retry_workflow(access_lab, tmp_path, raw):
    db, api, actors = access_lab
    department = 'atlas_engineering'
    actor = actors['atlas', 'ORG_ADMIN']
    db.save_mcp_connector({'id': 'script-fixture', 'name': 'Script retry', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access(department, 'script-fixture', ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
    sandbox = SandboxManager(str(tmp_path / 'retry-sandbox'))
    sandbox._docker_available = False
    api.app.dependency_overrides[get_workflow_engine] = lambda: WorkflowEngine(db, sandbox_manager=sandbox)
    auth = headers(actor, department=department)
    response = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false', json={}, headers=auth)
    assert response.status_code == 200, response.text
    detail = api.get(f"/api/v1/workflows/executions/{response.json()['id']}", headers=auth)
    assert detail.status_code == 200, detail.text
    return db, workflow, detail.json()


def _script_step(key, mode, *, source=None, depends_on=(), **options):
    params = {'script': {'interpreter': 'python', 'path': 'verify.py', 'args': [mode]}}
    if source:
        params['checkout_sources'] = {'step': source, 'repository': 'app'}
    else:
        params['workspace'] = {'connector_id': 'script-fixture', 'repository': REPOSITORY, 'ref': 'main', 'mode': 'read'}
    return {'key': key, 'type': 'script.run', 'agent_id': 'atlas_engineering_agent', 'params': params,
            'depends_on': list(depends_on), 'timeout_seconds': 45, **options}


@pytest.mark.parametrize('source_mode', ['workspace', 'checkout'])
def test_retry_script_keeps_original_source_and_evaluation_lineage(docker_image, access_lab, tmp_path, monkeypatch, source_mode):
    from storage.workflow_online_evaluations import candidates
    from workflows.evaluator import evidence

    root, original = _retry_origin(tmp_path)
    _use_local_origin(tmp_path, monkeypatch, root)
    local_git = repo_workspace._run
    advanced = []
    pinned_fetches = []

    def tracked_git(args, env, timeout=180, *, stdin=None):
        if 'fetch' in args and f'+{original}:refs/cache/tip' in args:
            pinned_fetches.append(original)
            if len(pinned_fetches) == (2 if source_mode == 'checkout' else 1):
                (root / 'version.txt').write_text('advanced', encoding='utf-8')
                advanced.append(_commit(root, 'Move branch before retry'))
        return local_git(args, env, timeout, stdin=stdin)

    monkeypatch.setattr(repo_workspace, '_run', tracked_git)
    monkeypatch.setattr(git_clone_step, '_run', tracked_git)
    steps = []
    if source_mode == 'checkout':
        steps.append({'key': 'checkout', 'type': 'git.clone', 'agent_id': 'atlas_engineering_agent',
                      'params': {'repos': [{'alias': 'app', 'connector_id': 'script-fixture',
                                            'repository': REPOSITORY, 'ref': 'main'}]}})
        steps.append(_script_step('verify', 'retry', source='checkout', depends_on=['checkout'], max_retries=1))
    else:
        steps.append(_script_step('verify', 'retry', max_retries=1))
    raw = {'steps': steps, 'settings': {'online_evaluation': {'output_steps': ['verify'],
           'criteria': [{'id': 'quality', 'instruction': 'Inspect the bounded result.', 'weight': 1}]}}}
    db, workflow, detail = _retry_workflow(access_lab, tmp_path, raw)
    assert detail['status'] == 'COMPLETED', detail
    attempts = [step for step in detail['step_runs'] if step['step_key'] == 'verify']
    assert [(step['attempt'], step['status']) for step in attempts] == [(1, 'FAILED'), (2, 'COMPLETED')]
    assert len({step['task_run_id'] for step in attempts}) == 2
    assert json.loads(attempts[1]['output_data']) == {'exit_code': 0, 'data': {'attempt': 2, 'version': 'original'}}
    assert len(advanced) == 1 and advanced[0] != original and git(root, 'rev-parse', 'HEAD') == advanced[0]
    exits = []
    for step in attempts:
        workspace = repo_workspace.load_workspace(db, step['task_run_id'])
        assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
        if source_mode == 'workspace':
            assert workspace['commit'] == original
        event, = [event for event in step['events'] if event['type'] == 'script_exit']
        exits.append(event)
    assert [event['exit_code'] for event in exits] == [7, 0]
    assert len({(event['source_sha256'], event['image_sha256']) for event in exits}) == 1
    pinned, = candidates(db, 'atlas', workflow.id, workflow.revision)
    _, prompt, _ = evidence(db, pinned)
    assert json.loads(json.loads(prompt)['untrusted_outputs']['verify'])['data']['version'] == 'original'
    with db._get_connection() as connection:
        connection.execute("UPDATE task_runs SET events='[]' WHERE run_id=?", (attempts[0]['task_run_id'],))
    with pytest.raises(ValueError, match='exact retry evidence'):
        evidence(db, pinned)


@pytest.mark.parametrize('mode', ['fail', 'invalid'])
def test_script_allow_failure_requires_confirmed_exit_and_release(docker_image, access_lab, tmp_path, monkeypatch, mode):
    root, _ = _retry_origin(tmp_path)
    _use_local_origin(tmp_path, monkeypatch, root)
    raw = {'steps': [
        _script_step('verify', mode, max_retries=1, allow_failure=True),
        _script_step('independent', 'pass'),
        _script_step('dependent', 'pass', depends_on=['verify']),
        _script_step('continue', 'pass', depends_on=['independent']),
    ]}
    db, _, detail = _retry_workflow(access_lab, tmp_path, raw)
    attempts = [row for row in detail['step_runs'] if row['step_key'] == 'verify']
    assert all(row['status'] == 'FAILED' for row in attempts)
    if mode == 'fail':
        assert [row['attempt'] for row in attempts] == [1, 2]
        assert detail['status'] == 'COMPLETED', detail
        states = {row['step_key']: row['status'] for row in detail['step_runs']}
        assert states['dependent'] == 'SKIPPED' and states['continue'] == 'COMPLETED'
    else:
        assert [row['attempt'] for row in attempts] == [1]
        assert detail['status'] == 'FAILED', detail
        assert not any(event['type'] == 'script_exit' for event in attempts[0]['events'])
    for row in attempts:
        workspace = repo_workspace.load_workspace(db, row['task_run_id'])
        assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()


def test_script_retry_rechecks_revoked_source_grant(docker_image, access_lab, tmp_path, monkeypatch):
    root, _ = _retry_origin(tmp_path)
    _use_local_origin(tmp_path, monkeypatch, root)
    raw = {'steps': [_script_step('verify', 'fail', max_retries=1, retry_backoff_seconds=5)]}
    db = access_lab[0]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_retry_workflow, access_lab, tmp_path, raw)
        deadline = monotonic() + 45
        while monotonic() < deadline and not future.done():
            with db._get_connection() as connection:
                failed = connection.execute("SELECT 1 FROM workflow_step_runs WHERE step_key='verify' AND status='FAILED'").fetchone()
            if failed:
                break
            sleep(0.05)
        else:
            pytest.fail('The first script exit was not observed during the retry interval.')
        db.revoke_department_mcp_access('atlas_engineering', 'script-fixture')
        _, _, detail = future.result(timeout=45)
    assert detail['status'] == 'FAILED', detail
    attempt, = detail['step_runs']
    assert attempt['attempt'] == 1 and attempt['status'] == 'FAILED'
    assert repo_workspace.load_workspace(db, attempt['task_run_id'])['state'] == 'RELEASED'


def test_multi_repo_script_uses_saved_commits_after_branch_moves(
    docker_image, access_lab, tmp_path, monkeypatch, github_parallel_app,
):
    tokens, issued = github_parallel_app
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
        network_tokens = [token for url, token in tokens.items() if url in args]
        values = [env[f'GIT_CONFIG_VALUE_{index}'] for index in range(int(env['GIT_CONFIG_COUNT']))
                  if env[f'GIT_CONFIG_KEY_{index}'] == 'http.https://github.com/.extraHeader']
        assert values == ['Authorization: Basic ' + base64.b64encode(f'x-access-token:{token}'.encode()).decode()
                          for token in network_tokens]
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
        'configuration': {'github_auth_mode': 'app', 'allowed_repos': ['team/app', 'team/library']}})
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
    assert all(token not in result.text for token in tokens.values())
    assert sorted(issued, key=lambda entry: entry[0]) == [(901, {'contents': 'read'})] * 2 + [(902, {'contents': 'read'})] * 2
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
