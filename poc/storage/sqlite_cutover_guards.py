"""Fixed trigger inventory for a whole single-organization SQLite source freeze."""
from .configuration_snapshot import MigrationConflict, digest
from .operational_migration_spec import TABLES

CONTROL_TABLE = 'platform_authority_fence'
DATA_TABLES = tuple(sorted({table.name for table in TABLES} | {'platform_settings'}))


def data_tables(schema_version):
    if schema_version == 1:
        return DATA_TABLES
    if schema_version == 2:
        from .workflow_history_spec import TABLES as workflow_tables
        return tuple(sorted({table.name for table in workflow_tables} | {'platform_settings'}))
    raise MigrationConflict('Unsupported source freeze guard version.')


def statements(schema_version=1):
    result = {}
    for table in data_tables(schema_version):
        for event in ('INSERT', 'UPDATE', 'DELETE'):
            name = f'cutover_guard_{table}_{event.lower()}'
            result[name] = (f'CREATE TRIGGER {name} BEFORE {event} ON {table} '
                f"WHEN EXISTS(SELECT 1 FROM {CONTROL_TABLE} WHERE id=1 AND state='FROZEN') "
                "BEGIN SELECT RAISE(ABORT,'SOURCE_AUTHORITY_FROZEN'); END")
    for event in ('INSERT', 'UPDATE', 'DELETE'):
        name = f'cutover_guard_control_{event.lower()}'
        result[name] = (f'CREATE TRIGGER {name} BEFORE {event} ON {CONTROL_TABLE} '
            "WHEN COALESCE(platform_cutover_authorized(),0)<>1 "
            "BEGIN SELECT RAISE(ABORT,'SOURCE_FENCE_CONTROL_DENIED'); END")
    return result


def guard_digest(connection, schema_version=1):
    expected = set(statements(schema_version))
    records = [dict(row) for row in connection.execute(
        "SELECT name,tbl_name,sql FROM sqlite_master WHERE type='trigger' "
        "AND name GLOB 'cutover_guard_*' ORDER BY name")]
    if {row['name'] for row in records} != expected:
        raise MigrationConflict('Source freeze trigger inventory changed.')
    # Bind actual stored SQL instead of assuming SQLite preserves DDL formatting.
    protected_tables = {*data_tables(schema_version), CONTROL_TABLE}
    tables = [dict(row) for row in connection.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name")
        if row['name'] in protected_tables]
    if {row['name'] for row in tables} != protected_tables:
        raise MigrationConflict('Source freeze table inventory changed.')
    return digest({'triggers': records, 'tables': tables})


def initialize(connection, schema_version=1):
    existing = connection.execute("SELECT name FROM sqlite_master WHERE name GLOB 'cutover_guard_*'").fetchone()
    if existing:
        raise MigrationConflict('Reserved source freeze objects already exist.')
    connection.execute(f'''CREATE TABLE {CONTROL_TABLE} (
        id INTEGER PRIMARY KEY CHECK(id=1), organization_id TEXT NOT NULL,
        cutover_id TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('FROZEN','THAWED')),
        proof_json TEXT NOT NULL, guards_sha256 TEXT NOT NULL,
        frozen_by TEXT NOT NULL, thawed_by TEXT, updated_at INTEGER NOT NULL)''')
    for statement in statements(schema_version).values():
        connection.execute(statement)


def extend_workflow_guards(connection):
    """Extend only a verified previous, thawed v1 inventory inside its writer transaction."""
    guard_digest(connection, 1)
    previous = statements(1)
    for name, statement in statements(2).items():
        if name not in previous:
            connection.execute(statement)
