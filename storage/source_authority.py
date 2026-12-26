"""Explicit deployment-owned external authority for an aborted SQLite cutover."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re

from .connection import SourceAuthorityUnavailable
from .execution_snapshot import json_value
from .postgres_cutover_decisions import PostgresCutoverDecisions, PostgresWorkflowCutoverDecisions

CONFIG_ENV = 'PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE'


class PostgresSourceAuthority:
    def __init__(self, decisions, organization_id, cutover_id, source_path):
        if (not isinstance(organization_id, str) or not organization_id.strip()
                or organization_id != organization_id.strip() or len(organization_id) > 200
                or not isinstance(cutover_id, str) or not re.fullmatch('[0-9a-f]{32}', cutover_id)):
            raise SourceAuthorityUnavailable('Explicit source organization and cutover identity required.')
        self.decisions = decisions
        self.organization_id = organization_id
        self.cutover_id = cutover_id
        self.source_path = Path(source_path).resolve()

    @contextmanager
    def authorize(self, path):
        if path.resolve() != self.source_path:
            raise SourceAuthorityUnavailable('Configured source authority belongs to a different database.')
        with ExitStack() as stack:
            try:
                proof = stack.enter_context(self.decisions.source_open(self.organization_id, self.cutover_id))
            except Exception:
                raise SourceAuthorityUnavailable('Durable target source authority is unavailable.') from None
            yield proof


def configured_source_authority(source_path):
    """Read the exact operator configuration; a configured but invalid gate denies startup."""
    if CONFIG_ENV not in os.environ:
        return None
    try:
        config_path = Path(os.environ[CONFIG_ENV])
        if not config_path.is_absolute():
            raise ValueError()
        config = json_value({'authority': config_path.read_text(encoding='utf-8')}, 'authority', dict)
        required = {'organization_id', 'cutover_id', 'namespace', 'source_path', 'target_dsn_file'}
        if set(config) not in (required, required | {'profile'}):
            raise ValueError()
        if any(not isinstance(value, str) or not value.strip() for value in config.values()):
            raise ValueError()
        configured_path, dsn_file = Path(config['source_path']), Path(config['target_dsn_file'])
        if (not configured_path.is_absolute() or not dsn_file.is_absolute()
                or configured_path.resolve() != Path(source_path).resolve()):
            raise ValueError()

        @contextmanager
        def connect():
            import psycopg2
            from psycopg2.extras import RealDictCursor
            dsn = dsn_file.read_text(encoding='utf-8').strip()
            if not dsn:
                raise ValueError('The external authority credential is missing.')
            connection = psycopg2.connect(dsn, connect_timeout=3, cursor_factory=RealDictCursor,
                                         options='-c default_transaction_read_only=on '
                                                 '-c statement_timeout=5000 -c lock_timeout=5000')
            try:
                with connection:
                    yield connection
            finally:
                connection.close()

        profile = config.get('profile', 'operational-history')
        decisions_class = {'operational-history': PostgresCutoverDecisions,
                           'workflow-history': PostgresWorkflowCutoverDecisions}.get(profile)
        if decisions_class is None:
            raise ValueError()
        decisions = decisions_class(connect, config['namespace'])
        return PostgresSourceAuthority(decisions, config['organization_id'],
                                       config['cutover_id'], configured_path)
    except (ValueError, OSError, TypeError, KeyError, RuntimeError):
        raise SourceAuthorityUnavailable('SQLite source authority configuration is invalid.') from None
