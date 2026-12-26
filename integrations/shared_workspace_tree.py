"""Canonical, bounded file-tree capture for shared workspace revisions."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat


_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_BASE = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')
_MAX_ENTRIES = 40_000
_MAX_DEPTH = 64
_MAX_BYTES = 128 * 1024 * 1024
_MAX_FILE_BYTES = 32 * 1024 * 1024
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class WorkspaceTree:
    base_commit: str
    digest: str
    files: int
    size: int


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _path_bytes(parts):
    component = parts[-1]
    if (not component or component in ('.', '..') or component.casefold() == '.git' or '\\' in component
            or any(ord(character) < 32 or ord(character) == 127 for character in component)):
        raise ValueError('Shared revision contains an unsupported path.')
    try:
        value = '/'.join(parts).encode('utf-8')
    except UnicodeError:
        raise ValueError('Shared revision paths must be UTF-8.') from None
    if len(value) > 4096 or len(parts) > _MAX_DEPTH:
        raise ValueError('Shared revision path exceeds its limits.')
    return value


def _copy_file(parent, name, expected, target, remaining):
    if expected.st_nlink != 1 or expected.st_size > min(_MAX_FILE_BYTES, remaining):
        raise ValueError('Shared revision contains linked or oversized file content.')
    descriptor = os.open(name, _FILE, dir_fd=parent)
    digest = hashlib.sha256()
    mode = 0o755 if expected.st_mode & stat.S_IXUSR else 0o644
    with os.fdopen(descriptor, 'rb') as reader:
        if _stamp(os.fstat(reader.fileno())) != _stamp(expected):
            raise ValueError('Shared revision input changed during capture.')
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open('xb') as writer:
            read = 0
            while chunk := reader.read(_CHUNK):
                read += len(chunk)
                if read > expected.st_size:
                    raise ValueError('Shared revision input grew during capture.')
                digest.update(chunk)
                writer.write(chunk)
            if read != expected.st_size or _stamp(os.fstat(reader.fileno())) != _stamp(expected):
                raise ValueError('Shared revision input changed during capture.')
        target.chmod(mode)
    return mode, digest.digest()


def capture_workspace_tree(source, destination, base_commit):
    """Copy a stopped writer's tree into a new host-only private directory.

    The caller owns staging, cleanup and atomic publication of the destination.
    The contract hashes every regular file, its canonical path and Git mode.
    Paths missing relative to the pinned base represent deletions.
    """
    if not _BASE.fullmatch(base_commit):
        raise ValueError('Shared revision requires an exact base commit.')
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    digest = hashlib.sha256(b'shared-workspace-tree-v1\0' + base_commit.encode('ascii') + b'\0')
    entries = files = size = 0
    root_device = None

    def visit(descriptor, parts=()):
        nonlocal entries, files, size
        initial = _stamp(os.fstat(descriptor))
        with os.scandir(descriptor) as listing:
            names = []
            for entry in listing:
                entries += 1
                if entries > _MAX_ENTRIES:
                    raise ValueError('Shared revision has too many entries.')
                names.append(entry.name)
        for name in sorted(names):
            path = (*parts, name)
            key = _path_bytes(path)
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if info.st_dev != root_device:
                raise ValueError('Shared revision cannot cross filesystem boundaries.')
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, _DIR, dir_fd=descriptor)
                try:
                    if _stamp(os.fstat(child)) != _stamp(info):
                        raise ValueError('Shared revision directory changed during capture.')
                    visit(child, path)
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode):
                mode, checksum = _copy_file(descriptor, name, info, destination.joinpath(*path), _MAX_BYTES - size)
                digest.update(len(key).to_bytes(4, 'big') + key)
                digest.update(mode.to_bytes(2, 'big') + info.st_size.to_bytes(8, 'big') + checksum)
                size += info.st_size
                files += 1
            else:
                raise ValueError('Shared revisions accept regular files and directories only.')
        if _stamp(os.fstat(descriptor)) != initial:
            raise ValueError('Shared revision directory changed during capture.')

    root = os.open(source, _DIR)
    try:
        root_device = os.fstat(root).st_dev
        visit(root)
    finally:
        os.close(root)
    return WorkspaceTree(base_commit, digest.hexdigest(), files, size)


def copy_workspace_revision(source, destination, expected):
    """Materialize an independent copy and verify it before handing it off."""
    snapshot = capture_workspace_tree(source, destination, expected.base_commit)
    if snapshot != expected:
        raise ValueError('Frozen workspace revision failed its integrity check.')
    return snapshot
