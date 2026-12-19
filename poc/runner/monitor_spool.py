"""Read an explicit private POSIX spool of independently signed observations."""
import hashlib
import os
import stat
from pathlib import Path
from threading import Lock

from pydantic import TypeAdapter

from .cleanup_evidence import SignedCleanupObservation
from .engine_start_evidence import SignedEngineStart
from .input_payload import canonical
from .monitor_evidence import MAX_MONITOR_BODY, MonitorScope

_PROOF = TypeAdapter(SignedEngineStart | SignedCleanupObservation)


def observation_filename(scope):
    scope = MonitorScope.model_validate(scope.model_dump())
    identity = [scope.organization_id, scope.installation_id, scope.attempt_id, scope.phase]
    return hashlib.sha256(canonical(identity)).hexdigest() + '.json'


class MonitorEvidenceSpool:
    """The independent collector publishes signed files by atomic replacement."""
    def __init__(self, root):
        if os.name != 'posix' or not Path(root).is_absolute():
            raise ValueError('The monitor requires an explicit absolute POSIX spool.')
        self._lock = Lock()
        self._fd = os.open(root, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
        metadata = os.fstat(self._fd)
        if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
            self.close()
            raise PermissionError('MONITOR_SPOOL_PERMISSIONS_INVALID')

    def close(self):
        with self._lock:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def __call__(self, scope):
        name = observation_filename(scope)
        with self._lock:
            if self._fd is None:
                raise PermissionError('MONITOR_SPOOL_CLOSED')
            fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self._fd)
        with os.fdopen(fd, 'rb') as source:
            initial = os.fstat(source.fileno())
            if (not stat.S_ISREG(initial.st_mode) or initial.st_uid != os.geteuid()
                    or initial.st_mode & 0o077 or initial.st_nlink != 1 or not 0 < initial.st_size <= MAX_MONITOR_BODY):
                raise PermissionError('MONITOR_FILE_INVALID')
            content = source.read(MAX_MONITOR_BODY + 1)
            final = os.fstat(source.fileno())
        if (len(content) != initial.st_size or initial.st_size != final.st_size
                or initial.st_mtime_ns != final.st_mtime_ns or initial.st_ctime_ns != final.st_ctime_ns):
            raise PermissionError('MONITOR_FILE_CHANGED')
        proof = _PROOF.validate_json(content)
        if canonical(proof.model_dump()) != content:
            raise PermissionError('MONITOR_FILE_INVALID')
        return proof
