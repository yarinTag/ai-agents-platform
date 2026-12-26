"""Construct and validate a Git commit from exact, verified workspace bytes."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import tempfile

from .repo_workspace import BLOCKED_FILES, BLOCKED_PREFIXES, MAX_CHANGED_FILES, MAX_CHANGED_LINES, _git_env, _run
from .shared_workspace_tree import copy_workspace_revision

_OBJECT_ID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


@dataclass(frozen=True)
class WorkspaceCommit:
    commit: str
    tree: str
    changed_files: int


def _object_id(value, width):
    value = value.strip()
    if len(value) != width or not _OBJECT_ID.fullmatch(value):
        raise ValueError('Git returned an invalid object identifier.')
    return value


def _index_tree(git, worktree, width):
    files = sorted(path for path in worktree.rglob('*') if path.is_file())
    # The integrity-checked copy has no symlinks or newline paths. Relative
    # names are staged via index-info so no ignore, clean or LFS filters run.
    paths = ''.join(f'./{path.relative_to(worktree).as_posix()}\n' for path in files)
    objects = git('hash-object', '-w', '--no-filters', '--stdin-paths', stdin=paths).splitlines()
    if len(objects) != len(files):
        raise ValueError('Git did not return a blob for each verified file.')
    entries = {}
    for path, blob in zip(files, objects):
        mode = '100755' if path.stat().st_mode & stat.S_IXUSR else '100644'
        name = path.relative_to(worktree).as_posix()
        entries[name] = f'{mode} blob {_object_id(blob, width)}'
    git('read-tree', '--empty')
    git('update-index', '-z', '--index-info',
        stdin=''.join(f'{entry}\t{name}\0' for name, entry in entries.items()))
    tree = _object_id(git('write-tree'), width)
    listing = git('ls-tree', '-r', '-z', '--full-tree', tree)
    actual = {}
    for record in listing.split('\0'):
        if record:
            entry, name = record.split('\t', 1)
            actual[name] = entry
    if actual != entries:
        raise ValueError('The Git tree differs from the verified file inventory.')
    return tree


def _check_changes(git, worktree, base, tree, secret_values):
    options = ('diff-tree', '-r', '--no-commit-id', '--no-renames', '--no-ext-diff', '--no-textconv')
    names = [name for name in git(*options, '--name-only', '-z', base, tree).split('\0') if name]
    if not names:
        raise ValueError('The verified revision has no changes to publish.')
    if len(names) > MAX_CHANGED_FILES:
        raise ValueError('The verified revision exceeds the changed-file limit.')
    if any(name.casefold().startswith(BLOCKED_PREFIXES) or name.casefold() in BLOCKED_FILES for name in names):
        raise ValueError('The verified revision changes protected CI or submodule paths.')
    for name in names:
        path = worktree / name
        if path.is_file() and secret_values:
            if path.stat().st_size > 5_000_000:
                raise ValueError('A changed file exceeds the secret inspection limit.')
            content = path.read_bytes()
            if any(secret in content for secret in secret_values):
                raise ValueError('The verified revision contains a configured secret value.')
    line_count = 0
    for record in git(*options, '--numstat', '-z', base, tree).split('\0'):
        if record:
            added, removed, _ = record.split('\t', 2)
            line_count += sum(int(value) for value in (added, removed) if value.isascii() and value.isdigit())
    if line_count > MAX_CHANGED_LINES:
        raise ValueError('The verified revision exceeds the changed-line limit.')
    return len(names)


def build_workspace_commit(root, source, expected, *, title, secret_values):
    """Return a host-only commit candidate. Caller owns the workspace lock."""
    root = Path(root)
    gitdir = root / 'git'
    values = tuple(value.encode('utf-8') for value in secret_values if value)
    with tempfile.TemporaryDirectory(prefix='publish-', dir=root) as staging:
        worktree = Path(staging) / 'tree'
        copy_workspace_revision(source, worktree, expected)
        env = _git_env(worktree)
        env['GIT_INDEX_FILE'] = os.fspath(Path(staging) / 'index')
        command = ['git', '-C', str(worktree), f'--git-dir={gitdir}', f'--work-tree={worktree}']

        def git(*args, stdin=None):
            return _run([*command, *args], env, stdin=stdin)

        width = len(expected.base_commit)
        tree = _index_tree(git, worktree, width)
        size = _check_changes(git, worktree, expected.base_commit, tree, values)
        commit = _object_id(git(
            '-c', 'user.name=AI Agents Platform',
            '-c', 'user.email=ai-agents-platform@users.noreply.github.com',
            '-c', 'commit.gpgSign=false', 'commit-tree', tree, '-p', expected.base_commit,
            stdin=title + '\n',
        ), width)
        identity = git('show', '-s', '--format=%T %P', commit).strip().split()
        if identity != [tree, expected.base_commit]:
            raise ValueError('The commit does not bind the verified tree and pinned base.')
        return WorkspaceCommit(commit, tree, size)
