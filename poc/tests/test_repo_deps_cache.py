"""Encrypted dependency reuse and deterministic script integration without Docker."""
import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import io
import json
import os
import stat
import tarfile
import time
from types import SimpleNamespace

import pytest
from integrations.repo_deps_cache import DependencyCache
from poc.tests.test_generic_governance_api import auth, baseline
from runtime.env_hygiene import strip_secrets
from workflows import dependency_cache_worker, script_dependencies, script_runner
from workflows.engine import WorkflowEngine
from workflows.parser import WorkflowParser
from workflows.sandbox import SandboxManager

KEY_ENV = 'PLATFORM_REPO_DEPS_CACHE_KEY'
IMAGE = 'example.invalid/test@sha256:' + 'a' * 64


@pytest.fixture
def deployment(monkeypatch):
    monkeypatch.setenv(KEY_ENV, base64.b64encode(b'k' * 32).decode())
    monkeypatch.setenv('PLATFORM_SANDBOX_IMAGE', IMAGE)


def test_encrypted_entries_expire_and_cannot_cross_workflow_or_lockfile(tmp_path, deployment, monkeypatch):
    db = SimpleNamespace(db_path=tmp_path / 'platform.sqlite')
    workflow = SimpleNamespace(organization_id='org', department_id='dept', id='one', revision=3)
    cache = DependencyCache.for_step(db, workflow, 'test', {'lock': 'a'})
    changed = DependencyCache.for_step(db, workflow, 'test', {'lock': 'b'})
    value = b'private installed dependency bytes'
    assert cache.restore() is None
    assert cache.save(value)
    assert value not in cache.path.read_bytes()
    assert cache.restore() == value
    assert changed.restore() is None
    changed.path.write_bytes(cache.path.read_bytes())
    assert changed.restore() is None
    workflow.id = 'two'
    other = DependencyCache.for_step(db, workflow, 'test', {'lock': 'a'})
    assert other.restore() is None
    other.path.write_bytes(cache.path.read_bytes())
    assert other.restore() is None
    old = time.time() - 8 * 86400
    os.utime(cache.path, (old, old))
    assert cache.restore() is None
    monkeypatch.setenv('PLATFORM_AGENT_ENV_PASSTHROUGH', KEY_ENV)
    assert strip_secrets({KEY_ENV: 'key'}, keep={KEY_ENV}) == {}


def test_python_dependency_cache_accepts_explicit_lockfiles():
    from workflows.script_config import DependencyCacheConfig

    assert DependencyCacheConfig(kind='python').selected_lockfile == 'requirements.txt'
    assert DependencyCacheConfig(kind='python', lockfile='python/requirements.lock').selected_lockfile == 'python/requirements.lock'
    with pytest.raises(ValueError, match='ordinary relative file'):
        DependencyCacheConfig(kind='python', lockfile='../external.lock')


@pytest.mark.parametrize('options', [
    {'read_only': False}, {'read_only': True, 'secrets': {'fixture': 'value'}},
    {'read_only': True, 'egress': {'network': 'isolated'}},
])
def test_executable_dependency_mount_requires_isolated_read_only_script(tmp_path, options):
    from integrations.tool_definitions import ToolAccessError
    from workflows.repo_sandbox import start_container

    with pytest.raises(ToolAccessError, match='networkless script sandbox'):
        start_container(tmp_path, IMAGE, {}, dependency_mount=True, **options)


def test_encrypted_cache_rejects_short_long_and_corrupt_records(tmp_path, deployment):
    db = SimpleNamespace(db_path=tmp_path / 'platform.sqlite')
    workflow = SimpleNamespace(organization_id='org', department_id='dept', id='one', revision=3)
    cache = DependencyCache.for_step(db, workflow, 'test', {'lock': 'fixture'})
    assert cache.save(b'locked dependency data')
    stored = cache.path.read_bytes()
    for invalid in (stored[:-1], stored + b'\0', stored[:-1] + bytes([stored[-1] ^ 1])):
        cache.path.write_bytes(invalid)
        assert cache.restore() is None
    cache.path.write_bytes(stored)
    assert cache.restore() == b'locked dependency data'


