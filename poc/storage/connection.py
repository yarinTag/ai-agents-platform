"""SQLite connection ownership, transaction boundaries and self-healing lifecycle."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Iterator
import sqlite3

from .sqlite_cutover_guards import CONTROL_TABLE


class SourceAuthorityUnavailable(RuntimeError):
    """The application's configured or recorded source authority could not be verified."""


class ConnectionStore:
    def __init__(self, db_path, initialize_tables, *, external_authority=None):
        self.db_path = Path(db_path)
        self._initialize_tables = initialize_tables
        self._initializing_db = False
        self._cutover_sources = set()
        self._external_authority = external_authority
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def initialize(self):
        self._initializing_db = True
        try:
            self._initialize_tables()
        finally:
            self._initializing_db = False

    def _require_source_authority(self, conn, path, expected=None):
        reserved = conn.execute("SELECT 1 FROM sqlite_master WHERE name=? "
                                "OR name GLOB 'cutover_guard_*' LIMIT 1", (CONTROL_TABLE,)).fetchone()
        if not reserved:
            if expected is not None or path in self._cutover_sources:
                raise SourceAuthorityUnavailable('Previously observed source authority control is absent.')
            return
        self._cutover_sources.add(path)
        try:
            rows = conn.execute(f'SELECT id,organization_id,cutover_id,state,proof_json,guards_sha256,'
                                f'frozen_by,thawed_by FROM {CONTROL_TABLE} LIMIT 2').fetchall()
        except sqlite3.Error:
            raise SourceAuthorityUnavailable('Source authority control is unavailable.') from None
        if len(rows) != 1 or rows[0]['id'] != 1:
            raise SourceAuthorityUnavailable('Source authority control is missing or ambiguous.')
        row = rows[0]
        if row['state'] == 'FROZEN':
            raise SourceAuthorityUnavailable('SQLite source authority is frozen for cutover.')
        if row['state'] != 'THAWED' or not isinstance(row['thawed_by'], str) or not row['thawed_by'].strip():
            raise SourceAuthorityUnavailable('Source authority control has no confirmed thaw.')
        from .sqlite_cutover_fence import source_identity, validate_control_identity
        try:
            proof = validate_control_identity(source_identity(path.resolve(strict=True)), row)
        except (ValueError, OSError, IndexError):
            raise SourceAuthorityUnavailable('Source authority identity could not be verified.') from None
        if expected is not None and proof != expected:
            raise SourceAuthorityUnavailable('Local thaw differs from the durable target abort.')

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """
        Yield a database connection, then always close it.
        Recreate an ordinary missing database while retaining observed cutover fences.
        """
        path = self.db_path.absolute()
        authority = self._external_authority
        with (authority.authorize(path) if authority is not None else nullcontext(None)) as expected:
            with self._connect_local(path, expected) as conn:
                yield conn

    @contextmanager
    def _connect_local(self, path, expected):
        db_missing = not path.exists()
        if db_missing and (expected is not None or path in self._cutover_sources):
            raise SourceAuthorityUnavailable('Previously observed cutover source is missing.')
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if db_missing and not getattr(self, "_initializing_db", False):
            self.initialize()

        if expected is not None or path in self._cutover_sources:
            conn = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)
        else:
            conn = sqlite3.connect(path)
        try:
            # Enable foreign keys
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.row_factory = sqlite3.Row
            self._require_source_authority(conn, path, expected)
            # Enable WAL mode for better concurrent access
            conn.execute("PRAGMA journal_mode = WAL")
            if self._initializing_db:
                # Hold the same writer lock as source freeze through schema initialization.
                conn.execute("BEGIN IMMEDIATE")
                self._require_source_authority(conn, path, expected)
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()
        finally:
            conn.close()
