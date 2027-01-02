"""Explicit single-tenant source maintenance, never an application startup hook.

Freeze blocks DML through database triggers, including already-open connections.
It cannot stop processes/DDL, protect a file against its OS owner, or activate PG.
"""
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .configuration_snapshot import MigrationConflict, canonical, digest
from .cutover_contracts import FrozenSource, FrozenWorkflowSource, parse_source_proof
from .operational_snapshot import operational_snapshot_on_connection
from .sqlite_cutover_guards import CONTROL_TABLE, extend_workflow_guards, guard_digest, initialize


def source_identity(path):
    stat = path.stat()
    return digest([str(path), stat.st_dev, stat.st_ino])


@contextmanager
def source_connection(source_path, *, write=False):
    path = Path(source_path).resolve(strict=True)
    identity = source_identity(path)
    connection = sqlite3.connect(path.as_uri() + ('?mode=rw' if write else '?mode=ro'), uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA busy_timeout=5000')
        if write:
            connection.create_function('platform_cutover_authorized', 0, lambda: 1)
            connection.execute('BEGIN IMMEDIATE')
        else:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('BEGIN')
        if source_identity(path) != identity:
            raise MigrationConflict('Source database identity changed.')
        yield connection, path, identity
        if source_identity(path) != identity:
            raise MigrationConflict('Source database identity changed.')
        if write:
            connection.commit()
    except sqlite3.Error:
        raise MigrationConflict('Source freeze operation failed; no successful receipt.') from None
    finally:
        connection.rollback()
        connection.close()


def control_row(connection):
    table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                               (CONTROL_TABLE,)).fetchone()
    if not table:
        return None
    rows = connection.execute(f'SELECT * FROM {CONTROL_TABLE}').fetchall()
    if len(rows) != 1:
        raise MigrationConflict('Source freeze control record is missing or ambiguous.')
    return rows[0]


def validate_control_identity(identity, row):
    if row['state'] not in {'FROZEN', 'THAWED'}:
        raise MigrationConflict('Unsupported source authority state.')
    proof = parse_source_proof(row['proof_json'])
    if (proof.organization_id != row['organization_id'] or proof.cutover_id != row['cutover_id'] or
            proof.frozen_by != row['frozen_by'] or
            proof.source_identity_sha256 != identity or proof.guards_sha256 != row['guards_sha256']):
        raise MigrationConflict('Source freeze receipt or guard integrity changed.')
    return proof


def validate_control(connection, identity, row):
    proof = validate_control_identity(identity, row)
    if proof.guards_sha256 != guard_digest(connection, proof.schema_version):
        raise MigrationConflict('Source freeze receipt or guard integrity changed.')
    return proof


def excluded_digest(connection, org, schema_version):
    rows = [dict(row) for row in connection.execute('SELECT * FROM platform_settings ORDER BY key LIMIT 10001')]
    if len(rows) > 10000:
        raise MigrationConflict('Global settings exceed source freeze bound.')
    if schema_version == 2:
        from .domain_history_archive import capture, guard_inventory
        domains = capture(connection, org)
        if any(domains.values()):
            return digest({'settings': rows, 'domains': digest(domains),
                           'guards': guard_inventory(connection)})
    return digest(rows)


def require_single_tenant_admin(connection, org, actor_id):
    organizations = connection.execute('SELECT id FROM organizations').fetchall()
    if len(organizations) != 1 or organizations[0]['id'] != org:
        raise MigrationConflict('Whole-file freeze requires exactly one organization.')
    standalone = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sandbox_runner_attempts'").fetchone()
    if standalone and connection.execute('SELECT 1 FROM sandbox_runner_attempts LIMIT 1').fetchone():
        raise MigrationConflict('Standalone Runner state requires recovery before whole-file freeze.')
    row = connection.execute("SELECT 1 FROM users WHERE organization_id=? AND id=? "
                             "AND role='ORG_ADMIN' AND status='ACTIVE'", (org, actor_id)).fetchone()
    if not row:
        raise PermissionError('Current personal source administrator required.')


def _snapshot(connection, org, schema_version, max_rows):
    if schema_version == 1:
        return operational_snapshot_on_connection(connection, org, max_rows=max_rows)
    from .workflow_history_snapshot import workflow_history_on_connection
    return workflow_history_on_connection(connection, org, max_rows=max_rows)


