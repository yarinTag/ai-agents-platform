"""AI-83 file capture and exact-copy source coverage."""
import pytest

from integrations.shared_workspace_tree import capture_workspace_tree, copy_workspace_revision


def test_capture_binds_base_bytes_path_and_git_mode(tmp_path):
    base = 'a' * 40
    work = tmp_path / 'work'
    work.mkdir()
    file = work / 'script'
    file.write_bytes(b'hello\n')
    frozen = tmp_path / 'frozen'
    initial = capture_workspace_tree(work, frozen, base)
    assert initial.files == 1
    assert initial.size == 6
    verify = tmp_path / 'verify'
    assert copy_workspace_revision(frozen, verify, initial) == initial
    (verify / 'script').write_bytes(b'test output')
    assert (frozen / 'script').read_bytes() == b'hello\n'

    file.chmod(0o755)
    executable = capture_workspace_tree(work, tmp_path / 'exec', base)
    assert executable.digest != initial.digest
    assert capture_workspace_tree(work, tmp_path / 'other-base', 'b' * 40) != executable
    file.rename(work / 'renamed')
    assert capture_workspace_tree(work, tmp_path / 'rename', base) != executable
    (work / 'renamed').unlink()
    assert capture_workspace_tree(work, tmp_path / 'deleted', base).files == 0


def test_capture_rejects_symlinks_and_changed_revision(tmp_path):
    work = tmp_path / 'work'
    work.mkdir()
    (work / 'link').symlink_to(tmp_path)
    with pytest.raises(ValueError, match='regular files'):
        capture_workspace_tree(work, tmp_path / 'rejected', 'a' * 40)

    (work / 'link').unlink()
    file = work / 'file'
    file.write_bytes(b'expected')
    expected = capture_workspace_tree(work, tmp_path / 'frozen', 'a' * 40)
    file.write_bytes(b'tampered')
    with pytest.raises(ValueError, match='integrity'):
        copy_workspace_revision(work, tmp_path / 'verify', expected)
