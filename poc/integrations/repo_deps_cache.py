"""Bounded encrypted storage for dependency archives produced by a sandbox."""
from dataclasses import dataclass, field
from pathlib import Path
import base64
import binascii
import hashlib
import json
import os
import re
import stat
import tempfile
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from runtime.file_lock import file_lease
from .tool_definitions import ToolAccessError

MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_ENTRY_BYTES = MAX_ARCHIVE_BYTES + 28
_TTL_SECONDS = 7 * 86400
_ENTRIES = 8
_ENTRY = re.compile(r'[0-9a-f]{64}\.enc')
KEY_ENV = 'PLATFORM_REPO_DEPS_CACHE_KEY'


def deployment_key():
    try:
        key = base64.b64decode(os.getenv(KEY_ENV, ''), validate=True)
        if len(key) == 32:
            return key
    except (binascii.Error, ValueError):
        pass
    raise ToolAccessError(f'{KEY_ENV} must be configured as base64 of 32 random bytes.')


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or os.name == 'posix' and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise ToolAccessError('Dependency cache directory must be private to the backend.')


@dataclass(frozen=True)
class DependencyCache:
    directory: Path
    aad: bytes
    key: bytes = field(repr=False)

    @classmethod
    def for_step(cls, db, workflow, step_key, identity):
        scope = (workflow.organization_id, workflow.department_id, workflow.id)
        if not all(scope):
            raise ToolAccessError('Dependency caching requires a tenant, department and workflow.')
        root = Path(db.db_path).resolve().parent / 'repo_dependency_cache'
        tenant = hashlib.sha256(_canonical(scope)).hexdigest()
        aad = _canonical(['workflow-dependency-cache:v1', scope, workflow.revision, step_key, identity])
        return cls(root / tenant, aad, deployment_key())

    @property
    def path(self):
        return self.directory / (hashlib.sha256(self.aad).hexdigest() + '.enc')

    def restore(self):
        try:
            _private_directory(self.directory.parent)
            _private_directory(self.directory)
            if self.path.is_symlink():
                return None
            descriptor = os.open(self.path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
            with os.fdopen(descriptor, 'rb') as handle:
                info = os.fstat(handle.fileno())
                if (not stat.S_ISREG(info.st_mode) or not 28 < info.st_size <= MAX_ENTRY_BYTES
                        or time.time() - info.st_mtime > _TTL_SECONDS):
                    return None
                payload = handle.read(info.st_size + 1)
            if len(payload) != info.st_size:
                return None
            return AESGCM(self.key).decrypt(payload[:12], memoryview(payload)[12:], self.aad)
        except (OSError, InvalidTag):
            return None

    def save(self, archive):
        if not 0 < len(archive) <= MAX_ARCHIVE_BYTES:
            return False
        _private_directory(self.directory.parent)
        _private_directory(self.directory)
        nonce = os.urandom(12)
        with file_lease(self.directory / '.publish.lock'):
            payload = AESGCM(self.key).encrypt(nonce, archive, self.aad)
            with tempfile.NamedTemporaryFile(mode='wb', dir=self.directory, prefix='.pending-', delete=False) as handle:
                pending = Path(handle.name)
                try:
                    handle.write(nonce)
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                except BaseException:
                    handle.close()
                    pending.unlink(missing_ok=True)
                    raise
            try:
                os.replace(pending, self.path)
            finally:
                pending.unlink(missing_ok=True)
            entries = sorted((item for item in self.directory.iterdir()
                              if _ENTRY.fullmatch(item.name) and item != self.path and not item.is_symlink()),
                             key=lambda item: item.stat().st_mtime, reverse=True)
            for index, entry in enumerate(entries):
                if index >= _ENTRIES - 1 or time.time() - entry.stat().st_mtime > _TTL_SECONDS:
                    entry.unlink(missing_ok=True)
            for pending in self.directory.glob('.pending-*'):
                if not pending.is_symlink() and pending.is_file() and time.time() - pending.stat().st_mtime > 3600:
                    pending.unlink(missing_ok=True)
        return True
