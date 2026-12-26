"""Bounded project-file reads and verifiable, relative-path content references."""
import hashlib
import os
import re
import stat
from itertools import islice
from pathlib import Path, PurePosixPath

from .context_references import reference
from .memory_access import field

MAX_BYTES = 1024 * 1024
FILE_FIELDS = {'kind', 'id', 'path', 'root', 'project_version', 'version'}


def project_root(project):
    root = Path(field(project, 'working_directory')).absolute()
    if root != root.resolve(strict=True) or not stat.S_ISDIR(os.lstat(root).st_mode):
        raise ValueError('Project context root must be canonical and link-free.')
    return root


def documentation_paths(project):
    root = project_root(project)
    for name in ('CLAUDE.md', 'README.md', 'ARCHITECTURE.md', 'GEMINI.md'):
        path = root / name
        try:
            if stat.S_ISREG(os.lstat(path).st_mode):
                yield path
        except OSError:
            continue
    directory = root / 'docs'
    try:
        if not stat.S_ISDIR(os.lstat(directory).st_mode):
            return
        with os.scandir(directory) as entries:
            found = 0
            for entry in islice(entries, 256):
                if entry.name.endswith('.md') and entry.is_file(follow_symlinks=False):
                    yield directory / entry.name
                    found += 1
                    if found == 5:
                        break
    except OSError:
        return


def _identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _components(root, relative):
    paths = [root]
    for part in PurePosixPath(relative).parts:
        paths.append(paths[-1] / part)
    snapshots = [os.lstat(path) for path in paths]
    if any(stat.S_ISLNK(info.st_mode) for info in snapshots):
        raise ValueError('Project context links are not readable.')
    if (any(not stat.S_ISDIR(info.st_mode) for info in snapshots[:-1])
            or not stat.S_ISREG(snapshots[-1].st_mode)):
        raise ValueError('Project context requires a regular file.')
    return paths, snapshots


def relative_path(value):
    if (not isinstance(value, str) or not value or '\\' in value or ':' in value
            or '\x00' in value or len(value.encode('utf-8')) > 1024):
        raise ValueError('Invalid project context path.')
    parts = value.split('/')
    if len(parts) > 64 or any(part in ('', '.', '..') for part in parts):
        raise ValueError('Invalid project context path.')
    return value


def read_project_file(project, path):
    """Return text and a reference from the same verified bounded file descriptor."""
    root = project_root(project)
    candidate = Path(path)
    if isinstance(path, str) and not candidate.is_absolute():
        relative_path(path)
    relative = candidate.relative_to(root).as_posix() if candidate.is_absolute() else candidate.as_posix()
    relative_path(relative)
    paths, before = _components(root, relative)
    if before[-1].st_size > MAX_BYTES:
        raise ValueError('Project context file exceeds its bound.')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    descriptor = os.open(paths[-1], flags)
    try:
        opened = os.fstat(descriptor)
        if _identity(opened) != _identity(before[-1]):
            raise ValueError('Project context file changed before reading.')
        data = bytearray()
        while len(data) <= MAX_BYTES:
            chunk = os.read(descriptor, min(65536, MAX_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_BYTES or _identity(opened) != _identity(os.fstat(descriptor)):
            raise ValueError('Project context file changed or exceeded its bound.')
        _, after = _components(root, relative)
        if any(_identity(left) != _identity(right) for left, right in zip(before, after)):
            raise ValueError('Project context path changed while reading.')
    finally:
        os.close(descriptor)
    if b'\x00' in data:
        raise ValueError('Project context requires text.')
    source = {'kind': 'file', 'id': field(project, 'id'), 'path': relative,
        'root': [before[0].st_dev, before[0].st_ino],
        'project_version': reference('project', project)['version'],
        'version': hashlib.sha256(data).hexdigest()}
    return data.decode('utf-8'), source


def file_current(project, source):
    if not isinstance(source, dict) or set(source) != FILE_FIELDS or source.get('kind') != 'file':
        return False
    if (not isinstance(source['root'], list) or len(source['root']) != 2
            or any(type(value) is not int for value in source['root'])
            or any(not isinstance(source[key], str) or not re.fullmatch('[0-9a-f]{64}', source[key])
                   for key in ('version', 'project_version'))):
        return False
    try:
        _, current = read_project_file(project, relative_path(source['path']))
        return current == source
    except (OSError, ValueError, TypeError, UnicodeError):
        return False
