"""External durable storage backend selection and startup authority fencing."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from typing import Optional

from .connection import SourceAuthorityUnavailable
from .execution_snapshot import json_value
from .postgres_cutover_decisions import PostgresCutoverDecisions, PostgresWorkflowCutoverDecisions
from .source_authority import configured_source_authority

BACKEND_CONFIG_ENV = 'PLATFORM_STORAGE_BACKEND_CONFIG'
_NAMESPACE_RE = re.compile(r'^[a-z][a-z0-9_]{0,47}$')
_DECISION_RE = re.compile(r'^[0-9a-f]{32}$')
_MAX_CONFIG_BYTES = 65536
_MAX_DSN_BYTES = 4096
_PROFILES = {
    'operational-history': PostgresCutoverDecisions,
    'workflow-history': PostgresWorkflowCutoverDecisions,
}


class BackendSelectionError(RuntimeError):
    """Startup backend selection or authority verification failed closed."""


@dataclass(frozen=True)
class StorageBackendConfig:
    backend: str
    organization_id: Optional[str] = None
    recovery_epoch: int = 1
    authority_decision_id: Optional[str] = None
    namespace: Optional[str] = None
    target_dsn_file: Optional[Path] = None
    profile: str = 'workflow-history'


@dataclass(frozen=True)
class BackendAuthorityProof:
    backend: str
    organization_id: Optional[str]
    recovery_epoch: int
    authority_decision_id: Optional[str]
    namespace: Optional[str]


def _read_regular_text(path: Path, *, max_bytes: int, label: str) -> str:
    if not path.is_absolute():
        raise BackendSelectionError(f'{label} path must be absolute.')
    try:
        info = os.lstat(path)
    except OSError as error:
        raise BackendSelectionError(f'{label} cannot be accessed.') from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise BackendSelectionError(f'{label} must be a regular non-symlink file.')
    if info.st_size > max_bytes:
        raise BackendSelectionError(f'{label} exceeds maximum allowed size.')
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise BackendSelectionError(f'{label} cannot be read.') from error


def _validate_namespace(namespace: object) -> str:
    if (not isinstance(namespace, str) or not _NAMESPACE_RE.fullmatch(namespace)
            or namespace == 'public' or namespace.startswith('pg_')):
        raise BackendSelectionError('Dedicated PostgreSQL namespace is required.')
    return namespace


def _validate_org(org_id: object) -> str:
    if (not isinstance(org_id, str) or not org_id.strip()
            or org_id != org_id.strip() or len(org_id) > 200
            or any(ord(ch) < 32 for ch in org_id)):
        raise BackendSelectionError('Explicit organization_id is required.')
    return org_id


def _validate_decision_id(decision_id: object) -> str:
    if not isinstance(decision_id, str) or not _DECISION_RE.fullmatch(decision_id):
        raise BackendSelectionError('Exact 32-hex authority_decision_id is required.')
    return decision_id


def _validate_epoch(epoch: object) -> int:
    if type(epoch) is not int or epoch < 1:
        raise BackendSelectionError('Positive integer recovery_epoch is required.')
    return epoch


def resolve_storage_backend(source_path: Optional[Path] = None) -> StorageBackendConfig:
    """Parse and validate external startup storage backend selection; defaults to sqlite."""
    if BACKEND_CONFIG_ENV not in os.environ:
        if source_path is not None:
            try:
                configured_source_authority(source_path)
            except SourceAuthorityUnavailable as error:
                raise BackendSelectionError(str(error)) from error
        return StorageBackendConfig(backend='sqlite')
    raw_path = os.environ[BACKEND_CONFIG_ENV]
    text = _read_regular_text(Path(raw_path), max_bytes=_MAX_CONFIG_BYTES, label='Backend selection config')
    try:
        raw = json_value({'backend': text}, 'backend', dict)
    except (ValueError, TypeError) as error:
        raise BackendSelectionError('Storage backend configuration cannot be parsed as strict JSON.') from error

    backend = raw.get('backend')
    if backend == 'sqlite':
        allowed = {'backend', 'organization_id', 'recovery_epoch', 'authority_decision_id'}
        if set(raw) - allowed:
            raise BackendSelectionError('Unexpected fields in sqlite backend configuration.')
        org = _validate_org(raw['organization_id']) if 'organization_id' in raw else None
        epoch = _validate_epoch(raw.get('recovery_epoch', 1))
        decision = _validate_decision_id(raw['authority_decision_id']) if 'authority_decision_id' in raw else None
        if source_path is not None:
            try:
                configured_source_authority(source_path)
            except SourceAuthorityUnavailable as error:
                raise BackendSelectionError(str(error)) from error
        return StorageBackendConfig(
            backend='sqlite',
            organization_id=org,
            recovery_epoch=epoch,
            authority_decision_id=decision,
        )

    if backend == 'postgres':
        required = {'backend', 'organization_id', 'recovery_epoch', 'authority_decision_id',
                    'namespace', 'target_dsn_file'}
        if not required.issubset(raw) or set(raw) - (required | {'profile'}):
            raise BackendSelectionError('PostgreSQL backend config has missing or unexpected fields.')
        org = _validate_org(raw['organization_id'])
        epoch = _validate_epoch(raw['recovery_epoch'])
        decision = _validate_decision_id(raw['authority_decision_id'])
        namespace = _validate_namespace(raw['namespace'])
        profile = raw.get('profile', 'workflow-history')
        if profile not in _PROFILES:
            raise BackendSelectionError('Unsupported PostgreSQL authority profile.')
        dsn_raw = raw['target_dsn_file']
        if not isinstance(dsn_raw, str) or not dsn_raw.strip() or any(ord(ch) < 32 for ch in dsn_raw):
            raise BackendSelectionError('PostgreSQL target_dsn_file is required.')
        dsn_file = Path(dsn_raw)
        if not dsn_file.is_absolute():
            raise BackendSelectionError('PostgreSQL target_dsn_file must be an absolute path.')
        return StorageBackendConfig(
            backend='postgres',
            organization_id=org,
            recovery_epoch=epoch,
            authority_decision_id=decision,
            namespace=namespace,
            target_dsn_file=dsn_file,
            profile=profile,
        )

    raise BackendSelectionError('Unsupported storage backend selection.')


def make_postgres_connector(dsn_file: Path, *, read_only: bool = False):
    """Build a fail-closed psycopg2 connection context manager from a host regular DSN file."""
    @contextmanager
    def connect():
        import psycopg2
        from psycopg2.extras import RealDictCursor
        dsn = _read_regular_text(dsn_file, max_bytes=_MAX_DSN_BYTES, label='PostgreSQL DSN file').strip()
        if not dsn:
            raise BackendSelectionError('PostgreSQL DSN file is empty.')
        opts = '-c statement_timeout=5000 -c lock_timeout=5000'
        if read_only:
            opts = '-c default_transaction_read_only=on ' + opts
        try:
            connection = psycopg2.connect(dsn, connect_timeout=3, cursor_factory=RealDictCursor, options=opts)
        except Exception:
            raise BackendSelectionError('PostgreSQL connection failed.') from None
        try:
            with connection:
                yield connection
        finally:
            connection.close()
    return connect


def verify_active_authority(config: StorageBackendConfig, connect=None) -> BackendAuthorityProof:
    """Verify durable authority decision for the selected backend before accepting writes."""
    if config.backend == 'sqlite':
        return BackendAuthorityProof(
            backend='sqlite',
            organization_id=config.organization_id,
            recovery_epoch=config.recovery_epoch,
            authority_decision_id=None,
            namespace=None,
        )
    if config.backend != 'postgres':
        raise BackendSelectionError('Unsupported storage backend.')
    if connect is None:
        if config.target_dsn_file is None:
            raise BackendSelectionError('PostgreSQL target_dsn_file is required.')
        connect = make_postgres_connector(config.target_dsn_file, read_only=True)
    decisions_cls = _PROFILES[config.profile]
    decisions = decisions_cls(connect, config.namespace)
    try:
        with decisions.transaction(config.organization_id) as cursor:
            decisions.lock_source_authority(cursor, config.organization_id, shared=True)
            cursor.execute(
                """SELECT * FROM installation_cutover_decisions
                   WHERE organization_id = %s AND cutover_id = %s""",
                (config.organization_id, config.authority_decision_id),
            )
            row = decisions._validate_row(
                cursor.fetchone(), config.organization_id, config.authority_decision_id
            )
            if row is None or row['state'] != 'STAGED':
                raise BackendSelectionError('Active PostgreSQL authority decision is missing or not STAGED.')
            cursor.execute(
                """SELECT cutover_id FROM installation_cutover_decisions
                   WHERE organization_id = %s AND state = 'STAGED' AND cutover_id <> %s""",
                (config.organization_id, config.authority_decision_id),
            )
            if cursor.fetchone() is not None:
                raise BackendSelectionError('Conflicting STAGED authority decisions exist for organization.')
    except BackendSelectionError:
        raise
    except Exception:
        raise BackendSelectionError('Durable PostgreSQL authority verification failed.') from None
    return BackendAuthorityProof(
        backend='postgres',
        organization_id=config.organization_id,
        recovery_epoch=config.recovery_epoch,
        authority_decision_id=config.authority_decision_id,
        namespace=config.namespace,
    )
