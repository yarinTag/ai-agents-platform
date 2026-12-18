"""Run an actual repository script and route its output on a disposable Docker host."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import base64
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
from statistics import median
from textwrap import dedent
from threading import Barrier
from time import monotonic, perf_counter_ns, sleep
import tomllib
from zipfile import ZipFile

import httpx
import pytest

from backend.dependencies import get_workflow_engine
from integrations import git_clone_step, repo_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_github_app_auth import github_parallel_app, signing_key
from poc.tests.test_repo_cache import git
from workflows import repo_sandbox, script_dependencies, script_runner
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


def _locked_dependency_wheels(directory):
    names = set('anyio certifi charset-normalizer h11 httpcore httpx idna markdown-it-py mdurl '
                'pygments requests rich sniffio typing-extensions urllib3'.split())
    lockfile = Path(__file__).resolve().parents[2] / 'uv.lock'
    packages = tomllib.loads(lockfile.read_text(encoding='utf-8'))['package']
    requirements = {}
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
        for package in packages:
            name = package['name']
            if name not in names:
                continue
            wheel, = (item for item in package['wheels'] if item['url'].endswith('-none-any.whl'))
            assert wheel['url'].startswith('https://files.pythonhosted.org/packages/')
            response = client.get(wheel['url'])
            response.raise_for_status()
            digest = hashlib.sha256(response.content).hexdigest()
            assert (len(response.content), f'sha256:{digest}') == (wheel['size'], wheel['hash'])
            (directory / wheel['url'].rsplit('/', 1)[1]).write_bytes(response.content)
            requirements[name] = f"{name}=={package['version']} --hash={wheel['hash']}\n"
    assert requirements.keys() == names
    return ''.join(requirements[name] for name in sorted(names))


def _benchmark_phases(monkeypatch):
    elapsed = defaultdict(int)

    def measure(module, name, phase):
        original = getattr(module, name)

        @wraps(original)
        def timed(*args, **kwargs):
            start = perf_counter_ns()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed[phase] += perf_counter_ns() - start

        monkeypatch.setattr(module, name, timed)

    measure(script_runner, 'open_workspace', 'workspace_open')
    measure(repo_sandbox, 'start_container', 'container_start')
    measure(script_dependencies, 'prepare_dependencies', 'cache_prepare')
    measure(script_dependencies, 'collect_dependencies', 'cache_export')
    measure(script_runner, 'close_workspace', 'workspace_close')
    measure(script_dependencies, 'save_dependencies', 'cache_publish')
    capture = script_runner.capture_container_output

    @wraps(capture)
    def measure_script(*args, **kwargs):
        start = perf_counter_ns()

        def input_complete():
            elapsed['archive_input_complete'] = perf_counter_ns() - start

        try:
            return capture(*args, **kwargs, on_input_complete=input_complete)
        finally:
            elapsed['script'] += perf_counter_ns() - start

    monkeypatch.setattr(script_runner, 'capture_container_output', measure_script)
    return elapsed


def test_dependency_cache_restores_installed_package_and_invalidates_on_lock_change(
    docker_image, access_lab, tmp_path, monkeypatch, record_property, caplog,
):
    caplog.set_level('INFO', logger='workflows.script_dependencies')
    source = tmp_path / 'origin'
    repo_workspace._run(['git', 'init', '--template=', '--initial-branch=main', str(source)],
                        repo_workspace._git_env(source))
    wheels = source / 'wheels'
    wheels.mkdir()
    for version in ('1.0', '2.0'):
        _wheel(wheels, version)
    requirements = _locked_dependency_wheels(wheels)
    lockfile = source / 'requirements.txt'

    def lock_version(version):
        digest = hashlib.sha256((wheels / f'verify_dep-{version}-py3-none-any.whl').read_bytes()).hexdigest()
        lockfile.write_text(requirements + f'verify-dep=={version} --hash=sha256:{digest}\n', encoding='utf-8')

    lock_version('1.0')
    (source / 'verify.py').write_text(dedent('''
        import json
        import os
        import subprocess
        import sys
        import time
        from pathlib import Path

        directory = Path(os.environ.get("PLATFORM_DEPENDENCIES_DIR", "/tmp/platform-dependencies/.venv"))
        result = Path(os.environ["PLATFORM_OUTPUT_FILE"])
        hit = os.environ.get("PLATFORM_DEPENDENCY_CACHE_HIT") == "1"
        install_ns = 0
        python_version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        packages = directory / "lib" / python_version / "site-packages"

        def run_command(stage, command):
            try:
                return subprocess.check_output(command, stderr=subprocess.STDOUT, text=True)
            except (OSError, subprocess.CalledProcessError) as error:
                detail = error.output if isinstance(error, subprocess.CalledProcessError) else str(error)
                result.write_text(json.dumps({"failure_stage": stage, "detail": detail[-800:]}), encoding="utf-8")
                raise SystemExit(0) from None

        if hit:
            assert packages.is_dir() and not (directory / "warm-marker").exists()
        else:
            assert not directory.exists()
            start = time.perf_counter_ns()
            run_command("venv", [sys.executable, "-m", "venv", "--copies", "--without-pip", str(directory)])
            run_command("pip", [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                                "--no-index", "--require-hashes", "--no-compile", "--find-links=wheels",
                                "--target", str(packages), "-r", "requirements.txt"])
            install_ns = time.perf_counter_ns() - start
        version = run_command("imports", [str(directory / "bin/python"), "-I", "-B", "-c", """
        import sys
        from pathlib import Path
        assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()
        import httpx, requests, verify_dep
        from rich.markdown import Markdown
        assert httpx.URL('https://example.test').host == 'example.test'
        assert requests.Request('GET', 'https://example.test').prepare().method == 'GET'
        assert Markdown('# Dependency check')
        print(verify_dep.VERSION)
        """, str(directory)]).strip()
        if hit:
            (directory / "warm-marker").write_text("script-local change", encoding="utf-8")
        result.write_text(
            json.dumps({"version": version, "cache_hit": hit, "install_ns": install_ns}), encoding="utf-8")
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
    script = {'interpreter': 'python', 'path': 'verify.py'}
    raw = {'steps': [{'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent',
        'timeout_seconds': 45, 'params': {
            'workspace': {'connector_id': 'script-fixture', 'repository': REPOSITORY, 'ref': 'main', 'mode': 'read'},
            'script': script,
        }}]}
    workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
    sandbox = SandboxManager(str(tmp_path / 'dag-sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    api.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)
    phases = _benchmark_phases(monkeypatch)

    def execute(label):
        phases.clear()
        start = perf_counter_ns()
        created = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&force_rerun=true',
                           json={}, headers=auth)
        elapsed = perf_counter_ns() - start
        assert created.status_code == 200, created.text
        response = api.get(f"/api/v1/workflows/executions/{created.json()['id']}", headers=auth)
        assert response.status_code == 200, response.text
        detail = response.json()
        step, = detail['step_runs']
        assert detail['status'] == 'COMPLETED', step
        workspace = repo_workspace.load_workspace(db, step['task_run_id'])
        assert workspace['state'] == 'RELEASED' and not Path(workspace['root']).exists()
        data = json.loads(step['output_data'])['data']
        assert 'failure_stage' not in data, data
        container_ns = phases.pop('container_start')
        checkout_ns = phases.pop('workspace_open') - container_ns
        stages = {**phases, 'checkout_and_policy': checkout_ns, 'container_start': container_ns}
        for phase, duration in stages.items():
            record_property(f'{label}_{phase}_ms', round(duration / 1_000_000, 2))
        record_property(f'{label}_install_ms', round(data['install_ns'] / 1_000_000, 2))
        record_property(f'{label}_workflow_ms', round(elapsed / 1_000_000, 2))
        return workspace['commit'], data, elapsed

    cache_root = db.db_path.parent / 'repo_dependency_cache'
    baseline_times = []
    for index in range(1, 4):
        commit, uncached, total = execute(f'uncached_{index}')
        assert commit == original_commit and uncached['version'] == '1.0'
        assert not uncached['cache_hit'] and uncached['install_ns'] > 0
        baseline_times.append(total)
    assert not cache_root.exists()

    script['dependency_cache'] = {'kind': 'python'}
    workflow = db.update_workflow(workflow.id, definition_json=json.dumps(raw), expected_revision=workflow.revision)
    cold_times, warm_times = [], []
    for index in range(1, 4):
        cold_commit, cold, cold_ns = execute(f'cold_{index}')
        assert cold_commit == original_commit and cold['version'] == '1.0'
        assert not cold['cache_hit'] and cold['install_ns'] > 0
        entries = list(cache_root.rglob('*.enc'))
        assert len(entries) == 1, {'cold_workflow_ms': cold_ns / 1_000_000, 'cache_events': caplog.messages}
        cache_file, = entries
        with cache_file.open('rb') as encrypted:
            ciphertext = hashlib.file_digest(encrypted, 'sha256').hexdigest()
        warm_commit, warm, warm_ns = execute(f'warm_{index}')
        assert warm_commit == original_commit and warm['version'] == '1.0'
        assert warm['cache_hit'] and warm['install_ns'] == 0
        with cache_file.open('rb') as encrypted:
            assert hashlib.file_digest(encrypted, 'sha256').hexdigest() == ciphertext
        cold_times.append(cold_ns)
        warm_times.append(warm_ns)
        assert 'cache_export' not in phases and 'cache_publish' not in phases
        if index < 3:
            cache_file.unlink()
    record_property('median_workflow_reduction_pct', round(100 * (1 - median(warm_times) / median(cold_times)), 2))
    record_property('median_reduction_vs_uncached_pct', round(100 * (1 - median(warm_times) / median(baseline_times)), 2))

    lock_version('2.0')
    changed_commit = _commit(source, 'Update the dependency lockfile')
    next_commit, refreshed, _ = execute('changed')
    assert next_commit == changed_commit != original_commit
    assert refreshed['version'] == '2.0' and not refreshed['cache_hit'] and refreshed['install_ns'] > 0
    caches = list(cache_root.rglob('*.enc'))
    assert len(caches) == 2
    assert all(b'verify_dep.py' not in cache.read_bytes() for cache in caches)

    restore = script_dependencies.DependencyCache.restore

    def change_lock(cache):
        mounted, = (tmp_path / 'workspaces').glob('ws_*/repo/requirements.txt')
        mounted.write_text('changed after host hashing\n', encoding='utf-8')
        return restore(cache)

    monkeypatch.setattr(script_dependencies.DependencyCache, 'restore', change_lock)
    raced = api.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&force_rerun=true', json={}, headers=auth)
    assert raced.status_code == 200 and raced.json()['status'] == 'FAILED', raced.text
    assert not any((tmp_path / 'workspaces').iterdir())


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
