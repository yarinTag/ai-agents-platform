"""Current-authorized agent/task archive summaries, never execution authority."""
import json

from .agent_migration_spec import schema_document
from .configuration_snapshot import MigrationConflict
from .postgres_execution_history import PostgresExecutionHistory


class PostgresAgentHistory(PostgresExecutionHistory):
    schema_version = 3
    schema_document = staticmethod(schema_document)

    def get_task(self, org, task_id, *, validator):
        """Validator(cursor,row) checks current agent/project/department access.

        It must raise on denial using current PostgreSQL state, not historical
        task attribution. Prompts/results/events/session IDs never leave this view.
        """
        if not callable(validator):
            raise MigrationConflict('Current task read authorization required.')
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM task_runs WHERE organization_id=%s AND run_id=%s',
                           (org, task_id))
            row = cursor.fetchone()
            if row is None:
                return None
            validator(cursor, dict(row))
            cursor.execute('SELECT reasons_json FROM task_recovery_holds '
                           'WHERE organization_id=%s AND task_id=%s AND replay_allowed=FALSE',
                           (org, task_id))
            hold = cursor.fetchone()
            if hold is None:
                raise MigrationConflict('Imported task recovery hold is missing.')
            fields = ('run_id', 'agent_id', 'project_id', 'status', 'created_at', 'started_at',
                      'ended_at', 'input_tokens', 'output_tokens', 'cache_read_tokens',
                      'cache_write_tokens', 'cost_usd', 'cost_source', 'model')
            return {**{key: row[key] for key in fields}, 'archive_only': True,
                    'replay_allowed': False, 'recovery_reasons': json.loads(hold['reasons_json'])}

    def get_agent(self, org, agent_id, *, validator):
        if not callable(validator):
            raise MigrationConflict('Current agent read authorization required.')
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM agents WHERE organization_id=%s AND id=%s', (org, agent_id))
            row = cursor.fetchone()
            if row is None:
                return None
            validator(cursor, dict(row))
            fields = ('id', 'name', 'department_id', 'parent_id', 'role_type',
                      'is_workflow_agent', 'workflow_id', 'created_at', 'updated_at')
            return {**{key: row[key] for key in fields}, 'archive_only': True}

    def claim_task(self, *args, **kwargs):
        raise MigrationConflict('Imported task history cannot dispatch or resume.')

    def save_agent(self, *args, **kwargs):
        raise MigrationConflict('Agent archive is read-only.')