@pytest.mark.skipif(os.name != 'posix', reason='Descriptor-relative lockfile hashing requires POSIX.')
def test_lock_digest_stays_inside_the_worktree_and_rejects_links(tmp_path):
    root = tmp_path / 'worktree'
    (root / 'nested').mkdir(parents=True)
    (root / 'nested' / 'requirements.txt').write_bytes(b'pinned dependency\n')
    assert dependency_cache_worker.lock_digest_at(root, 'nested/requirements.txt') == hashlib.sha256(
        b'pinned dependency\n').hexdigest()
    (root / 'alias').symlink_to(root / 'nested', target_is_directory=True)
    (root / 'lock.txt').symlink_to(root / 'nested' / 'requirements.txt')
    for lockfile in ['alias/requirements.txt', 'lock.txt']:
        with pytest.raises(OSError):
            dependency_cache_worker.lock_digest_at(root, lockfile)
    with pytest.raises(ValueError):
        dependency_cache_worker.lock_digest_at(root, '../outside')


@pytest.mark.parametrize('legacy', [False, True])
def test_dependency_archive_round_trip_owns_its_files(tmp_path, legacy):
    source = tmp_path / 'source'
    source.mkdir()
    (source / '@org').mkdir()
    (source / '@org' / 'fixture').write_bytes(b'dependency')
    raw = dependency_cache_worker.pack(source)
    assert raw.startswith(b'\x1f\x8b')
    if legacy:
        raw = gzip.decompress(raw)
    target = tmp_path / 'clone'
    assert dependency_cache_worker.restore(io.BytesIO(raw), target)
    (target / '@org' / 'fixture').write_bytes(b'changed')
    assert (source / '@org' / 'fixture').read_bytes() == b'dependency'


