"""Source coverage for exact-payload Git publication candidates."""
import subprocess

import pytest

from integrations.shared_workspace_commit import build_workspace_commit
from integrations.shared_workspace_checkout import populate_raw_git_tree
from integrations.shared_workspace_tree import capture_workspace_tree
from integrations.repo_workspace import _git_env, _run


def _git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True).stdout


def test_commit_uses_verified_raw_bytes_and_pinned_parent(tmp_path):
    work = tmp_path / 'edit'
    work.mkdir()
    _git(work, 'init', '--template=', f'--separate-git-dir={tmp_path / "git"}')
    (work / 'remove.txt').write_bytes(b'old\n')
    _git(work, 'add', '--all')
    _git(work, '-c', 'user.name=Tester', '-c', 'user.email=test@example.com',
         'commit', '--no-gpg-sign', '-m', 'Base')
    base = _git(work, 'rev-parse', 'HEAD').decode().strip()
    (work / '.git').unlink()
    (work / 'remove.txt').unlink()
    (work / '.gitattributes').write_bytes(b'*.txt text eol=lf\n')
    (work / 'keep.txt').write_bytes(b'exact\r\n')
    frozen = tmp_path / 'frozen'
    expected = capture_workspace_tree(work, frozen, base)
    candidate = build_workspace_commit(tmp_path, frozen, expected, title='Exact change', secret_values=())
    assert candidate.changed_files == 3
    assert _git(work, f'--git-dir={tmp_path / "git"}', 'cat-file', 'blob',
                f'{candidate.commit}:keep.txt') == b'exact\r\n'
    assert _git(work, f'--git-dir={tmp_path / "git"}', 'rev-parse',
                f'{candidate.commit}^').decode().strip() == base

    with pytest.raises(ValueError, match='configured secret'):
        build_workspace_commit(tmp_path, frozen, expected, title='Denied', secret_values=('exact',))


def test_shared_checkout_preserves_pinned_blob_bytes_and_modes(tmp_path):
    repo = tmp_path / 'repository'
    repo.mkdir()
    _git(repo, 'init', '--template=')
    (repo / '.gitattributes').write_bytes(b'*.txt text eol=crlf\n')
    base_file = repo / 'base.txt'
    base_file.write_bytes(b'base\n')
    base_file.chmod(0o755)
    _git(repo, 'add', '--all')
    _git(repo, '-c', 'user.name=Tester', '-c', 'user.email=test@example.com',
         'commit', '--no-gpg-sign', '-m', 'Base')
    base = _git(repo, 'rev-parse', 'HEAD').decode().strip()
    worktree = tmp_path / 'private-checkout'
    worktree.mkdir()
    populate_raw_git_tree(worktree, repo / '.git', base, run=_run, env=_git_env(worktree))
    assert (worktree / 'base.txt').read_bytes() == b'base\n'
    assert (worktree / 'base.txt').stat().st_mode & 0o777 == 0o755
    assert not (worktree / '.git').exists()
