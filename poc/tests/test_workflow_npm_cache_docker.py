"""Install locked npm dependencies in a networkless repository sandbox and restore them."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
import json
import os
import re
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
from poc.tests.test_workflow_script_docker import REPOSITORY, _commit, _use_local_origin
from poc.tests.test_workflow_python_cache_docker import _benchmark_phases
from workflows.engine import WorkflowEngine
from workflows import script_dependencies, script_runner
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
    transport = httpx.HTTPTransport(retries=2, trust_env=False)
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False, transport=transport) as client:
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


def _stage_native(directory):
    lock = json.loads(Path(__file__).with_name('npm_native_cache_lock.json').read_text(encoding='utf-8'))
    selected = {name: package for name, package in lock['packages'].items() if name}
    lock['packages'].update(_vendor_selected(directory, selected))
    (directory / 'package.json').write_text(json.dumps(lock['packages']['']), encoding='utf-8')
    (directory / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')


def _write_manifest(directory, packages):
    root = {'name': 'npm-cache-fixture', 'version': '1.0.0',
            'dependencies': {name: entry['version'] for name, entry in packages.items()}}
    (directory / 'package.json').write_text(json.dumps(root), encoding='utf-8')
    lock = {'name': root['name'], 'version': root['version'], 'lockfileVersion': 3,
            'packages': {'': root, **{f'node_modules/{name}': entry for name, entry in packages.items()}}}
    (directory / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')


@pytest.mark.parametrize('dependency_set', ['small', 'dashboard', 'native'])
def test_npm_cache_restores_locked_node_modules_in_docker(
    npm_image, access_lab, tmp_path, monkeypatch, record_property, dependency_set,
):
    source = tmp_path / 'origin'
    git(tmp_path, 'init', '--template=', '--initial-branch=main', str(source))
    if dependency_set == 'dashboard':
        _stage_dashboard(source)
    elif dependency_set == 'native':
        _stage_native(source)
    else:
        packages = _vendor_packages(source, ('react', 'react-dom', 'scheduler', 'dayjs', 'react-is'))
        _write_manifest(source, {name: entry for name, entry in packages.items() if name != 'react-is'})
    (source / 'verify.sh').write_text(dedent('''\
        set -eu
        node=/usr/local/bin/node
        if [ "$1" = native ]; then
            diagnostic=/tmp/native-cache-build.log
            record_native_failure() {
                status=$?
                if [ "$status" -ne 0 ]; then
                    trap - EXIT
                    "$node" -e 'const fs = require("node:fs");
                        const log = fs.readFileSync(process.argv[1], "utf8");
                        fs.writeFileSync(process.env.PLATFORM_OUTPUT_FILE, JSON.stringify({
                            native_build_failure: Number(process.argv[2]),
                            diagnostic: log.slice(-6000),
                        }));' "$diagnostic" "$status"
                    exit 0
                fi
            }
            trap record_native_failure EXIT
            exec > "$diagnostic" 2>&1
            set -x
        fi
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
            if [ "$1" = native ]; then
                (
                    cd "$NODE_PATH/better-sqlite3"
                    export PATH="/usr/local/bin:$PATH"
                    "$node" /usr/local/lib/node_modules/npm/node_modules/node-gyp/bin/node-gyp.js \
                        rebuild --release --jobs=2 --nodedir=/usr/local
                    # Keep the installed native bindings and remove compiler intermediates.
                    test -f build/Release/better_sqlite3.node
                    release="$prefix/native-release"
                    mkdir "$release"
                    for binary in build/Release/*.node; do
                        test -f "$binary" && test ! -L "$binary"
                        cp "$binary" "$release/"
                    done
                    rm -rf build
                    mkdir -p build/Release
                    mv "$release"/*.node build/Release/
                    rmdir "$release"
                )
            fi
        fi
        "$node" ./verify.cjs "$1"
    '''), encoding='utf-8')
    (source / 'verify.cjs').write_text(dedent('''\
        const assert = require('node:assert/strict');
        const {lstatSync, readFileSync, statSync, writeFileSync} = require('node:fs');
        const modules = process.env.NODE_PATH;
        const {dependencies} = require('./package.json');
        for (const name of Object.keys(dependencies)) {
            assert.ok(require.resolve(name).startsWith(modules + '/'));
        }
        if (process.argv[2] === 'native') {
            const mountInfo = readFileSync('/proc/self/mountinfo', 'utf8').trim().split('\\n');
            const mounts = new Map(mountInfo.map(line => {
                const fields = line.split(' ');
                return [fields[4], {options: fields[5].split(','), fstype: line.split(' - ')[1].split(' ')[0]}];
            }));
            const scratch = mounts.get('/tmp');
            const dependencies = mounts.get('/tmp/platform-dependencies');
            assert.equal(scratch.fstype, 'tmpfs');
            assert.equal(dependencies.fstype, 'tmpfs');
            for (const mount of [scratch, dependencies]) {
                assert.ok(mount.options.includes('nosuid') && mount.options.includes('nodev'));
            }
            assert.ok(scratch.options.includes('noexec'));
            assert.ok(!dependencies.options.includes('noexec'));
            const root = statSync('/tmp/platform-dependencies');
            assert.equal(root.uid, process.getuid());
            assert.equal(root.mode & 0o777, 0o700);
            const Database = require('better-sqlite3');
            const db = new Database(':memory:');
            db.exec('CREATE TABLE fixture (value INTEGER); INSERT INTO fixture VALUES (42)');
            const row = db.prepare('SELECT value FROM fixture').get();
            assert.equal(row.value, 42);
            db.close();
            const native = readFileSync(modules + '/better-sqlite3/build/Release/better_sqlite3.node');
            const digest = require('node:crypto').createHash('sha256').update(native).digest('hex');
            writeFileSync(process.env.PLATFORM_OUTPUT_FILE, JSON.stringify({
                cache_hit: process.env.PLATFORM_DEPENDENCY_CACHE_HIT === '1',
                rendered: 'sqlite:42',
                updated_manifest: false,
                native_binding_sha256: digest,
            }));
            process.exit(0);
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
        {'key': 'verify', 'type': 'script.run', 'agent_id': 'atlas_engineering_agent',
         'timeout_seconds': 300 if dependency_set == 'native' else 120,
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
    native_digest = None

    def run(label, *, cache_hit, updated_manifest):
        nonlocal native_digest
        phases.clear()
        start = perf_counter_ns()
        response = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&force_rerun=true',
                               headers=auth, json={})
        elapsed = perf_counter_ns() - start
        record_property(f'{label}_workflow_ms', round(elapsed / 1_000_000, 2))
        assert response.status_code == 200, response.text
        result = client.get(f"/api/v1/workflows/executions/{response.json()['id']}", headers=auth).json()
        step, = result['step_runs']
        assert result['status'] == 'COMPLETED', step
        data = json.loads(step['output_data'])['data']
        if 'native_build_failure' in data:
            pytest.fail(f"Native fixture exited {data['native_build_failure']}: {data['diagnostic']}")
        expected = {'cache_hit': cache_hit, 'rendered': '<time>2026-01-01</time>',
                    'updated_manifest': updated_manifest}
        if dependency_set == 'native':
            expected['rendered'] = 'sqlite:42'
            observed = data.pop('native_binding_sha256')
            assert re.fullmatch('[0-9a-f]{64}', observed)
            if label == 'cold':
                native_digest = observed
            elif cache_hit:
                assert observed == native_digest
        assert data == expected
        container_ns = phases.pop('container_start')
        checkout_ns = phases.pop('workspace_open') - container_ns
        for phase, duration in {**phases, 'checkout_and_policy': checkout_ns, 'container_start': container_ns}.items():
            record_property(f'{label}_{phase}_ms', round(duration / 1_000_000, 2))

        return elapsed

    baseline = [run(f'uncached_{index}', cache_hit=False, updated_manifest=False) for index in range(1, 4)]
    script['dependency_cache'] = {'kind': 'npm'}
    workflow = db.update_workflow(workflow.id, definition_json=json.dumps(definition), expected_revision=workflow.revision)
    run('cold', cache_hit=False, updated_manifest=False)
    if dependency_set == 'dashboard':
        # Compare the same encrypted cache entry, host and workflow with only
        # the input read strategy changed. Alternate the execution order.
        sequential_worker = tmp_path / 'sequential_dependency_worker.py'
        sequential_worker.write_text(script_dependencies._WORKER.read_text(encoding='utf-8')
            + '\nfrom contextlib import nullcontext as ArchivePrefetch\n', encoding='utf-8')
        timings = {mode: [] for mode in ('warm', 'sequential', 'independent')}
        for index in range(1, 4):
            modes = ('warm', 'sequential', 'independent')
            if not index % 2:
                modes = modes[::-1]
            for mode in modes:
                with monkeypatch.context() as patch:
                    if mode == 'sequential':
                        patch.setattr(script_dependencies, '_WORKER', sequential_worker)
                    if mode == 'independent':
                        patch.setattr(script_runner, 'repository_authorization', nullcontext)
                    elapsed = run(f'{mode}_{index}', cache_hit=True, updated_manifest=False)
                timings[mode].append(elapsed)
        warm, sequential = timings['warm'], timings['sequential']
        record_property('median_authorization_snapshot_reduction_pct',
                        round(100 * (1 - median(warm) / median(timings['independent'])), 2))
        record_property('median_prefetch_reduction_pct', round(100 * (1 - median(warm) / median(sequential)), 2))
    else:
        warm = [run(f'warm_{index}', cache_hit=True, updated_manifest=False) for index in range(1, 4)]
    record_property('median_reduction_vs_uncached_pct', round(100 * (1 - median(warm) / median(baseline)), 2))
    if dependency_set == 'dashboard':
        cache_root = db.db_path.parent / 'repo_dependency_cache'
        ordinary_entry, = cache_root.rglob('*.enc')
        record_property('encrypted_archive_bytes', ordinary_entry.stat().st_size)
        ordinary_workflow = workflow
        strong_worker = tmp_path / 'strong_compression_worker.py'
        worker_source = script_dependencies._WORKER.read_text(encoding='utf-8')
        assert worker_source.count('compresslevel=1') == 1
        strong_worker.write_text(worker_source.replace('compresslevel=1', 'compresslevel=6'), encoding='utf-8')
        strong_workflow = db.create_workflow(id='dashboard-compression-six', name='Dashboard compression trial',
            organization_id=actor.organization_id, department_id=department, is_active=True,
            definition_json=json.dumps(definition))
        workflow = strong_workflow
        with monkeypatch.context() as patch:
            patch.setattr(script_dependencies, '_WORKER', strong_worker)
            run('compression6_cold', cache_hit=False, updated_manifest=False)
        strong_entry, = set(cache_root.rglob('*.enc')) - {ordinary_entry}
        record_property('compression6_archive_bytes', strong_entry.stat().st_size)
        paired = {1: [], 6: []}
        for index in range(1, 4):
            for level in ((1, 6) if index % 2 else (6, 1)):
                workflow = ordinary_workflow if level == 1 else strong_workflow
                elapsed = run(f'compression{level}_warm_{index}', cache_hit=True, updated_manifest=False)
                paired[level].append(elapsed)
        record_property('median_compression6_reduction_pct', round(100 * (1 - median(paired[6]) / median(paired[1])), 2))
        return
    if dependency_set == 'native':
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
