"""Current-authorized operational archive metadata; no credentials or consumers."""
import json

from .configuration_snapshot import MigrationConflict, digest
from .operational_migration_spec import schema_document
from .postgres_agent_history import PostgresAgentHistory


class PostgresOperationalHistory(PostgresAgentHistory):
    schema_version = 4
    schema_document = staticmethod(schema_document)

    @staticmethod
    def _hold(cursor, org, table, identifier):
        cursor.execute('SELECT reasons_json FROM operational_recovery_holds '
            'WHERE organization_id=%s AND source_table=%s AND record_key=%s AND replay_allowed=FALSE',
            (org, table, digest([identifier])))
        row = cursor.fetchone()
        if row is None:
            raise MigrationConflict('Imported operational recovery hold is missing.')
        return {'archive_only': True, 'replay_allowed': False,
                'recovery_reasons': json.loads(row['reasons_json'])}

    def get_ingress_event(self, org, event_id, *, validator):
        """Validator(cursor,raw_event) must enforce current connector/department access."""
        if not callable(validator):
            raise MigrationConflict('Current operational read authorization required.')
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM channel_ingress_events WHERE organization_id=%s AND id=%s',
                           (org, event_id))
            event = cursor.fetchone()
            if event is None:
                return None
            validator(cursor, dict(event))
            hold = self._hold(cursor, org, 'channel_ingress_events', event_id)
            cursor.execute('SELECT status,attempts,available_at,finished_at FROM channel_ingress_outbox '
                           'WHERE organization_id=%s AND event_id=%s', (org, event_id))
            outbox = cursor.fetchone()
            fields = ('id', 'provider', 'event_type', 'received_at')
            return {**{key: event[key] for key in fields}, **hold,
                    'outbox': dict(outbox) if outbox else None}

    def get_hosted_request(self, org, request_id, *, validator):
        if not callable(validator):
            raise MigrationConflict('Current budget read authorization required.')
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM hosted_model_requests WHERE organization_id=%s AND id=%s',
                           (org, request_id))
            row = cursor.fetchone()
            if row is None:
                return None
            validator(cursor, dict(row))
            hold = self._hold(cursor, org, 'hosted_model_requests', request_id)
            fields = ('id', 'department_id', 'execution_id', 'task_id', 'model',
                      'reserved_micros', 'charged_micros', 'state', 'created_at')
            return {**{key: row[key] for key in fields}, **hold}

    def get_conversation(self, org, conversation_id, *, validator):
        if not callable(validator):
            raise MigrationConflict('Current conversation read authorization required.')
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM agent_conversations WHERE organization_id=%s AND id=%s',
                           (org, conversation_id))
            row = cursor.fetchone()
            if row is None:
                return None
            validator(cursor, dict(row))
            hold = self._hold(cursor, org, 'agent_conversations', conversation_id)
            fields = ('id', 'agent_id', 'project_id', 'status', 'created_at', 'updated_at')
            return {**{key: row[key] for key in fields}, **hold}