def freeze_source(source_path, org, actor_id, cutover_id, *, expected_sha256, max_rows=100000,
                  profile='operational-history', expected_domain_sha256=None):
    """Caller authenticates actor ID; source current role and final hash are checked.

    Writer lock is acquired before preview extraction. No importing facade, DDL
    fallback, default database or effect execution is performed.
    """
    if not isinstance(cutover_id, str) or not re.fullmatch('[0-9a-f]{32}', cutover_id):
        raise MigrationConflict('Exact cutover identity required.')
    profiles = {'operational-history': FrozenSource, 'workflow-history': FrozenWorkflowSource}
    receipt_class = profiles.get(profile) if isinstance(profile, str) else None
    if receipt_class is None:
        raise MigrationConflict('Unsupported source cutover profile.')
    schema_version = 1 if receipt_class is FrozenSource else 2
    with source_connection(source_path, write=True) as (connection, _, identity):
        require_single_tenant_admin(connection, org, actor_id)
        previous = control_row(connection)
        if previous:
            if previous['organization_id'] != org:
                raise MigrationConflict('Source freeze belongs to another organization.')
            proof = validate_control(connection, identity, previous)
            if proof.schema_version > schema_version:
                raise MigrationConflict('Source cutover profile cannot be downgraded.')
            if previous['state'] == 'FROZEN':
                if (proof.cutover_id != cutover_id or proof.snapshot_sha256 != expected_sha256 or
                        proof.schema_version != schema_version):
                    raise MigrationConflict('Another frozen source decision already exists.')
            elif proof.cutover_id == cutover_id:
                raise MigrationConflict('An aborted cutover identity cannot be reused.')
        snapshot = _snapshot(connection, org, schema_version, max_rows)
        if snapshot.sha256 != expected_sha256:
            raise MigrationConflict('Source changed after the approved preview.')
        if schema_version == 2:
            from .domain_history_archive import capture, guard_inventory
            domains = capture(connection, org)
            if (any(domains.values()) or expected_domain_sha256 is not None) and digest(domains) != expected_domain_sha256:
                raise MigrationConflict('Agent domain archive requires an exact reviewed preview.')
        if previous and previous['state'] == 'FROZEN':
            if proof.excluded_sha256 != excluded_digest(connection, org, schema_version):
                raise MigrationConflict('Excluded source settings changed after freeze.')
            return proof
        if not previous:
            initialize(connection, schema_version)
        elif proof.schema_version != schema_version:
            extend_workflow_guards(connection)
        if schema_version == 2:
            guard_inventory(connection, install=True)
        proof = receipt_class(organization_id=org, cutover_id=cutover_id,
            source_identity_sha256=identity, snapshot_sha256=snapshot.sha256,
            guards_sha256=guard_digest(connection, schema_version),
            excluded_sha256=excluded_digest(connection, org, schema_version),
            frozen_by=actor_id, frozen_at=int(time.time()))
        connection.execute(f'INSERT INTO {CONTROL_TABLE} '
            '(id,organization_id,cutover_id,state,proof_json,guards_sha256,frozen_by,updated_at) '
            "VALUES (1,?,?,'FROZEN',?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            'organization_id=excluded.organization_id,cutover_id=excluded.cutover_id,state=excluded.state,'
            'proof_json=excluded.proof_json,guards_sha256=excluded.guards_sha256,'
            'frozen_by=excluded.frozen_by,thawed_by=NULL,updated_at=excluded.updated_at',
            (org, cutover_id, proof.model_dump_json(), proof.guards_sha256, actor_id, proof.frozen_at))
        return proof


def inspect_frozen(source_path, org, *, max_rows=100000):
    with source_connection(source_path) as (connection, _, identity):
        row = control_row(connection)
        if row is None or row['state'] != 'FROZEN' or row['organization_id'] != org:
            raise MigrationConflict('Source is not frozen for this organization.')
        proof = validate_control(connection, identity, row)
        if (_snapshot(connection, org, proof.schema_version, max_rows).sha256 != proof.snapshot_sha256 or
                excluded_digest(connection, org, proof.schema_version) != proof.excluded_sha256):
            raise MigrationConflict('Frozen source content changed.')
        return proof


def thaw_aborted_source(source_path, org, actor_id, cutover_id, decisions):
    """Only a matching durable target ABORTED decision permits source writes.

    Concrete decisions.aborted holds its PG row/authority lock through this
    SQLite transaction. No caller boolean or source-only success claim suffices.
    """
    with decisions.aborted(org, cutover_id, actor_id) as target:
        with source_connection(source_path, write=True) as (connection, _, identity):
            row = control_row(connection)
            if row is None:
                raise MigrationConflict('Source freeze control is missing.')
            proof = validate_control(connection, identity, row)
            if canonical(target['source_proof']) != canonical(proof.model_dump()):
                raise MigrationConflict('Aborted target decision belongs to another source freeze.')
            if row['state'] != 'THAWED':
                connection.execute(f"UPDATE {CONTROL_TABLE} SET state='THAWED',thawed_by=?,updated_at=? WHERE id=1",
                                   (actor_id, int(time.time())))
            return {'source_state': 'THAWED', 'cutover_id': proof.cutover_id, 'dispatch_allowed': False}
