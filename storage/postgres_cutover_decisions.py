"""Durable staged/aborted cutover decisions; never permission to activate a runtime."""
import json
from contextlib import contextmanager

from .configuration_snapshot import MigrationConflict, canonical, digest
from .cutover_contracts import FrozenSource, FrozenWorkflowSource, parse_source_proof
from .operational_postgres import OperationalHistoryMigration
from .workflow_history_postgres import WorkflowHistoryMigration
from .postgres_identity import load_actor
from .postgres_operational_history import PostgresOperationalHistory
from .sqlite_cutover_fence import inspect_frozen


class PostgresCutoverDecisions(PostgresOperationalHistory):
    history_migration = OperationalHistoryMigration
    proof_class = FrozenSource

    @classmethod
    def _proof(cls, value):
        proof = parse_source_proof(value)
        if type(proof) is not cls.proof_class:
            raise MigrationConflict('Frozen source profile differs from the target history profile.')
        return proof

    @staticmethod
    def lock_source_authority(cursor, org, *, shared=False):
        if shared:
            cursor.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended("
                           "'source-cutover:' || current_schema() || ':' || %s,0))", (org,))
        else:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended("
                           "'source-cutover:' || current_schema() || ':' || %s,0))", (org,))

    @staticmethod
    def administrator(cursor, org, actor_id):
        actor = load_actor(cursor, org, actor_id)
        if not actor.admin:
            raise PermissionError('Current personal target administrator required.')

    def initialize(self, org, actor_id):
        """Explicit control-schema addition inside the signature-validated history namespace."""
        with self.transaction(org) as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('configuration-schema:' || current_schema(),0))")
            self.lock_source_authority(cursor, org)
            cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
            self.administrator(cursor, org, actor_id)
            cursor.execute('''CREATE TABLE IF NOT EXISTS installation_cutover_decisions (
                organization_id TEXT NOT NULL REFERENCES organizations(id), cutover_id TEXT NOT NULL,
                source_proof_json TEXT NOT NULL, source_proof_sha256 TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('STAGED','ABORTED')),
                revision BIGINT NOT NULL CHECK(revision>0), recorded_by TEXT NOT NULL,
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                staged_by TEXT, staged_at TIMESTAMPTZ, aborted_by TEXT, aborted_at TIMESTAMPTZ,
                CHECK(state<>'STAGED' OR (staged_by IS NOT NULL AND staged_at IS NOT NULL)),
                CHECK(state<>'ABORTED' OR (aborted_by IS NOT NULL AND aborted_at IS NOT NULL)),
                PRIMARY KEY(organization_id,cutover_id))''')
            cursor.execute('ALTER TABLE installation_cutover_decisions ENABLE ROW LEVEL SECURITY')
            cursor.execute('ALTER TABLE installation_cutover_decisions FORCE ROW LEVEL SECURITY')
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS cutover_single_staged "
                           "ON installation_cutover_decisions(organization_id) WHERE state='STAGED'")
            cursor.execute("SELECT 1 FROM pg_policies WHERE schemaname=current_schema() "
                "AND tablename='installation_cutover_decisions' AND policyname='cutover_tenant'")
            if not cursor.fetchone():
                cursor.execute('''CREATE POLICY cutover_tenant ON installation_cutover_decisions
                    USING (organization_id=NULLIF(current_setting('app.current_org_id',true),''))
                    WITH CHECK (organization_id=NULLIF(current_setting('app.current_org_id',true),''))''')

    @classmethod
    def _validate_row(cls, row, org, cutover_id):
        if row:
            if row['state'] not in {'STAGED', 'ABORTED'}:
                raise MigrationConflict('Unsupported cutover state cannot be aborted or replayed.')
            fields = ('staged_by', 'staged_at') if row['state'] == 'STAGED' else ('aborted_by', 'aborted_at')
            if any(row[field] is None for field in fields):
                raise MigrationConflict('Cutover decision actor evidence is missing.')
            proof = cls._proof(row['source_proof_json'])
            if (proof.organization_id != org or proof.cutover_id != cutover_id or
                    digest(proof.model_dump()) != row['source_proof_sha256']):
                raise MigrationConflict('Cutover source receipt integrity changed.')
        return row

    @classmethod
    def _row(cls, cursor, org, cutover_id):
        cursor.execute('SELECT * FROM installation_cutover_decisions '
                       'WHERE organization_id=%s AND cutover_id=%s FOR UPDATE', (org, cutover_id))
        return cls._validate_row(cursor.fetchone(), org, cutover_id)

    @contextmanager
    def source_open(self, org, cutover_id):
        """Hold the external source-open decision for one local connection."""
        with self.transaction(org) as cursor:
            self.lock_source_authority(cursor, org, shared=True)
            cursor.execute('SELECT * FROM installation_cutover_decisions '
                           'WHERE organization_id=%s AND cutover_id=%s', (org, cutover_id))
            row = self._validate_row(cursor.fetchone(), org, cutover_id)
            if row is None or row['state'] != 'ABORTED':
                raise MigrationConflict('Durable target abort required for application source access.')
            cursor.execute("SELECT 1 FROM installation_cutover_decisions WHERE organization_id=%s AND state='STAGED'",
                           (org,))
            if cursor.fetchone():
                raise MigrationConflict('An active staged cutover fences the application source.')
            yield self._proof(row['source_proof_json'])

    @classmethod
    def _report(cls, row):
        proof = cls._proof(row['source_proof_json'])
        return {'cutover_id': row['cutover_id'], 'state': row['state'], 'revision': row['revision'],
                'snapshot_sha256': proof.snapshot_sha256, 'activation_allowed': False}

    def stage(self, org, source_path, actor_id, *, max_rows=100000):
        """Read actual frozen source and reverify target rows/holds, not caller flags."""
        with self.transaction(org) as cursor:
            self.lock_source_authority(cursor, org)
            cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
            self.administrator(cursor, org, actor_id)
            proof = inspect_frozen(source_path, org, max_rows=max_rows)
            if type(proof) is not self.proof_class:
                raise MigrationConflict('Frozen source profile differs from the target history profile.')
            cursor.execute('SELECT source_sha256,format_version FROM configuration_migration_runs '
                           'WHERE organization_id=%s FOR SHARE', (org,))
            imported = cursor.fetchone()
            if not imported or (imported['source_sha256'], imported['format_version']) != (
                    proof.snapshot_sha256, self.history_migration.format_version):
                raise MigrationConflict('Frozen source and imported operational receipt differ.')
            rows = self.history_migration.read_rows(cursor, org)
            self.history_migration.validate_rows(org, rows)
            if self.history_migration.snapshot_digest(org, rows) != proof.snapshot_sha256:
                raise MigrationConflict('Target changed after operational import.')
            self.history_migration.finalize(cursor, org, rows, new_import=False)
            previous = self._row(cursor, org, proof.cutover_id)
            if previous:
                if previous['state'] != 'STAGED' or previous['source_proof_json'] != canonical(proof.model_dump()):
                    raise MigrationConflict('Cutover identity is aborted or bound to another source.')
                return self._report(previous)
            cursor.execute("SELECT 1 FROM installation_cutover_decisions WHERE organization_id=%s AND state='STAGED'",
                           (org,))
            if cursor.fetchone():
                raise MigrationConflict('Another source cutover is already staged.')
            cursor.execute('INSERT INTO installation_cutover_decisions '
                '(organization_id,cutover_id,source_proof_json,source_proof_sha256,state,revision,recorded_by,staged_by,staged_at) '
                "VALUES (%s,%s,%s,%s,'STAGED',1,%s,%s,CURRENT_TIMESTAMP) RETURNING *",
                (org, proof.cutover_id, canonical(proof.model_dump()), digest(proof.model_dump()), actor_id, actor_id))
            return self._report(cursor.fetchone())

    def record_abort(self, org, source_path, actor_id, *, max_rows=100000):
        """Abort a frozen attempt even when target row/hold verification failed.

        Current target identity/schema must remain available. The immutable abort
        prevents this cutover ID ever becoming STAGED; it does not repair data.
        """
        with self.transaction(org) as cursor:
            self.lock_source_authority(cursor, org)
            cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
            self.administrator(cursor, org, actor_id)
            proof = inspect_frozen(source_path, org, max_rows=max_rows)
            if type(proof) is not self.proof_class:
                raise MigrationConflict('Frozen source profile differs from the target history profile.')
            previous = self._row(cursor, org, proof.cutover_id)
            if previous:
                if previous.get('live_epoch') is not None:
                    raise MigrationConflict('An active target cannot be aborted.')
                if previous['source_proof_json'] != canonical(proof.model_dump()):
                    raise MigrationConflict('Cutover abort belongs to another frozen source.')
                if previous['state'] == 'ABORTED':
                    return self._report(previous)
                cursor.execute("UPDATE installation_cutover_decisions SET state='ABORTED',revision=revision+1,"
                    'aborted_by=%s,aborted_at=CURRENT_TIMESTAMP WHERE organization_id=%s AND cutover_id=%s RETURNING *',
                    (actor_id, org, proof.cutover_id))
            else:
                cursor.execute('INSERT INTO installation_cutover_decisions '
                    '(organization_id,cutover_id,source_proof_json,source_proof_sha256,state,revision,recorded_by,aborted_by,aborted_at) '
                    "VALUES (%s,%s,%s,%s,'ABORTED',1,%s,%s,CURRENT_TIMESTAMP) RETURNING *",
                    (org, proof.cutover_id, canonical(proof.model_dump()), digest(proof.model_dump()), actor_id, actor_id))
            return self._report(cursor.fetchone())

    def abort(self, org, cutover_id, expected_revision, actor_id):
        if type(expected_revision) is not int or expected_revision < 1:
            raise MigrationConflict('Exact cutover revision required.')
        with self.transaction(org) as cursor:
            self.lock_source_authority(cursor, org)
            cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
            self.administrator(cursor, org, actor_id)
            row = self._row(cursor, org, cutover_id)
            if row is None:
                raise MigrationConflict('Cutover decision is missing.')
            if row.get('live_epoch') is not None:
                raise MigrationConflict('An active target cannot be aborted.')
            if row['state'] == 'ABORTED':
                return self._report(row)
            if row['revision'] != expected_revision:
                raise MigrationConflict('Cutover decision revision changed.')
            cursor.execute("UPDATE installation_cutover_decisions SET state='ABORTED',revision=revision+1,"
                'aborted_by=%s,aborted_at=CURRENT_TIMESTAMP WHERE organization_id=%s AND cutover_id=%s RETURNING *',
                (actor_id, org, cutover_id))
            return self._report(cursor.fetchone())

    @contextmanager
    def aborted(self, org, cutover_id, actor_id):
        """Retain authoritative target locks until the source thaw transaction exits."""
        with self.transaction(org) as cursor:
            self.lock_source_authority(cursor, org)
            self.administrator(cursor, org, actor_id)
            row = self._row(cursor, org, cutover_id)
            if row is None or row['state'] != 'ABORTED':
                raise MigrationConflict('Durable target abort required before source thaw.')
            yield {'source_proof': json.loads(row['source_proof_json'])}


class PostgresWorkflowCutoverDecisions(PostgresCutoverDecisions):
    """Version 5 archive decisions, using the complete workflow history receipt."""
    schema_version = WorkflowHistoryMigration.format_version
    schema_document = staticmethod(WorkflowHistoryMigration.schema_document)
    history_migration = WorkflowHistoryMigration
    proof_class = FrozenWorkflowSource
