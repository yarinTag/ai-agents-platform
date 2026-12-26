"""Private, exact-scope native session checkpoints kept outside hosted containers."""
import hashlib
import json
import os
import stat
import uuid
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from integrations.workflow_secrets import _key
from runtime.file_lock import file_lease
from .session_wire import MAX_TRANSCRIPT, require_session_id, validate_transcript

CHECKPOINT_ROOT = 'PLATFORM_HOSTED_SESSION_ROOT'


def checkpoint_root():
    raw = os.getenv(CHECKPOINT_ROOT, '').strip()
    if not raw:
        return None
    root = Path(raw)
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise ValueError('Hosted session storage requires an absolute private directory without symlinks.')
        info = root.stat()
    except OSError:
        raise ValueError('The configured private hosted session directory is unavailable.') from None
    if not stat.S_ISDIR(info.st_mode) or (os.name != 'nt'
            and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise ValueError('Hosted session storage must be owned by the service with private permissions.')
    return root


def required_checkpoint_root():
    root = checkpoint_root()
    if root is None:
        raise ValueError('Configure private hosted session storage before enabling native checkpoints.')
    return root


def checkpoint_lease(root, task_id):
    digest = hashlib.sha256(task_id.encode()).hexdigest()
    return file_lease(root / (digest + '.lock'))


class SessionCheckpoint:
    def __init__(self, root, *, task_id, binding):
        self._key = _key()
        self._task = hashlib.sha256(task_id.encode()).hexdigest()
        self._path = root / (self._task + '.sealed')
        self._root, self._task_id = root, task_id
        self._binding = json.dumps(binding, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()

    def lease(self):
        return checkpoint_lease(self._root, self._task_id)

    def _aad(self, native_id):
        return b'hosted-checkpoint:v1:' + bytes.fromhex(self._task) + require_session_id(native_id).encode() + self._binding

    def load(self, native_id):
        try:
            fd = os.open(self._path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or self._path.is_symlink():
                    raise ValueError('Unexpected hosted checkpoint file.')
                data = stream.read(MAX_TRANSCRIPT + 29)
            if not 28 < len(data) <= MAX_TRANSCRIPT + 28:
                raise ValueError('Unexpected hosted checkpoint size.')
            payload = AESGCM(self._key).decrypt(data[:12], data[12:], self._aad(native_id))
            return validate_transcript(payload, native_id)
        except (OSError, InvalidTag):
            raise ValueError('Hosted checkpoint is unavailable for this task and context.') from None

    def commit(self, native_id, payload):
        validate_transcript(payload, native_id)
        nonce = os.urandom(12)
        sealed = nonce + AESGCM(self._key).encrypt(nonce, payload, self._aad(native_id))
        temporary = self._path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(sealed)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path)
            if os.name != 'nt':
                folder = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(folder)
                finally:
                    os.close(folder)
        finally:
            temporary.unlink(missing_ok=True)
