"""Pack or restore dependencies wholly inside the script container."""
import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import posixpath
from queue import Full, Queue
import re
import stat
import sys
import tarfile
import tempfile
from threading import Event, Thread
import zlib

MAX_BYTES = 128 * 1024 * 1024
MAX_TAR_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 64 * 1024
PREFETCH_BYTES = 256 * 1024
PREFETCH_BLOCKS = 4
GZIP_MAGIC = b'\x1f\x8b'
MAX_FILES = 25_000
MAX_LOCKFILE = 8 * 1024 * 1024
ROOT = Path('/tmp/platform-dependencies')
DIRECTORIES = {'npm': 'node_modules', 'python': '.venv'}
READ_FILE = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
INVALID_PATH_CHARACTERS = re.compile(r'[\x00-\x1f\x7f\\:]')
CREATE_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)


class ArchiveBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_BYTES:
            raise ValueError('Compressed dependency archive limit reached.')
        return super().write(data)


class ArchiveInput:
    """Bound the wire bytes without buffering the archive in the worker."""

    def __init__(self, source):
        self.source = source
        self.header = source.read(2)
        self.prefix = self.header
        self.remaining = MAX_BYTES - len(self.header)

    def read(self, size):
        prefix = self.prefix[:size]
        self.prefix = self.prefix[len(prefix):]
        # Fill each requested block so short pipe reads do not split the
        # decompressor's input into many small writes.
        data = self.source.read(min(size - len(prefix), self.remaining + 1))
        if len(data) > self.remaining:
            raise ValueError('Dependency archive wire limit reached.')
        self.remaining -= len(data)
        return prefix + data if prefix else data


class ArchivePrefetch:
    """Drain the bounded Docker pipe while the extractor works on earlier bytes."""

    def __init__(self, source):
        self.source = source
        self.queue = Queue(maxsize=PREFETCH_BLOCKS)
        self.stop = Event()
        self.thread = Thread(target=self._read_source, daemon=True)
        self.pending = memoryview(b'')
        self.eof = False

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=2)
        if self.thread.is_alive():
            raise RuntimeError('Dependency archive input did not settle.')

    def _publish(self, value):
        while not self.stop.is_set():
            try:
                self.queue.put(value, timeout=0.1)
                return True
            except Full:
                continue
        return False

    def _read_source(self):
        remaining = MAX_BYTES + 1
        try:
            while remaining and not self.stop.is_set():
                block = self.source.read(min(PREFETCH_BYTES, remaining))
                if not block:
                    break
                remaining -= len(block)
                if not self._publish(block):
                    return
        except Exception as error:
            self._publish(error)
        else:
            self._publish(None)

    def read(self, size):
        if not 0 <= size <= MAX_BYTES + 1:
            raise ValueError('Invalid dependency input read size.')
        result = bytearray()
        while len(result) < size:
            if not self.pending:
                if self.eof:
                    break
                block = self.queue.get()
                if block is None:
                    self.eof = True
                    break
                if isinstance(block, Exception):
                    self.eof = True
                    raise block
                self.pending = memoryview(block)
            count = min(size - len(result), len(self.pending))
            result.extend(self.pending[:count])
            self.pending = self.pending[count:]
        return bytes(result)


class BoundedTarReader:
    def __init__(self, stream):
        self.stream = stream
        self.position = 0

    def tell(self):
        return self.position

    def seek(self, position):
        if not self.position <= position <= MAX_TAR_BYTES:
            raise ValueError('Expanded dependency archive limit reached.')
        if position == self.position:
            return position
        if isinstance(self.stream, gzip.GzipFile):
            try:
                observed = self.stream.seek(position)
            except (OSError, EOFError, zlib.error) as exc:
                raise ValueError('Invalid compressed dependency archive.') from exc
            if observed != position:
                raise ValueError('Truncated dependency archive.')
            self.position = observed
            return observed
        while self.position < position:
            if not self.read(min(position - self.position, CHUNK_BYTES)):
                raise ValueError('Truncated dependency archive.')
        return self.position

    def read(self, size):
        if not 0 <= size <= CHUNK_BYTES:
            raise ValueError('Invalid dependency archive metadata size.')
        remaining = MAX_TAR_BYTES - self.tell()
        try:
            data = self.stream.read(min(size, remaining + 1))
        except (OSError, EOFError, zlib.error) as exc:
            raise ValueError('Invalid compressed dependency archive.') from exc
        if len(data) > remaining:
            raise ValueError('Expanded dependency archive limit reached.')
        self.position += len(data)
        return data


