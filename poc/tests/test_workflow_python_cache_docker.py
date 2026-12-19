"""Measure installed Python dependency reuse in the disposable repository sandbox."""
from collections import defaultdict
from functools import wraps
import base64
import hashlib
import json
from pathlib import Path
from statistics import median
from textwrap import dedent
from time import perf_counter_ns
import tomllib
from zipfile import ZipFile

import httpx

from backend.dependencies import get_workflow_engine
from integrations import repo_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_workflow_script_docker import REPOSITORY, _commit, _use_local_origin, docker_image
from workflows import repo_sandbox, script_dependencies, script_runner
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager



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