def test_dependency_archive_bounds_wire_size_and_expansion_separately(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    content = b'dependency-data\n' * 16_384
    (source / 'dependency').write_bytes(content)
    monkeypatch.setattr(dependency_cache_worker, 'MAX_BYTES', 8_192)
    raw = dependency_cache_worker.pack(source)
    assert len(raw) < 8_192 < len(content)
    target = tmp_path / 'restored'
    dependency_cache_worker.restore(io.BytesIO(raw), target)
    assert (target / 'dependency').read_bytes() == content

    monkeypatch.setattr(dependency_cache_worker, 'MAX_TAR_BYTES', 32_768)
    with pytest.raises(ValueError, match='limit reached|allocation'):
        dependency_cache_worker.restore(io.BytesIO(raw), tmp_path / 'expanded')
    assert not (tmp_path / 'expanded').exists()
    with pytest.raises(ValueError, match='limit reached'):
        dependency_cache_worker.pack(source)

    monkeypatch.setattr(dependency_cache_worker, 'MAX_TAR_BYTES', 1024 * 1024)
    monkeypatch.setattr(dependency_cache_worker, 'MAX_BYTES', 32)
    with pytest.raises(ValueError, match='Compressed dependency archive limit'):
        dependency_cache_worker.pack(source)
    with pytest.raises(ValueError, match='wire limit'):
        dependency_cache_worker.restore(io.BytesIO(raw), tmp_path / 'oversized')
    assert not (tmp_path / 'oversized').exists()


def test_dependency_archive_rejects_damaged_gzip_trailer_before_release(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'dependency').write_bytes(b'fixture')
    raw = dependency_cache_worker.pack(source)
    target = tmp_path / 'restored'
    with pytest.raises(ValueError, match='Invalid compressed dependency archive'):
        dependency_cache_worker.restore(io.BytesIO(raw[:-1]), target)
    assert not target.exists()


@pytest.mark.parametrize('mode', ['gzip', 'legacy', 'truncated', 'oversized'])
def test_prefetched_archive_pipe_finishes_before_releasing_files(tmp_path, monkeypatch, mode):
    source = tmp_path / 'source'
    source.mkdir()
    content = os.urandom(2 * 1024 * 1024)
    (source / 'dependency').write_bytes(content)
    raw = dependency_cache_worker.pack(source)
    if mode == 'legacy':
        raw = gzip.decompress(raw)
    elif mode == 'truncated':
        raw = raw[:-1]
    elif mode == 'oversized':
        monkeypatch.setattr(dependency_cache_worker, 'MAX_BYTES', len(raw) - 1)
    read_fd, write_fd = os.pipe()

    def send():
        with os.fdopen(write_fd, 'wb') as pipe:
            pipe.write(raw)

    target = tmp_path / 'restored'
    with ThreadPoolExecutor(max_workers=1) as executor, os.fdopen(read_fd, 'rb') as pipe:
        written = executor.submit(send)
        with dependency_cache_worker.ArchivePrefetch(pipe) as incoming:
            if mode in ('truncated', 'oversized'):
                with pytest.raises(ValueError, match='compressed dependency archive|wire limit'):
                    dependency_cache_worker.restore(incoming, target)
            else:
                assert dependency_cache_worker.restore(incoming, target)
        written.result(timeout=5)
        assert not incoming.thread.is_alive()
    if mode in ('truncated', 'oversized'):
        assert not target.exists()
    else:
        assert (target / 'dependency').read_bytes() == content


@pytest.mark.parametrize('legacy', [False, True])
def test_dependency_archive_preserves_pax_payloads_and_private_file_modes(tmp_path, legacy):
    archive_bytes = io.BytesIO()
    payloads = {'x' * 110: (b'binary\x00content' * 8_192, 0o7755), 'empty': (b'', 0o664), 'next': (b'next', 0o644)}
    with tarfile.open(fileobj=archive_bytes, mode='w', format=tarfile.PAX_FORMAT) as archive:
        for name, (payload, mode) in payloads.items():
            entry = tarfile.TarInfo(name)
            entry.mode = mode
            entry.size = len(payload)
            archive.addfile(entry, io.BytesIO(payload))

    encoded = archive_bytes.getvalue()
    target = tmp_path / 'restored'
    assert dependency_cache_worker.restore(io.BytesIO(encoded if legacy else gzip.compress(encoded)), target)
    for name, (payload, mode) in payloads.items():
        path = target / name
        assert path.read_bytes() == payload
        if os.name == 'posix':
            assert stat.S_IMODE(path.stat().st_mode) == (0o700 if mode & 0o100 else 0o600)


@pytest.mark.parametrize('parent_type', [tarfile.DIRTYPE, tarfile.REGTYPE, tarfile.SYMTYPE])
@pytest.mark.parametrize('parent_first', [False, True])
def test_dependency_archive_resolves_parent_types_independently_of_entry_order(tmp_path, parent_type, parent_first):
    parent = tarfile.TarInfo('package')
    parent.type = parent_type
    if parent_type == tarfile.SYMTYPE:
        parent.linkname = 'file'
    entries = (parent, tarfile.TarInfo('package/nested/file'))
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        for member in entries if parent_first else reversed(entries):
            archive.addfile(member)
    buffer.seek(0)
    target = tmp_path / 'restored'
    if parent_type == tarfile.DIRTYPE:
        dependency_cache_worker.restore(buffer, target)
        assert (target / 'package/nested/file').is_file()
    else:
        with pytest.raises(ValueError, match='Invalid dependency archive member|parent is not a directory'):
            dependency_cache_worker.restore(buffer, target)
        assert not target.exists()


@pytest.mark.parametrize('name,kind,link', [
    ('../escape', tarfile.REGTYPE, ''), ('C:/escape', tarfile.REGTYPE, ''),
    ('outside', tarfile.SYMTYPE, '../../escape'), ('outside', tarfile.SYMTYPE, '/etc/passwd'),
    ('hard', tarfile.LNKTYPE, 'path'), ('device', tarfile.FIFOTYPE, ''),
])
def test_dependency_archive_rejects_unsafe_members_before_release(tmp_path, name, kind, link):
    buffer = io.BytesIO()
    entry = tarfile.TarInfo(name)
    entry.type, entry.linkname = kind, link
    with tarfile.open(fileobj=buffer, mode='w') as archive:
        archive.addfile(entry)
    buffer.seek(0)
    target = tmp_path / 'clone'
    with pytest.raises(ValueError):
        dependency_cache_worker.restore(buffer, target)
    assert not target.exists()


@pytest.mark.parametrize('compressed', [False, True])
def test_restore_extracts_before_pipe_eof_and_publishes_after_validation(tmp_path, compressed):
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode='w') as archive:
        entry = tarfile.TarInfo('dependency')
        entry.size = 6
        archive.addfile(entry, io.BytesIO(b'locked'))
        entry = tarfile.TarInfo('another')
        entry.size = 512 * 1024
        archive.addfile(entry, io.BytesIO(b'x' * entry.size))
    raw = tar.getvalue()
    split = 256 * 1024 if compressed else 16_384
    if compressed:
        encoded = io.BytesIO()
        with gzip.GzipFile(fileobj=encoded, mode='wb', compresslevel=0) as archive:
            archive.write(raw[:split])
            archive.flush()
            split_on_wire = encoded.tell()
            archive.write(raw[split:])
        raw, split = encoded.getvalue(), split_on_wire
    read_fd, write_fd = os.pipe()
    target = tmp_path / 'restored'

    def restore_from_pipe():
        with os.fdopen(read_fd, 'rb') as source:
            return dependency_cache_worker.restore(source, target)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with os.fdopen(write_fd, 'wb') as sender:
            restored = executor.submit(restore_from_pipe)
            sender.write(raw[:split])
            sender.flush()
            deadline = time.monotonic() + 5
            while not list(tmp_path.glob('cache-restore-*/tree/dependency')):
                assert not restored.done()
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert not target.exists()
            sender.write(raw[split:])
        assert restored.result(timeout=5)
    assert (target / 'dependency').read_bytes() == b'locked'