def _path(name):
    path = PurePosixPath(name)
    if (not name or len(name.encode()) > 1024 or INVALID_PATH_CHARACTERS.search(name) or path.is_absolute()
            or str(path) != name or not path.parts or any(part.casefold() in ('..', '.git') for part in path.parts)):
        raise ValueError('Invalid dependency path.')
    return path


def _link_target(name, target):
    if (not target or len(target.encode()) > 1024 or PurePosixPath(target).is_absolute() or '\\' in target
            or any(ord(char) < 32 or ord(char) == 127 for char in target)):
        raise ValueError('Invalid dependency link.')
    _path(posixpath.normpath(str(name.parent / target)))


def _validate_link(base, name, target):
    _link_target(name, target)
    resolved = (base / name).resolve(strict=True)
    if not resolved.is_relative_to(base) or resolved == base or not (resolved.is_file() or resolved.is_dir()):
        raise ValueError('Dependency link escapes its directory or has no target.')


def lock_digest_at(root, selected):
    *directories, name = _path(selected).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        for directory in directories:
            child = os.open(directory, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        with os.fdopen(os.open(name, READ_FILE, dir_fd=descriptor), 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError('Invalid lockfile.')
            value = handle.read(MAX_LOCKFILE + 1)
    finally:
        os.close(descriptor)
    if not 0 < len(value) <= MAX_LOCKFILE:
        raise ValueError('Invalid lockfile length.')
    return hashlib.sha256(value).hexdigest()


def verify_lock(repository, selected, digest):
    if (not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', repository)
            or lock_digest_at(Path('/workspace') / repository, selected) != digest):
        raise ValueError('Dependency lockfile changed during preparation.')


def pack(directory):
    if not directory.exists():
        return b''
    if directory.is_symlink() or not directory.is_dir() or directory.resolve() != directory:
        raise ValueError('Invalid dependency root.')
    buffer = ArchiveBuffer()
    count = 0
    with gzip.GzipFile(fileobj=buffer, mode='wb', compresslevel=1, mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode='w', format=tarfile.PAX_FORMAT) as archive:
        for root, directories, files in os.walk(directory, followlinks=False):
            for item in sorted(directories + files):
                path = Path(root) / item
                name = _path(path.relative_to(directory).as_posix())
                count += 1
                info = path.lstat()
                entry = tarfile.TarInfo(str(name))
                entry.mode = 0o700 if info.st_mode & stat.S_IXUSR else 0o600
                if count > MAX_FILES or archive.offset + max(info.st_size, 0) + 2048 > MAX_TAR_BYTES:
                    raise ValueError('Dependency archive limit reached.')
                if stat.S_ISDIR(info.st_mode):
                    entry.type = tarfile.DIRTYPE
                    archive.addfile(entry)
                elif stat.S_ISLNK(info.st_mode):
                    entry.linkname = os.readlink(path)
                    _validate_link(directory, name, entry.linkname)
                    entry.type = tarfile.SYMTYPE
                    archive.addfile(entry)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    if path.parent.resolve() != path.parent:
                        raise ValueError('Dependency path changed while packing.')
                    with os.fdopen(os.open(path, READ_FILE), 'rb') as handle:
                        observed = os.fstat(handle.fileno())
                        if ((observed.st_dev, observed.st_ino, observed.st_size) !=
                                (info.st_dev, info.st_ino, info.st_size) or not stat.S_ISREG(observed.st_mode)
                                or observed.st_nlink != 1):
                            raise ValueError('Dependency changed while packing.')
                        entry.size = info.st_size
                        archive.addfile(entry, handle)
                else:
                    raise ValueError('Unsupported dependency file.')
        archive.close()
        if compressed.tell() > MAX_TAR_BYTES:
            raise ValueError('Expanded dependency archive limit reached.')
    return buffer.getvalue() if count else b''


def restore(source, directory):
    wire = ArchiveInput(source)
    if not wire.header:
        return False
    try:
        if directory.exists() or directory.is_symlink():
            raise ValueError('Invalid dependency archive destination.')
        with tempfile.TemporaryDirectory(prefix='cache-restore-', dir=directory.parent) as parent:
            staging = Path(parent) / 'tree'
            staging.mkdir(mode=0o700)
            if wire.header == GZIP_MAGIC:
                with gzip.GzipFile(fileobj=wire, mode='rb') as stream:
                    extract_archive(BoundedTarReader(stream), staging)
            else:
                extract_archive(BoundedTarReader(wire), staging)
            staging.rename(directory)
    except (OSError, RuntimeError, ValueError, tarfile.TarError):
        # Consume a rejected cache entry so the sender can finish its bounded write.
        while wire.read(CHUNK_BYTES):
            pass
        raise
    return True


def ensure_archive_directory(staging, name, directories, visited):
    missing = []
    while name not in directories:
        if name in visited:
            raise ValueError('Dependency archive parent is not a directory.')
        missing.append(name)
        name = name.parent
    for directory in reversed(missing):
        (staging / directory).mkdir(mode=0o700)
        directories.add(directory)


def extract_archive(reader, staging):
    links, visited, allocated = {}, set(), 0
    directories = {PurePosixPath('.')}
    with tarfile.open(fileobj=reader, mode='r:') as archive:
        for entry in archive:
            name = _path(entry.name)
            is_directory = entry.isdir()
            if (name in visited or len(visited) >= MAX_FILES or entry.size < 0
                    or (name in directories and not is_directory)):
                raise ValueError('Invalid dependency archive member.')
            allocated += entry.size
            if allocated > MAX_TAR_BYTES or entry.sparse is not None:
                raise ValueError('Invalid dependency archive allocation.')
            ensure_archive_directory(staging, name if is_directory else name.parent, directories, visited)
            if entry.issym():
                _link_target(name, entry.linkname)
                links[name] = entry.linkname
            elif entry.isreg():
                target = staging / name
                mode = 0o700 if entry.mode & 0o100 else 0o600
                # Sparse members were rejected above. The parser has positioned
                # the bounded stream at the start of this contiguous payload.
                reader.seek(entry.offset_data)
                with os.fdopen(os.open(target, CREATE_FILE, mode), 'wb') as output:
                    remaining = entry.size
                    while remaining:
                        chunk = reader.read(min(remaining, CHUNK_BYTES))
                        if not chunk:
                            raise ValueError('Truncated dependency file.')
                        output.write(chunk)
                        remaining -= len(chunk)
            elif not is_directory:
                raise ValueError('Unsupported dependency archive member.')
            visited.add(name)
    while padding := reader.read(CHUNK_BYTES):
        if padding.strip(b'\0'):
            raise ValueError('Unexpected data after dependency archive.')
    if not visited:
        raise ValueError('Empty dependency archive.')
    for name, link in links.items():
        (staging / name).symlink_to(link)
    for name, link in links.items():
        _validate_link(staging, name, link)


def dependency_directory(kind):
    ROOT.mkdir(mode=0o700, exist_ok=True)
    if ROOT.is_symlink() or ROOT.resolve() != ROOT:
        raise ValueError('Invalid dependency cache directory.')
    info = ROOT.stat()
    if (not stat.S_ISDIR(info.st_mode) or os.name == 'posix'
            and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077)):
        raise ValueError('Dependency cache directory must be private to the script user.')
    return ROOT / DIRECTORIES[kind]


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == 'export':
    try:
        sys.stdout.buffer.write(pack(dependency_directory(sys.argv[2])))
    except (OSError, RuntimeError, ValueError, TypeError, tarfile.TarError):
        sys.exit('Dependency cache data could not be processed.')
