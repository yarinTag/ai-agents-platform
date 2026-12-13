"""Install locked npm dependencies in a networkless repository sandbox and restore them."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import sys
from pathlib import Path
from statistics import median
from textwrap import dedent
from time import perf_counter_ns
from urllib.parse import urlsplit

import httpx
import pytest

from backend.dependencies import get_workflow_engine
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_repo_cache import git
from poc.tests.test_workflow_script_docker import REPOSITORY, _benchmark_phases, _commit, _use_local_origin
from workflows.engine import WorkflowEngine
from workflows import repo_sandbox
from workflows.repo_sandbox import require_docker
from workflows.sandbox import SandboxManager
from workflows.script_dependencies import DependencyCache

MANIFESTS = Path(__file__).resolve().parents[1] / 'dashboard'


@pytest.fixture
def npm_image(monkeypatch):
    image = os.getenv('WORKFLOW_NPM_TEST_IMAGE')
    if not image:
        pytest.skip('Requires a disposable Docker host and a pinned Node/Python image.')
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', image)
    require_docker()


def _vendor_packages(directory, names):
    packages = json.loads((MANIFESTS / 'package-lock.json').read_text(encoding='utf-8'))['packages']
    return _vendor_selected(directory, {name: packages[f'node_modules/{name}'] for name in names})


def _vendor_selected(directory, packages):
    vendor = directory / 'vendor'
    vendor.mkdir()
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        def download(item):
            name, package = item
            url = urlsplit(package['resolved'])
            assert (url.scheme, url.netloc, url.query, url.fragment) == ('https', 'registry.npmjs.org', '', '')
            response = client.get(package['resolved'])
            response.raise_for_status()
            digest = base64.b64encode(hashlib.sha512(response.content).digest()).decode('ascii')
            assert package['integrity'] == 'sha512-' + digest
            archive = hashlib.sha256(name.encode()).hexdigest() + '.tgz'
            (vendor / archive).write_bytes(response.content)
            return name, {**package, 'resolved': f'file:vendor/{archive}'}

        with ThreadPoolExecutor(max_workers=8) as workers:
            return dict(workers.map(download, packages.items()))


def _stage_dashboard(directory):
    lock = json.loads((MANIFESTS / 'package-lock.json').read_text(encoding='utf-8'))
    selected = {name: package for name, package in lock['packages'].items() if name
                and 'linux' in package.get('os', ['linux']) and 'x64' in package.get('cpu', ['x64'])}
    lock['packages'].update(_vendor_selected(directory, selected))
    (directory / 'package.json').write_bytes((MANIFESTS / 'package.json').read_bytes())
    (directory / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')


def _write_manifest(directory, packages):
    root = {'name': 'npm-cache-fixture', 'version': '1.0.0',
            'dependencies': {name: entry['version'] for name, entry in packages.items()}}
    (directory / 'package.json').write_text(json.dumps(root), encoding='utf-8')
    lock = {'name': root['name'], 'version': root['version'], 'lockfileVersion': 3,
            'packages': {'': root, **{f'node_modules/{name}': entry for name, entry in packages.items()}}}
    (directory / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')


@pytest.mark.parametrize('dependency_set', ['small', 'dashboard'])
def test_npm_cache_restores_locked_node_modules_in_docker(
    npm_image, access_lab, tmp_path, monkeypatch, record_property, dependency_set,
):
    source = tmp_path / 'origin'
    git(tmp_path, 'init', '--template=', '--initial-branch=main', str(source))
    if dependency_set == 'dashboard':
        _stage_dashboard(source)
    else:
        packages = _vendor_packages(source, ('react', 'react-dom', 'scheduler', 'dayjs', 'react-is'))
        _write_manifest(source, {name: entry for name, entry in packages.items() if name != 'react-is'})
    (source / 'verify.sh').write_text(dedent('''\
        set -eu
        node=/usr/local/bin/node
        export PLATFORM_DEPENDENCIES_DIR="${PLATFORM_DEPENDENCIES_DIR:-/tmp/platform-dependencies/node_modules}"
        export NODE_PATH="${NODE_PATH:-$PLATFORM_DEPENDENCIES_DIR}"
        prefix="${PLATFORM_DEPENDENCIES_DIR%/node_modules}"
        test "$NODE_PATH" = "$PLATFORM_DEPENDENCIES_DIR"
        if [ "${PLATFORM_DEPENDENCY_CACHE_HIT:-0}" = 0 ]; then
            test ! -e "$NODE_PATH"
            mkdir -p "$prefix"
            cp package.json package-lock.json "$prefix/"
            ln -s "$PWD/vendor" "$prefix/vendor"
            "$node" /usr/local/lib/node_modules/npm/bin/npm-cli.js ci --prefix "$prefix" \
                --offline --ignore-scripts --no-audit --no-fund
        fi
        "$node" ./verify.cjs "$1"
    '''), encoding='utf-8')
    (source / 'verify.cjs').write_text(dedent('''\
        const assert = require('node:assert/strict');
        const {lstatSync, writeFileSync} = require('node:fs');
        const modules = process.env.NODE_PATH;
        const {dependencies} = require('./package.json');
        for (const name of Object.keys(dependencies)) {
            assert.ok(require.resolve(name).startsWith(modules + '/'));
        }
        if (process.argv[2] === 'dashboard') {
            assert.equal(process.platform, 'linux');
            assert.equal(process.arch, 'x64');
            assert.ok(lstatSync(modules + '/.bin/vite').isSymbolicLink());
            assert.ok(require.resolve('@rolldown/binding-linux-x64-gnu').startsWith(modules + '/'));
        }
        const {createElement} = require('react');
        const {renderToStaticMarkup} = require('react-dom/server');
        const date = require('dayjs')('2026-01-01').format('YYYY-MM-DD');
        const rendered = renderToStaticMarkup(createElement('time', null, date));
        writeFileSync(process.env.PLATFORM_OUTPUT_FILE, JSON.stringify({
            cache_hit: process.env.PLATFORM_DEPENDENCY_CACHE_HIT === '1',
            rendered,
            updated_manifest: !!dependencies['react-is'],
        }));
    '''), encoding='utf-8')
    _commit(source, 'Install dashboard dependencies from local tarballs')
    _use_local_origin(tmp_path, monkeypatch, source)
    monkeypatch.setenv('PLATFORM_REPO_DEPS_CACHE_KEY', base64.b64encode(b'n' * 32).decode())

    db, client, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    department = 'atlas_engineering'
    connector = 'npm-cache-fixture'
    db.save_mcp_connector({'id': connector, 'name': 'npm fixture', 'organization_id': actor.organization_id,
        'provider': 'github', 'status': 'CONNECTED',
        'configuration': {'token': 'unused-local-fixture', 'allowed_repos': [REPOSITORY]}})
    db.grant_department_mcp_access(department, connector, ['clone_repository', 'run_repository_script'],
                                  organization_id=actor.organization_id)
    script = {'interpreter': 'bash', 'path': 'verify.sh', 'args': [dependency_set]}
    definition = {'steps': [
        {'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent', 'timeout_seconds': 120,
         'params': {'workspace': {'connector_id': connector, 'repository': REPOSITORY, 'ref': 'main', 'mode': 'read'},
                    'script': script}},
    ]}
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    client.app.dependency_overrides[get_workflow_engine] = lambda: engine
    auth = headers(actor, department=department)
    phases = _benchmark_phases(monkeypatch)
    pipe_sizes = []
    if dependency_set == 'dashboard' and sys.platform.startswith('linux'):
        import fcntl

        grow_input_pipe = repo_sandbox._grow_input_pipe

        def record_pipe_size(fd):
            before = fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ)
            grow_input_pipe(fd)
            pipe_sizes.append((before, fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ)))

        monkeypatch.setattr(repo_sandbox, '_grow_input_pipe', record_pipe_size)

    def run(label, *, cache_hit, updated_manifest):
        phases.clear()
        pipe_sizes.clear()
        start = perf_counter_ns()
        response = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&force_rerun=true',
                               headers=auth, json={})
        elapsed = perf_counter_ns() - start
        record_property(f'{label}_workflow_ms', round(elapsed / 1_000_000, 2))
        assert response.status_code == 200, response.text
        result = client.get(f"/api/v1/workflows/executions/{response.json()['id']}", headers=auth).json()
        step, = result['step_runs']
        assert result['status'] == 'COMPLETED', step
        assert json.loads(step['output_data'])['data'] == {
            'cache_hit': cache_hit, 'rendered': '<time>2026-01-01</time>', 'updated_manifest': updated_manifest,
        }
        container_ns = phases.pop('container_start')
        checkout_ns = phases.pop('workspace_open') - container_ns
        for phase, duration in {**phases, 'checkout_and_policy': checkout_ns, 'container_start': container_ns}.items():
            record_property(f'{label}_{phase}_ms', round(duration / 1_000_000, 2))
        if pipe_sizes:
            (original_pipe, loaded_pipe), = pipe_sizes
            record_property(f'{label}_original_pipe_bytes', original_pipe)
            record_property(f'{label}_loaded_pipe_bytes', loaded_pipe)

        return elapsed

    baseline = [run(f'uncached_{index}', cache_hit=False, updated_manifest=False) for index in range(1, 4)]
    script['dependency_cache'] = {'kind': 'npm'}
    workflow = db.update_workflow(workflow.id, definition_json=json.dumps(definition), expected_revision=workflow.revision)
    run('cold', cache_hit=False, updated_manifest=False)
    warm = []
    default_pipe = []
    for index in range(1, 4):
        profiles = ['warm', 'default_pipe'] if dependency_set == 'dashboard' else ['warm']
        for label in profiles if index % 2 else reversed(profiles):
            with monkeypatch.context() as patch:
                if label == 'default_pipe':
                    patch.setattr(repo_sandbox, '_grow_input_pipe', lambda fd: None)
                elapsed = run(f'{label}_{index}', cache_hit=True, updated_manifest=False)
                (warm if label == 'warm' else default_pipe).append(elapsed)
    record_property('median_reduction_vs_uncached_pct', round(100 * (1 - median(warm) / median(baseline)), 2))
    if dependency_set == 'dashboard':
        record_property('median_reduction_vs_default_pipe_pct', round(100 * (1 - median(warm) / median(default_pipe)), 2))
        entry, = (db.db_path.parent / 'repo_dependency_cache').rglob('*.enc')
        record_property('encrypted_archive_bytes', entry.stat().st_size)
        return

    restore = DependencyCache.restore

    def restore_invalid_tar(cache):
        assert cache.save(b'authenticated entry with invalid tar contents')
        return restore(cache)

    with monkeypatch.context() as patch:
        patch.setattr(DependencyCache, 'restore', restore_invalid_tar)
        run('invalid_archive', cache_hit=False, updated_manifest=False)
    run('repaired_archive', cache_hit=True, updated_manifest=False)
    _write_manifest(source, packages)
    _commit(source, 'Add a dependency to the pinned package lock')
    run('changed', cache_hit=False, updated_manifest=True)
    assert len(list((db.db_path.parent / 'repo_dependency_cache').rglob('*.enc'))) == 2
