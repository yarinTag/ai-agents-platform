"""Materialize a shared workflow base from raw Git blobs without filters."""
import hashlib
import io
import re
import subprocess

from .repo_cache import initialize_private_checkout
from .shared_workspace_tree import _BASE, _MAX_BYTES, _MAX_ENTRIES, _MAX_FILE_BYTES, _path_bytes

_ENTRY = re.compile(r'(100644|100755) blob ([0-9a-f]+) +([0-9]+)')


def _inventory(output, width):
    entries, names, directories = [], set(), set()
    total = 0
    for record in output.split('\0'):
        if not record:
            continue
        header, _, name = record.partition('\t')
        match = _ENTRY.fullmatch(header)
        parts = tuple(name.split('/'))
        _path_bytes(parts)
        if (not name or parts in names or parts in directories or not match or len(match[2]) != width):
            raise ValueError('Shared Git base contains an unsupported or duplicate entry.')
        for length in range(1, len(parts)):
            directory = parts[:length]
            _path_bytes(directory)
            if directory in names:
                raise ValueError('Shared Git base has conflicting file and directory entries.')
            directories.add(directory)
        size = int(match[3])
        total += size
        if size > _MAX_FILE_BYTES or total > _MAX_BYTES or len(names) + len(directories) >= _MAX_ENTRIES:
            raise ValueError('Shared Git base exceeds file or inventory limits.')
        names.add(parts)
        entries.append((parts, int(match[1], 8) & 0o777, match[2], size))
    return entries


def populate_raw_git_tree(worktree, gitdir, commit, *, run, env):
    if not _BASE.fullmatch(commit):
        raise ValueError('Shared checkout requires an exact Git base commit.')
    command = ['git', f'--git-dir={gitdir}', f'--work-tree={worktree}']
    listing = run([*command, 'ls-tree', '-r', '-z', '-l', '--full-tree', commit], env)
    entries = _inventory(listing, len(commit))
    ids = ''.join(f'{oid}\n' for _, _, oid, _ in entries).encode('ascii')
    try:
        result = subprocess.run([*command, 'cat-file', '--batch'], input=ids, capture_output=True,
                                env=env, timeout=180, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Shared Git base blob reading timed out.') from exc
    if result.returncode:
        raise ValueError('Shared Git base blob reading failed.')
    stream = io.BytesIO(result.stdout)
    algorithm = 'sha1' if len(commit) == 40 else 'sha256'
    for parts, mode, oid, size in entries:
        if stream.readline(128) != f'{oid} blob {size}\n'.encode('ascii'):
            raise ValueError('Shared Git base returned unexpected object metadata.')
        payload = stream.read(size)
        digest = hashlib.new(algorithm, f'blob {size}\0'.encode('ascii'))
        digest.update(payload)
        if len(payload) != size or stream.read(1) != b'\n' or digest.hexdigest() != oid:
            raise ValueError('Shared Git base returned incorrect blob content.')
        destination = worktree.joinpath(*parts)
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with destination.open('xb') as handle:
            handle.write(payload)
        destination.chmod(mode)
    if stream.read(1):
        raise ValueError('Shared Git base returned additional objects.')


def materialize_shared_checkout(bare, worktree, gitdir, commit, branch, *, run, env):
    if branch is None:
        raise ValueError('Shared publication requires a branch as its base.')
    size = initialize_private_checkout(bare, worktree, gitdir, run=run, env=env)
    (worktree / '.git').unlink()
    populate_raw_git_tree(worktree, gitdir, commit, run=run, env=env)
    return size
