"""Pure untrusted tree/blob contracts, not simulated GitLab integration success."""
import hashlib
import json

import pytest
from pydantic import ValidationError

from integrations.gitlab_read_contracts import GitLabReadError, GitLabReadScope
from integrations.gitlab_snapshot_contracts import (
    GitLabSnapshot, GitLabTreeNode, decode_blob, decode_tree_page,
)

EMPTY_BLOB = 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'


def test_cache_partitions_and_revalidates_content():
    from integrations.gitlab_blob_cache import BlobCache
    cache = BlobCache(entries=1)
    fields = ['tenant','connector',17,'https://git.internal','ca','test-credential']
    key = cache.namespace(*fields)
    cache.remember(key,node(),b'')
    for i in range(len(fields)):
        other = list(fields)
        other[i] = 'different'
        assert cache.lookup(cache.namespace(*other),node()) is None
    assert cache.lookup(key,node('new.txt',mode='100755')).mode=='100755'
    with pytest.raises(GitLabReadError):
        cache.remember(key,node(),b'corrupted')
    assert cache.lookup(key,node()).content==b''
    cache.remember(b'other',node(),b'')
    assert cache.lookup(key,node()) is None
    expired = BlobCache(lifetime=0)
    expired.remember(key,node(),b'')
    assert expired.lookup(key,node()) is None


def test_cache_concurrent_exact_bytes_and_budget():
    from concurrent.futures import ThreadPoolExecutor
    from integrations.gitlab_blob_cache import BlobCache
    cache = BlobCache(capacity=64,entries=8)

    def publish(i):
        data = str(i%12).encode()*4
        oid = hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
        source = node(f'file-{i}',oid=oid)
        cache.remember(b'scope',source,data)
        found = cache.lookup(b'scope',source)
        assert found is None or (found.content==data and found.path==source.path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(publish,range(240)))
    assert cache._used==sum(len(record[1]) for record in cache._items.values())<=64
    assert len(cache._items)<=8


def node(path='file.txt', **changes):
    return GitLabTreeNode(**dict(dict(path=path, kind='blob', mode='100644', oid=EMPTY_BLOB), **changes))


def scope():
    return GitLabReadScope(organization_id='org-a', attempt_id='b' * 32,
        connector_id='gitlab-a', project_id=7, plan_sha256='c' * 64,
        origin='https://gitlab.internal', ca_sha256='d' * 64)


def test_snapshot_path_depth_is_bounded_before_source_copy():
    assert node('/'.join(['a'] * 64)).path.count('/') == 63
    with pytest.raises(ValidationError):
        node('/'.join(['a'] * 65))


@pytest.mark.parametrize('path', ['../escape', '/absolute', 'a/../b', 'a//b', './a',
    '.git/config', 'dir/.GIT/config', 'a\\b', 'a\x00b', 'a\nb'])
def test_tree_paths_cannot_be_restored_as_metadata_or_escape(path):
    with pytest.raises(ValidationError):
        node(path)


@pytest.mark.parametrize('kind,mode', [('blob', '120000'), ('commit', '160000'),
                                     ('tree', '100644'), ('blob', '040000')])
def test_symlinks_submodules_and_mismatched_modes_reject(kind, mode):
    with pytest.raises(ValidationError):
        node(kind=kind, mode=mode)


def test_known_empty_git_blob_identity_and_tampered_content():
    value = decode_blob(b'', node())
    assert value.content == b'' and value.oid == EMPTY_BLOB
    with pytest.raises(GitLabReadError, match='INVALID_GITLAB_BLOB'):
        decode_blob(b'changed', node())


def test_valid_git_object_containing_lfs_pointer_still_rejects():
    content = b'version https://git-lfs.github.com/spec/v1\noid sha256:unresolved\nsize 123\n'
    oid = hashlib.sha1(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest()
    with pytest.raises(GitLabReadError):
        decode_blob(content, node(oid=oid))


def test_pagination_requires_explicit_sequential_headers_and_never_follows_urls():
    headers = {'x-page': '1', 'x-per-page': '100', 'x-next-page': ''}
    assert decode_tree_page([], headers, 1) == ((), None)
    for supplied in ({}, dict(headers, **{'x-next-page': 'https://elsewhere.invalid'}),
                     dict(headers, **{'x-next-page': '3'}), dict(headers, **{'x-page': '2'})):
        with pytest.raises(GitLabReadError):
            decode_tree_page([], supplied, 1)


def test_snapshot_enforces_complete_unique_inventory_and_opaque_encoding():
    entry = node()
    snapshot = GitLabSnapshot(scope=scope(), requested_ref='main', commit_sha='a' * 40,
                             tree=(entry,), files=(decode_blob(b'', entry),))
    body = json.loads(snapshot.opaque_bytes())
    assert body['trust_level'] == 'untrusted' and body['state_type'] == 'opaque-data'
    assert body['files'][0]['content_base64'] == ''
    assert 'plan_sha256' not in body['source'] and 'attempt_id' not in body['source']
    changed = snapshot.model_copy(update={'scope': scope().model_copy(update={'plan_sha256': 'e' * 64})})
    assert changed.opaque_bytes() == snapshot.opaque_bytes()
    with pytest.raises(ValidationError):
        GitLabSnapshot(scope=scope(), requested_ref='main', commit_sha='a' * 40, tree=(entry,), files=())
    with pytest.raises(ValidationError):
        GitLabSnapshot(scope=scope(), requested_ref='main', commit_sha='a' * 40,
            tree=(entry, node('FILE.TXT')), files=(decode_blob(b'', entry),))


def test_file_cannot_have_a_missing_or_non_directory_parent():
    entry = node('missing/file')
    with pytest.raises(ValidationError):
        GitLabSnapshot(scope=scope(), requested_ref='main', commit_sha='a' * 40,
                       tree=(entry,), files=(decode_blob(b'', entry),))
