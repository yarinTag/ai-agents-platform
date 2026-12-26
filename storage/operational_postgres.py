"""Version 4 atomic import and sticky operational replay quarantine."""
import json

from . import operational_migration_spec as spec
from .agent_postgres import AgentHistoryMigration
from .configuration_snapshot import MigrationConflict
from .operational_snapshot import recovery_holds, snapshot_digest, validate_rows


class OperationalHistoryMigration(AgentHistoryMigration):
    tables = spec.TABLES
    references = spec.REFERENCES
    required = spec.REQUIRED
    uniques = spec.UNIQUES
    checks = spec.CHECKS
    format_version = 4
    scope = 'operational_history'
    schema_document = staticmethod(spec.schema_document)
    validate_rows = staticmethod(validate_rows)
    snapshot_digest = staticmethod(snapshot_digest)
    operational_holds = staticmethod(recovery_holds)

    @classmethod
    def report_metadata(cls, rows):
        return {**super().report_metadata(rows), 'held_operational_records': len(cls.operational_holds(rows))}

    @classmethod
    def bootstrap(cls, cursor):
        super().bootstrap(cursor)
        cursor.execute('''CREATE UNIQUE INDEX IF NOT EXISTS history_active_builder
            ON workflow_builder_jobs(department_id) WHERE status='GENERATING' ''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS operational_recovery_holds (
            organization_id TEXT NOT NULL REFERENCES organizations(id),
            source_table TEXT NOT NULL, record_key TEXT NOT NULL,
            source_sha256 TEXT NOT NULL, reasons_json TEXT NOT NULL,
            replay_allowed BOOLEAN NOT NULL DEFAULT FALSE CHECK (replay_allowed=FALSE),
            PRIMARY KEY (organization_id,source_table,record_key))''')
        cursor.execute('ALTER TABLE operational_recovery_holds ENABLE ROW LEVEL SECURITY')
        cursor.execute('ALTER TABLE operational_recovery_holds FORCE ROW LEVEL SECURITY')
        cursor.execute("SELECT 1 FROM pg_policies WHERE schemaname=current_schema() "
                       "AND tablename='operational_recovery_holds' AND policyname='history_tenant'")
        if not cursor.fetchone():
            cursor.execute('''CREATE POLICY history_tenant ON operational_recovery_holds
                USING (organization_id=NULLIF(current_setting('app.current_org_id',true),''))
                WITH CHECK (organization_id=NULLIF(current_setting('app.current_org_id',true),''))''')

    @classmethod
    def finalize(cls, cursor, org, rows, *, new_import):
        super().finalize(cursor, org, rows, new_import=new_import)
        source_hash, expected = cls.snapshot_digest(org, rows), cls.operational_holds(rows)
        cursor.execute('SELECT * FROM operational_recovery_holds WHERE organization_id=%s', (org,))
        present = {(row['source_table'], row['record_key']): row for row in cursor.fetchall()}
        if set(present) - set(expected):
            raise MigrationConflict('Unexpected operational recovery hold.')
        for (table, key), reasons in expected.items():
            encoded = json.dumps(reasons, separators=(',', ':'))
            row = present.get((table, key))
            if row:
                if (row['source_sha256'], row['reasons_json'], row['replay_allowed']) != (
                        source_hash, encoded, False):
                    raise MigrationConflict('Operational recovery hold changed.')
            else:
                if not new_import:
                    raise MigrationConflict('Operational recovery hold is missing on import retry.')
                cursor.execute('INSERT INTO operational_recovery_holds '
                    '(organization_id,source_table,record_key,source_sha256,reasons_json) '
                    'VALUES (%s,%s,%s,%s,%s)', (org, table, key, source_hash, encoded))
