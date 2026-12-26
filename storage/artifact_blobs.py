"""Backend-only immutable local blobs; no runtime mounting or HTTP access.

The explicit root is owned exclusively by the backend OS account. Tenant and
content names are derived, never caller paths. Objects are durable before return.
"""
import hashlib
import os
import re
import secrets
from contextlib import contextmanager
from pathlib import Path


class BlobConflict(ValueError):
    pass


class LocalArtifactBlobs:
    MAX_BYTES = 16 * 1024 * 1024

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise BlobConflict('Blob root must not be a symlink.')

    @contextmanager
    def _directory(self, org, *, create=False):
        if not isinstance(org, str) or not org or org != org.strip():
            raise BlobConflict('Exact tenant required.')
        name = hashlib.sha256(org.encode()).hexdigest()
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        root = os.open(self.root, flags)
        directory = None
        try:
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=root)
                    os.fsync(root)
                except FileExistsError:
                    pass
            directory = os.open(name, flags, dir_fd=root)
            yield directory
        finally:
            if directory is not None:
                os.close(directory)
            os.close(root)

    @staticmethod
    def _digest(digest):
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise BlobConflict('Exact SHA256 required.')

    def put(self, org, content):
        if type(content) is not bytes or len(content) > self.MAX_BYTES:
            raise BlobConflict('Bounded byte content required.')
        digest = hashlib.sha256(content).hexdigest()
        with self._directory(org, create=True) as directory:
            temporary = '.staging-' + secrets.token_hex(16)
            created = False
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             os.O_NOFOLLOW, 0o600, dir_fd=directory)
                created = True
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, digest, src_dir_fd=directory,
                            dst_dir_fd=directory, follow_symlinks=False)
                except FileExistsError:
                    pass
                os.fsync(directory)
            finally:
                if created:
                    os.unlink(temporary, dir_fd=directory)
                    os.fsync(directory)
        self.read(org, digest, len(content))
        return digest

    def read(self, org, digest, size):
        self._digest(digest)
        if type(size) is not int or not 0 <= size <= self.MAX_BYTES:
            raise BlobConflict('Invalid blob size.')
        with self._directory(org) as directory:
            fd = os.open(digest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                import stat
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                    raise BlobConflict('Blob type or size mismatch.')
                content = stream.read(self.MAX_BYTES + 1)
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            raise BlobConflict('Blob checksum mismatch.')
        return content
