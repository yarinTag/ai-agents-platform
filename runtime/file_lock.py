"""Nonblocking local file leases for private Direct API sessions."""
import errno
import os
import stat
from contextlib import contextmanager


class LeaseBusyError(ValueError):
    """Another reader or writer currently owns the same session."""


@contextmanager
def file_lease(path):
    if path.is_symlink():
        raise ValueError('Session lock files must not be symbolic links.')
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError('Session lock must be a regular file.')
        if os.name == 'nt':
            import msvcrt

            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise LeaseBusyError('This session is already running. Wait before resuming.') from None
                raise
            try:
                yield
            finally:
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LeaseBusyError('This session is already running. Wait before resuming.') from None
            yield
    finally:
        os.close(descriptor)
