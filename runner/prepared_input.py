"""Disposable host-only input staging. The staged object is never a Job mount."""
import json
import os
import stat
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .input_payload import MAX_INPUT_BYTES, verify_input_payload
from .models import validate_plan

_NONCE_BYTES = 12
_SEALED_OVERHEAD = _NONCE_BYTES + 16


class PreparedInputError(RuntimeError):
    """Categorical failure without local paths, input bytes or credentials."""


@dataclass(frozen=True)
class InputReadback:
    plan_sha256: str
    input_sha256: str
    size: int


class PreparedRunnerInput:
    """Encrypted temporary file retained only while the private host handle lives."""

    def __init__(self, plan, installation_id, payload, parent, current):
        if not callable(current):
            raise TypeError('A current input authority callback is required.')
        self._plan = validate_plan(plan)
        self._installation = installation_id
        self._plan_sha256 = self._plan.fingerprint()
        self._current = current
        self._lock = threading.Lock()
        self._file = None
        self._cipher = None
        self._size = len(payload) if type(payload) is bytes else 0
        inventory = verify_input_payload(self._plan, installation_id, payload)
        self._permit(inventory)
        try:
            directory = Path(parent)
            if not directory.is_absolute() or directory.resolve(strict=True) != directory or not directory.is_dir():
                raise PreparedInputError('INPUT_STAGE_DIRECTORY_UNAVAILABLE')
            self._cipher = AESGCM(AESGCM.generate_key(bit_length=256))
            self._aad = json.dumps([self._plan_sha256, installation_id], separators=(',', ':')).encode()
            nonce = os.urandom(_NONCE_BYTES)
            encrypted = nonce + self._cipher.encrypt(nonce, payload, self._aad)
            self._file = tempfile.TemporaryFile(mode='w+b', dir=directory)
            if self._file.write(encrypted) != len(encrypted):
                raise PreparedInputError('INPUT_STAGE_WRITE_INCOMPLETE')
            self._file.flush()
            os.fsync(self._file.fileno())
            info = os.fstat(self._file.fileno())
            self._identity = (info.st_dev, info.st_ino)
            self.verify()
        except BaseException as error:
            self.close()
            if isinstance(error, OSError):
                raise PreparedInputError('INPUT_STAGE_WRITE_FAILED') from None
            raise

    def _permit(self, inventory):
        if self._current(inventory) is not True:
            raise PreparedInputError('CURRENT_STAGED_INPUT_AUTHORITY_DENIED')

    def verify(self):
        """Read and decrypt from the file, verify bytes, then check current sources."""
        return self._with_verified_bytes(
            lambda payload, _: InputReadback(self._plan_sha256, self._plan.input_sha256, len(payload)))

    def _with_verified_bytes(self, use):
        """Pass the checked bytes only to an internal host delivery operation."""
        with self._lock:
            if self._file is None:
                raise PreparedInputError('INPUT_STAGE_CLOSED')
            try:
                info = os.fstat(self._file.fileno())
                expected_size = self._size + _SEALED_OVERHEAD
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1
                        or (info.st_dev, info.st_ino) != self._identity or info.st_size != expected_size):
                    raise PreparedInputError('INPUT_STAGE_FILE_CHANGED')
                self._file.seek(0)
                sealed = self._file.read(MAX_INPUT_BYTES + _SEALED_OVERHEAD + 1)
                if len(sealed) != expected_size:
                    raise PreparedInputError('INPUT_STAGE_FILE_CHANGED')
                payload = self._cipher.decrypt(sealed[:_NONCE_BYTES], sealed[_NONCE_BYTES:], self._aad)
            except (InvalidTag, OSError):
                raise PreparedInputError('INPUT_STAGE_READBACK_FAILED') from None
            inventory = verify_input_payload(self._plan, self._installation, payload)
            self._permit(inventory)
            return use(payload, inventory)

    def close(self):
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                except OSError:
                    raise PreparedInputError('INPUT_STAGE_CLEANUP_UNCONFIRMED') from None
                finally:
                    self._file = self._cipher = None

    def __enter__(self):
        try:
            self.verify()
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()
