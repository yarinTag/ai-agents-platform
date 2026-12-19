"""Archive profile v5 with the existing transactional import and replay holds."""
from . import workflow_history_spec as spec
from .operational_postgres import OperationalHistoryMigration
from .workflow_history_snapshot import recovery_holds, snapshot_digest, validate_rows


class WorkflowHistoryMigration(OperationalHistoryMigration):
    tables = spec.TABLES
    references = spec.REFERENCES
    required = spec.REQUIRED
    uniques = spec.UNIQUES
    checks = spec.CHECKS
    format_version = 5
    scope = 'workflow_capability_history'
    schema_document = staticmethod(spec.schema_document)
    validate_rows = staticmethod(validate_rows)
    snapshot_digest = staticmethod(snapshot_digest)
    operational_holds = staticmethod(recovery_holds)

    @classmethod
    def bootstrap(cls, cursor):
        super().bootstrap(cursor)
        cursor.execute('''CREATE UNIQUE INDEX IF NOT EXISTS history_live_session_thread
            ON workflow_agent_sessions(organization_id,connector_id,account,channel_id,thread_id)
            WHERE state IN ('WAITING','RESUMING','DONE_REQUESTED')''')