def test_dependency_cache_used_by_script_then_invalidated_by_lockfile(baseline, tmp_path, deployment, monkeypatch):
    db, client = baseline
    connector_id = 'atlas_github'
    db.grant_department_mcp_access('atlas_engineering', connector_id, ['clone_repository', 'run_repository_script'])
    raw = {'steps': [{'key': 'check', 'type': 'script.run', 'agent_id': 'atlas_engineering',
        'params': {'workspace': {'connector_id': connector_id, 'repository': 'owner/repository'},
                   'script': {'interpreter': 'bash', 'path': 'ci/check.sh', 'dependency_cache': {'kind': 'npm'}}}}]}
    parsed = WorkflowParser.from_dict(raw)
    assert WorkflowParser.from_yaml(parsed.to_yaml()).steps[0].params['script']['dependency_cache'] == {'kind': 'npm'}
    workflow = db.create_workflow(id='cached-script', name='Dependency cache', organization_id='atlas',
                                  department_id='atlas_engineering', definition_json=json.dumps(raw))
    sandbox = SandboxManager(str(tmp_path / 'sandboxes'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    lock = 'a' * 64
    issued = []
    hits = []
    exit_code = 0
    workspace = {'container': 'offline-fixture', 'commit': 'b' * 40, 'image': IMAGE, 'worktree': str(tmp_path)}

    def dependency_io(container, argv, *, authorize, stdin_data=None, **kwargs):
        authorize()
        assert container == 'offline-fixture'
        assert stdin_data is None
        assert argv[-2:] == ['export', 'npm']
        issued.append('export')
        return b'isolated dependency archive'

    def script_io(container, argv, *, authorize, stdin_data, **kwargs):
        authorize()
        assert container == 'offline-fixture'
        options = json.loads(argv[-1])
        assert options['dependency_lock'] == ['package-lock.json', lock]
        assert stdin_data in {None, b'isolated dependency archive'}
        hits.append(stdin_data is not None)
        status = b'hit\n' if stdin_data else b'miss\n'
        return status + json.dumps({'exit_code': exit_code, 'data': {'checked': exit_code == 0}}).encode()

    monkeypatch.setattr(script_runner, 'open_workspace', lambda *args, pinned_commit=None: workspace)
    monkeypatch.setattr(script_runner, 'close_workspace', lambda *args: True)
    monkeypatch.setattr(script_runner, 'capture_container_output', script_io)
    monkeypatch.setattr(script_dependencies, 'capture_container_output', dependency_io)
    monkeypatch.setattr(script_dependencies, 'lock_digest_at', lambda root, path: lock)
    for attempt in (1, 2):
        run = engine.execute_workflow(workflow.id, trigger_payload={'attempt': attempt},
                                      user_context={'sub': 'atlas_ORG_ADMIN'})
        assert run.status == 'COMPLETED', run.error_message
    lock = 'b' * 64
    exit_code = 1
    run = engine.execute_workflow(workflow.id, trigger_payload={'attempt': 3},
                                  user_context={'sub': 'atlas_ORG_ADMIN'})
    assert run.status == 'FAILED'
    assert issued == ['export'] and hits == [False, True, False]
    assert len(list((tmp_path / 'repo_dependency_cache').rglob('*.enc'))) == 1
    response = client.get(f'/api/v1/workflows/executions/{run.id}', headers=auth())
    assert response.status_code == 200 and 'isolated dependency archive' not in response.text
