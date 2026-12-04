"""Unexecuted actual private files and PostgreSQL authority, no runtime mount claims."""
import hashlib
import os
import shutil
import stat

import pytest

from integrations.gitlab_snapshot_contracts import GitLabSnapshot, GitLabSnapshotFile, GitLabTreeNode
from integrations.source_copy import PreparedSourceCopy, SourceCopyError
from poc.tests.test_gitlab_snapshot_contracts import scope
from poc.tests.test_runner_postgres import journal
from poc.tests.test_artifact_postgres import artifacts


def test_cleanup_uses_the_verified_directory_not_an_unverified_handle(preparation, tmp_path):
    snapshot, parent, current = preparation
    copy = PreparedSourceCopy(snapshot, parent, current)
    foreign = tmp_path / 'unrelated'
    foreign.mkdir()
    (foreign / 'keep').write_text('unrelated')
    os.close(copy._root)
    copy._root = os.open(foreign, os.O_RDONLY | os.O_DIRECTORY)
    copy.close()
    assert (foreign / 'keep').read_text() == 'unrelated'
    assert not copy.path.exists()


@pytest.fixture
def preparation(artifacts, journal, tmp_path):
    content = b'private repository bytes'
    oid = hashlib.sha1(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest()
    snapshot = GitLabSnapshot(scope=scope(), requested_ref='main', commit_sha='a' * 40,
        tree=(GitLabTreeNode(path='src', kind='tree', mode='040000', oid='b' * 40),
              GitLabTreeNode(path='src/file.txt', kind='blob', mode='100755', oid=oid)),
        files=(GitLabSnapshotFile(path='src/file.txt', mode='100755', oid=oid, content=content),))
    digest = hashlib.sha256(snapshot.opaque_bytes()).hexdigest()
    parent = tmp_path / 'source-preparation'
    parent.mkdir(mode=0o700)

    def current(actual_scope, commit, actual_digest):
        if actual_scope != snapshot.scope or commit != snapshot.commit_sha or actual_digest != digest:
            return False
        with journal.transaction('org-a') as cursor:
            cursor.execute('SELECT allowed FROM test_artifact_policy WHERE organization_id=%s FOR SHARE', ('org-a',))
            return cursor.fetchone()['allowed']

    return snapshot, parent, current


def test_each_copy_has_independent_files_no_git_and_no_executable_permissions(preparation):
    snapshot, parent, current = preparation
    with PreparedSourceCopy(snapshot, parent, current) as first, PreparedSourceCopy(snapshot, parent, current) as second:
        a, b = first.path / 'src/file.txt', second.path / 'src/file.txt'
        assert first.verify()['inode'] != second.verify()['inode']
        assert a.stat().st_ino != b.stat().st_ino
        assert a.stat().st_nlink == b.stat().st_nlink == 1
        assert stat.S_IMODE(a.stat().st_mode) == 0o400
        assert stat.S_IMODE(first.path.stat().st_mode) == 0o500
        assert not (first.path / '.git').exists()
        a.chmod(0o600)
        a.write_bytes(b'changed in first only')
        with pytest.raises(SourceCopyError):
            first.verify()
        assert b.read_bytes() == b'private repository bytes'
        second.verify()
    assert list(parent.iterdir()) == []


def test_current_policy_revocation_blocks_use_but_private_cleanup_still_works(preparation, journal):
    snapshot, parent, current = preparation
    with PreparedSourceCopy(snapshot, parent, current) as copy:
        with journal.transaction('org-a') as cursor:
            cursor.execute('UPDATE test_artifact_policy SET allowed=FALSE')
        with pytest.raises(SourceCopyError, match='CURRENT_SOURCE_PREPARATION_DENIED'):
            copy.verify()
    assert list(parent.iterdir()) == []


def test_revocation_before_context_entry_cleans_the_prepared_copy(preparation, journal):
    snapshot, parent, current = preparation
    copy = PreparedSourceCopy(snapshot, parent, current)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_artifact_policy SET allowed=FALSE')
    with pytest.raises(SourceCopyError, match='CURRENT_SOURCE_PREPARATION_DENIED'):
        with copy:
            pytest.fail('Revoked copy cannot enter the consumption context.')
    assert list(parent.iterdir()) == []


def test_public_or_symlink_parent_is_never_used(preparation, tmp_path):
    snapshot, parent, current = preparation
    link = tmp_path / 'parent-alias'
    link.symlink_to(parent, target_is_directory=True)
    with pytest.raises(SourceCopyError):
        PreparedSourceCopy(snapshot, link, current)
    parent.chmod(0o755)
    with pytest.raises(SourceCopyError, match='SOURCE_PARENT_NOT_PRIVATE'):
        PreparedSourceCopy(snapshot, parent, current)
    assert list(parent.iterdir()) == []


def test_replaced_root_is_not_adopted_or_removed_during_cleanup(preparation):
    snapshot, parent, current = preparation
    copy = PreparedSourceCopy(snapshot, parent, current)
    original, moved = copy.path, parent / 'moved-original'
    original.rename(moved)
    original.mkdir(mode=0o700)
    marker = original / 'unrelated'
    marker.write_bytes(b'preserve replacement')
    with pytest.raises(SourceCopyError):
        copy.verify()
    with pytest.raises(SourceCopyError, match='SOURCE_PREPARATION_CLEANUP_PENDING') as failure:
        copy.close()
    assert marker.read_bytes() == b'preserve replacement'
    assert failure.value.path == original
    # Explicit test-owned recovery, not automatic adoption by the implementation.
    moved.chmod(0o700)
    (moved / 'src').chmod(0o700)
    shutil.rmtree(moved)


def test_unexpected_extra_file_invalidates_prepared_copy(preparation):
    snapshot, parent, current = preparation
    with PreparedSourceCopy(snapshot, parent, current) as copy:
        copy.path.chmod(0o700)
        (copy.path / 'extra').write_bytes(b'unplanned')
        copy.path.chmod(0o500)
        with pytest.raises(SourceCopyError, match='SOURCE_DIRECTORY_CHANGED'):
            copy.verify()
