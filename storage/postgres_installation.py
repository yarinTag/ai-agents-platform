"""Explicit v5 activation, independent of staging. No SQLite execution fallback."""
from contextlib import contextmanager
import re

from .backend_selection import BackendSelectionError, make_postgres_connector
from .configuration_snapshot import MigrationConflict, digest
from .domain_history_archive import ORDER, archive, capture, verify_archive
from .postgres_cutover_decisions import PostgresWorkflowCutoverDecisions as Decisions
from .postgres_live_ports import PostgresLivePorts
from .sqlite_cutover_fence import CONTROL_TABLE, inspect_frozen, source_connection
from .workflow_history_spec import TABLES


def require_complete_inventory(connection):
    """Empty extensions are harmless. Never silently abandon a populated journal."""
    known = {table.name for table in TABLES} | {CONTROL_TABLE, 'platform_settings'} | set(ORDER)
    for name, in connection.execute("SELECT name FROM main.sqlite_master WHERE type='table'"):
        if name in known or name.lower().startswith('sqlite_'):
            continue
        quoted = '"' + name.replace('"', '""') + '"'
        if connection.execute(f'SELECT 1 FROM main.{quoted} LIMIT 1').fetchone():
            raise MigrationConflict('Populated source table outside v5 migration inventory: ' + name)


def require_restricted_role(cursor):
    cursor.execute("""SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=current_user
                      AND NOT rolsuper AND NOT rolbypassrls""")
    if not cursor.fetchone():
        raise BackendSelectionError('PostgreSQL role must enforce row-level security.')


def _check(config):
    if (config.backend != 'postgres' or config.profile != 'workflow-history'
            or not config.organization_id or type(config.recovery_epoch) is not int
            or config.recovery_epoch < 1 or not re.fullmatch('[a-f0-9]{32}', config.authority_decision_id or '')):
        raise BackendSelectionError('Exact PostgreSQL v5 installation authority required.')


def _decision(cursor, config, *, exclusive=False):
    org = config.organization_id
    Decisions.lock_source_authority(cursor, org, shared=not exclusive)
    cursor.execute("SELECT * FROM installation_cutover_decisions WHERE organization_id=%s AND state='STAGED'",
                   (org,))
    rows = cursor.fetchall()
    if len(rows) != 1 or rows[0]['cutover_id'] != config.authority_decision_id:
        raise BackendSelectionError('No unique matching staged source.')
    return Decisions._validate_row(rows[0], org, config.authority_decision_id)


def activate_target(config, source, *, actor_id, expected_revision, change_id, connect=None):
    """One-way operator action. Re-read frozen source and target before the first live write."""
    _check(config)
    if (type(expected_revision) is not int or expected_revision < 1
            or not isinstance(change_id, str) or not re.fullmatch('[A-Za-z0-9_.-]{1,128}', change_id)):
        raise ValueError('Reviewed change and exact staged revision required.')
    org = config.organization_id
    ports = PostgresLivePorts(connect or make_postgres_connector(config.target_dsn_file), config.namespace)
    with source_connection(source, write=True) as (local, _, _), ports.transaction(org) as cursor:
        require_restricted_role(cursor)
        row = _decision(cursor, config, exclusive=True)
        if row['revision'] != expected_revision or row.get('live_epoch') is not None:
            raise MigrationConflict('Cutover revision changed or already active.')
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
        Decisions.administrator(cursor, org, actor_id)
        require_complete_inventory(local)
        proof = inspect_frozen(source, org)
        if proof != Decisions._proof(row['source_proof_json']):
            raise MigrationConflict('Frozen source no longer matches the staged decision.')
        migration = Decisions.history_migration
        rows = migration.read_rows(cursor, org)
        migration.validate_rows(org, rows)
        if migration.snapshot_digest(org, rows) != proof.snapshot_sha256:
            raise MigrationConflict('Staged target changed before activation.')
        migration.finalize(cursor, org, rows, new_import=False)
        domains = capture(local, org)
        archive(cursor, org, config.authority_decision_id, domains)
        cursor.execute("""ALTER TABLE installation_cutover_decisions
            ADD COLUMN IF NOT EXISTS live_epoch BIGINT,
            ADD COLUMN IF NOT EXISTS live_change TEXT,
            ADD COLUMN IF NOT EXISTS live_actor TEXT,
            ADD COLUMN IF NOT EXISTS recovery_hold BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN IF NOT EXISTS domain_archive_sha256 TEXT""")
        cursor.execute("""ALTER TABLE installation_cutover_decisions ADD CONSTRAINT live_source_fence
            CHECK (live_epoch IS NULL OR (state='STAGED' AND live_epoch>0
                   AND live_actor IS NOT NULL AND live_change IS NOT NULL))""")
        cursor.execute("""UPDATE installation_cutover_decisions SET live_epoch=%s, live_change=%s,
            live_actor=%s, domain_archive_sha256=%s, revision=revision+1 WHERE organization_id=%s AND cutover_id=%s
            AND state='STAGED' AND revision=%s AND live_epoch IS NULL RETURNING revision""",
            (config.recovery_epoch, change_id, actor_id, digest(domains), org, config.authority_decision_id, expected_revision))
        updated = cursor.fetchone()
        if not updated:
            raise MigrationConflict('Lost activation authority.')
        ports._insert_audit(cursor, org, 'storage.target.activated', actor_id, 'cutover',
                            config.authority_decision_id, {'epoch': config.recovery_epoch, 'change': change_id})
        return updated['revision']


class InstalledPostgres(PostgresLivePorts):
    """Every domain operation keeps the decision lock until its database transaction ends."""
    def __init__(self, config, *, connect=None):
        _check(config)
        self.config = config
        super().__init__(connect or make_postgres_connector(config.target_dsn_file), config.namespace)

    @contextmanager
    def transaction(self, organization_id):
        if organization_id != self.config.organization_id:
            raise BackendSelectionError('Organization outside this installation.')
        with super().transaction(organization_id) as cursor:
            require_restricted_role(cursor)
            row = _decision(cursor, self.config)
            if (row.get('live_epoch') != self.config.recovery_epoch
                    or not row.get('live_actor') or not row.get('live_change')):
                raise BackendSelectionError('Installation has no current live recovery epoch.')
            yield cursor

    def ready(self):
        with self.transaction(self.config.organization_id) as cursor:
            row = _decision(cursor, self.config)
            verify_archive(cursor, self.config.organization_id, self.config.authority_decision_id,
                           row.get('domain_archive_sha256'))
        return True
