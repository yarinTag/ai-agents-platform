"""Explicit v3 agent/task import, retaining archive-only workflow and task holds."""
import json

from . import agent_migration_spec as spec
from .agent_snapshot import recovery_reasons, snapshot_digest, validate_rows
from .configuration_snapshot import MigrationConflict
from .execution_postgres import ExecutionHistoryMigration


class AgentHistoryMigration(ExecutionHistoryMigration):
    tables = spec.TABLES
    references = spec.REFERENCES
    required = spec.REQUIRED
    uniques = spec.UNIQUES
    checks = spec.CHECKS
    format_version = 3
    scope = 'agent_task_history'
    schema_document = staticmethod(spec.schema_document)
    validate_rows = staticmethod(validate_rows)
    snapshot_digest = staticmethod(snapshot_digest)

    @classmethod
    def report_metadata(cls, rows):
        return {**super().report_metadata(rows), 'held_tasks': len(rows['task_runs'])}

    @classmethod
    def bootstrap(cls, cursor):
        super().bootstrap(cursor)
        cursor.execute('''CREATE TABLE IF NOT EXISTS task_recovery_holds (
            organization_id TEXT NOT NULL, task_id TEXT NOT NULL,
            source_sha256 TEXT NOT NULL, reasons_json TEXT NOT NULL,
            replay_allowed BOOLEAN NOT NULL DEFAULT FALSE CHECK (replay_allowed=FALSE),
            PRIMARY KEY (organization_id,task_id),
            FOREIGN KEY (organization_id,task_id)
                REFERENCES task_runs(organization_id,run_id))''')
        cursor.execute('ALTER TABLE task_recovery_holds ENABLE ROW LEVEL SECURITY')
        cursor.execute('ALTER TABLE task_recovery_holds FORCE ROW LEVEL SECURITY')
        cursor.execute("SELECT 1 FROM pg_policies WHERE schemaname=current_schema() "
                       "AND tablename='task_recovery_holds' AND policyname='history_tenant'")
        if not cursor.fetchone():
            cursor.execute('''CREATE POLICY history_tenant ON task_recovery_holds
                USING (organization_id=NULLIF(current_setting('app.current_org_id',true),''))
                WITH CHECK (organization_id=NULLIF(current_setting('app.current_org_id',true),''))''')

    @classmethod
    def finalize(cls, cursor, org, rows, *, new_import):
        super().finalize(cursor, org, rows, new_import=new_import)
        source_hash = cls.snapshot_digest(org, rows)
        expected = recovery_reasons(rows)
        cursor.execute('SELECT task_id,source_sha256,reasons_json,replay_allowed '
                       'FROM task_recovery_holds WHERE organization_id=%s', (org,))
        present = {row['task_id']: row for row in cursor.fetchall()}
        if set(present) - set(expected):
            raise MigrationConflict('Unexpected task recovery hold.')
        for task, reasons in expected.items():
            encoded = json.dumps(reasons, separators=(',', ':'))
            if task in present:
                row = present[task]
                if (row['source_sha256'], row['reasons_json'], row['replay_allowed']) != (
                        source_hash, encoded, False):
                    raise MigrationConflict('Task recovery hold changed.')
            else:
                if not new_import:
                    raise MigrationConflict('Task recovery hold is missing on import retry.')
                cursor.execute('INSERT INTO task_recovery_holds '
                    '(organization_id,task_id,source_sha256,reasons_json) VALUES (%s,%s,%s,%s)',
                    (org, task, source_hash, encoded))
