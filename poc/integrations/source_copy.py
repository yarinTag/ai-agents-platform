"""Inactive private source preparation, never an agent mount or OS sandbox.

Only the trusted preparation OS account may access the parent/copy. File modes
do not isolate that account or prove read-only mounts, VM cleanup or readiness.
"""
import hashlib
import os
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from .gitlab_snapshot_contracts import GitLabSnapshot

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class SourceCopyError(RuntimeError):
    def __init__(self, code, *, path=None, identity=None):
        super().__init__(code)
        self.path, self.identity = path, identity


@contextmanager
def directory_at(root, parts):
    fd = os.dup(root)
    try:
        for part in parts:
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def identity(info):
    return info.st_dev, info.st_ino


def remove_contents(fd):
    """Private backend-owned copy only. Never follow links found during cleanup."""
    os.fchmod(fd, 0o700)
    for name in os.listdir(fd):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=fd)
            try:
                remove_contents(child)
            finally:
                os.close(child)
            os.rmdir(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)


class PreparedSourceCopy:
    """Private preparation handle. Never expose its path/fds through user APIs."""
    def __init__(self, snapshot, parent, current):
        self.snapshot = GitLabSnapshot.model_validate(snapshot.model_dump())
        self.snapshot_sha256 = hashlib.sha256(self.snapshot.opaque_bytes()).hexdigest()
        if not callable(current):
            raise TypeError('Explicit current source preparation authority required.')
        self.current = current
        self.parent_path = Path(parent).absolute()
        self._parent = self._root = None
        self._closed = False
        self._created = False
        self._files = {}
        self.name = 'source-' + secrets.token_hex(24)
        self.path = self.parent_path / self.name
        self._permit()
        try:
            self._parent = os.open(self.parent_path, DIRECTORY_FLAGS)
            info = os.fstat(self._parent)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise SourceCopyError('SOURCE_PARENT_NOT_PRIVATE')
            self._parent_identity = identity(info)
            os.mkdir(self.name, 0o700, dir_fd=self._parent)
            self._created = True
            self._root_identity = identity(os.stat(self.name, dir_fd=self._parent, follow_symlinks=False))
            self._root = os.open(self.name, DIRECTORY_FLAGS, dir_fd=self._parent)
            if identity(os.fstat(self._root)) != self._root_identity:
                raise SourceCopyError('SOURCE_COPY_IDENTITY_CHANGED')
            self._write()
            self.verify()
        except BaseException as error:
            try:
                self.close()
            except Exception:
                raise SourceCopyError('SOURCE_PREPARATION_CLEANUP_PENDING', path=self.path,
                                      identity=getattr(self, '_root_identity', None)) from None
            if not isinstance(error, Exception):
                raise
            if isinstance(error, SourceCopyError):
                raise
            raise SourceCopyError('SOURCE_PREPARATION_FAILED') from None

    def _permit(self):
        try:
            if self.current(self.snapshot.scope, self.snapshot.commit_sha, self.snapshot_sha256) is not True:
                raise ValueError()
        except Exception:
            raise SourceCopyError('CURRENT_SOURCE_PREPARATION_DENIED') from None

    def _write(self):
        directories = sorted((x.path for x in self.snapshot.tree if x.kind == 'tree'),
                             key=lambda path: (len(PurePosixPath(path).parts), path))
        for path in directories:
            self._permit()
            parts = PurePosixPath(path).parts
            with directory_at(self._root, parts[:-1]) as fd:
                os.mkdir(parts[-1], 0o700, dir_fd=fd)
        for value in self.snapshot.files:
            self._permit()
            parts = PurePosixPath(value.path).parts
            with directory_at(self._root, parts[:-1]) as fd:
                leaf = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                               0o600, dir_fd=fd)
                with os.fdopen(leaf, 'wb') as stream:
                    stream.write(value.content)
                    stream.flush()
                    os.fchmod(stream.fileno(), 0o400)
                    os.fsync(stream.fileno())
                    self._files[value.path] = identity(os.fstat(stream.fileno()))
                os.fsync(fd)
        for path in reversed(directories):
            with directory_at(self._root, PurePosixPath(path).parts) as fd:
                os.fchmod(fd, 0o500)
                os.fsync(fd)
        os.fchmod(self._root, 0o500)
        os.fsync(self._root)
        os.fsync(self._parent)

    def _check_root(self):
        with directory_at(self._parent, (self.name,)) as fd:
            if identity(os.fstat(fd)) != self._root_identity:
                raise SourceCopyError('SOURCE_COPY_IDENTITY_CHANGED')
        # Do not let the public local path silently refer to a replaced parent.
        fd = os.open(self.parent_path, DIRECTORY_FLAGS)
        try:
            info = os.fstat(fd)
            if (identity(info) != self._parent_identity or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise SourceCopyError('SOURCE_PARENT_IDENTITY_CHANGED')
        finally:
            os.close(fd)

    def verify(self):
        if self._closed:
            raise SourceCopyError('SOURCE_COPY_CLOSED')
        self._permit()
        try:
            self._check_root()
            expected = {'.': set()}
            for node in self.snapshot.tree:
                path = PurePosixPath(node.path)
                expected.setdefault(str(path.parent), set()).add(path.name)
                if node.kind == 'tree':
                    expected.setdefault(node.path, set())
            for path, names in expected.items():
                with directory_at(self._root, () if path == '.' else PurePosixPath(path).parts) as fd:
                    info = os.fstat(fd)
                    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o500 or set(os.listdir(fd)) != names:
                        raise SourceCopyError('SOURCE_DIRECTORY_CHANGED')
            for value in self.snapshot.files:
                parts = PurePosixPath(value.path).parts
                with directory_at(self._root, parts[:-1]) as parent:
                    fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                    with os.fdopen(fd, 'rb') as stream:
                        info = os.fstat(stream.fileno())
                        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                                or stat.S_IMODE(info.st_mode) != 0o400 or info.st_size != len(value.content)
                                or identity(info) != self._files[value.path]
                                or stream.read(len(value.content) + 1) != value.content):
                            raise SourceCopyError('SOURCE_FILE_CHANGED')
            self._permit()
            return dict(snapshot_sha256=self.snapshot_sha256, device=self._root_identity[0],
                        inode=self._root_identity[1], files=len(self.snapshot.files),
                        bytes=sum(len(value.content) for value in self.snapshot.files))
        except SourceCopyError:
            raise
        except Exception:
            raise SourceCopyError('SOURCE_COPY_VERIFICATION_FAILED') from None

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._created:
                if self._root is None:
                    self._root = os.open(self.name, DIRECTORY_FLAGS, dir_fd=self._parent)
                with directory_at(self._parent, (self.name,)) as fd:
                    if identity(os.fstat(fd)) != self._root_identity:
                        raise SourceCopyError('SOURCE_CLEANUP_IDENTITY_CHANGED')
                remove_contents(self._root)
                os.rmdir(self.name, dir_fd=self._parent)
                os.fsync(self._parent)
        except Exception:
            raise SourceCopyError('SOURCE_PREPARATION_CLEANUP_PENDING', path=self.path,
                                  identity=getattr(self, '_root_identity', None)) from None
        finally:
            for fd in (self._root, self._parent):
                if fd is not None:
                    os.close(fd)

    def __enter__(self):
        try:
            self.verify()
        except BaseException:
            # A failed __enter__ never invokes __exit__; retain no silent copy.
            self.close()
            raise
        return self

    def __exit__(self, *_):
        self.close()
