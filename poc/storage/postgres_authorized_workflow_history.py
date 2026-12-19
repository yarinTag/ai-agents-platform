"""Personal current-authority reads of the v5 archive and bounded output pages."""
import re

from runtime.tool_activity import has_saved_tool_output, page_tool_output, TOOL_OUTPUT_BYTES
from .configuration_snapshot import MigrationConflict, digest
from .execution_snapshot import json_value
from .postgres_archive_authority import ResourceReader
from .postgres_authorized_history import PostgresAuthorizedHistory
from .postgres_budget_projection import project_department_budget
from .postgres_identity import load_actor
from .workflow_history_spec import ADDITIONAL_TABLES, schema_document
from .workflow_history_snapshot import record_hold_reasons


# Fixed, content-free projections. No caller can select a table or columns.
_EXECUTION_EVIDENCE = {
    'schedule_deliveries': ('workflow_schedule_deliveries', 'execution_id workflow_id department_id workflow_revision scheduled_at next_publish_at'),
    'resources': ('workflow_resource_locks', 'execution_id department_id resource_key paused_clean pre_dispatch_until'),
    'webhook_dispatches': ('workflow_webhook_dispatches', 'execution_id workflow_id department_id workflow_revision resource_key ready_at next_offer_at'),
    'sessions': ('workflow_agent_sessions', 'id execution_id task_id department_id workflow_revision provider state opened_at expires_at max_turns turns'),
    'evaluation_revisions': ('workflow_evaluation_run_revisions', 'execution_id workflow_id department_id workflow_revision rubric_sha256'),
    'evaluations': ('workflow_online_evaluations', 'id execution_id workflow_id department_id workflow_revision rubric_sha256 evidence_sha256 provider model state score created_at finished_at'),
    'evaluation_jobs': ('workflow_evaluation_jobs', 'execution_id state next_attempt_at lease_until outcome'),
    'impact_scans': ('workflow_pr_impact_scans', 'execution_id evidence_id next_scan_at lease_until'),
}
_TABLE_KEYS = {table.name: table.keys for table in ADDITIONAL_TABLES}


class PostgresAuthorizedWorkflowHistory(PostgresAuthorizedHistory):
    schema_version = 5
    schema_document = staticmethod(schema_document)

    @staticmethod
    def _record_hold(cursor, org, table, keys):
        cursor.execute('''SELECT h.reasons_json FROM operational_recovery_holds h
            JOIN configuration_migration_runs m ON m.organization_id=h.organization_id
                AND m.source_sha256=h.source_sha256 AND m.format_version=5
            WHERE h.organization_id=%s AND h.source_table=%s AND h.record_key=%s
              AND h.replay_allowed=FALSE FOR SHARE OF h,m''', (org, table, digest(list(keys))))
        row = cursor.fetchone()
        if row is None:
            raise MigrationConflict('Imported workflow evidence hold is missing or changed.')
        reasons = json_value(row, 'reasons_json', list)
        if reasons != record_hold_reasons(table):
            raise MigrationConflict('Imported workflow evidence hold is missing or changed.')
        return {'archive_only': True, 'replay_allowed': False, 'recovery_reasons': reasons}

    @staticmethod
    def _require_execution_hold(cursor, org, execution_id):
        cursor.execute('''SELECT 1 FROM execution_recovery_holds h JOIN configuration_migration_runs m
            ON m.organization_id=h.organization_id AND m.source_sha256=h.source_sha256 AND m.format_version=5
            WHERE h.organization_id=%s AND h.execution_id=%s AND h.replay_allowed=FALSE FOR SHARE OF h,m''',
            (org, execution_id))
        if not cursor.fetchone():
            raise MigrationConflict('Imported execution hold is missing or changed.')

    @staticmethod
    def _require_task_hold(cursor, org, task_id):
        cursor.execute('''SELECT 1 FROM task_recovery_holds h JOIN configuration_migration_runs m
            ON m.organization_id=h.organization_id AND m.source_sha256=h.source_sha256 AND m.format_version=5
            WHERE h.organization_id=%s AND h.task_id=%s AND h.replay_allowed=FALSE FOR SHARE OF h,m''', (org, task_id))
        if not cursor.fetchone():
            raise MigrationConflict('Imported task hold is missing or changed.')

    def get_workflow_schedule(self, org, workflow_id, *, actor_id, selected_department=None):
        """Managers inspect recorded authority and schedule, without publishing it."""
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            reader = ResourceReader(cursor, org)
            workflow = reader.row('workflows', workflow_id)
            if workflow is None:
                return None
            actor.require(workflow['department_id'], 3)
            cursor.execute('''SELECT workflow_id,department_id,workflow_revision,principal_id,expression,
                next_run_at,last_slot,last_status FROM workflow_schedules
                WHERE organization_id=%s AND workflow_id=%s FOR SHARE''', (org, workflow_id))
            row = cursor.fetchone()
            if row is None:
                return None
            actor.require(row['department_id'], 3)
            return {**dict(row), **self._record_hold(cursor, org, 'workflow_schedules', (workflow_id,))}

    def get_department_budget_projection(self, org, department_id, period, *, actor_id, selected_department=None):
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            actor.require(department_id, 3)
            return project_department_budget(cursor, org, department_id, period)

    def get_execution_evidence(self, org, execution_id, *, actor_id, selected_department=None, limit=50):
        """Bounded workflow capability metadata for the exact authorized execution."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('A bounded evidence limit is required.')
        from psycopg2 import sql
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            reader = ResourceReader(cursor, org)
            reader.require_execution(actor, execution_id)
            self._require_execution_hold(cursor, org, execution_id)
            execution = reader.row('workflow_executions', execution_id)
            result = {}
            for label, (table, columns) in _EXECUTION_EVIDENCE.items():
                fields, keys = columns.split(), _TABLE_KEYS[table]
                cursor.execute(sql.SQL('''SELECT {} FROM {} WHERE organization_id=%s AND execution_id=%s
                    ORDER BY {} LIMIT %s FOR SHARE''').format(sql.SQL(',').join(map(sql.Identifier, fields)),
                    sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, keys))), (org, execution_id, limit + 1))
                rows = cursor.fetchall()
                items = []
                for row in rows[:limit]:
                    if 'department_id' in row and row['department_id'] != execution['department_id']:
                        raise MigrationConflict('Imported workflow evidence has changed department scope.')
                    if 'workflow_id' in row and row['workflow_id'] != execution['workflow_id']:
                        raise MigrationConflict('Imported workflow evidence has changed execution scope.')
                    if table == 'workflow_agent_sessions':
                        reader.require_task(actor, row['task_id'])
                        self._require_task_hold(cursor, org, row['task_id'])
                    hold = self._record_hold(cursor, org, table, (row[key] for key in keys))
                    items.append({**dict(row), **hold})
                result[label] = {'items': items, 'has_more': len(rows) > limit}
            return {'archive_only': True, 'replay_allowed': False, **result}

    def get_tool_output_page(self, org, execution_id, step_id, call_id, page, *, actor_id, selected_department=None):
        """Authorize each redacted page through the exact current task and step scope."""
        if not isinstance(call_id, str) or not re.fullmatch(r'[a-f0-9]{32}', call_id) or type(page) is not int or not 0 <= page <= 31:
            raise ValueError('An exact tool call and bounded page are required.')
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=selected_department)
            reader = ResourceReader(cursor, org)
            reader.require_execution(actor, execution_id)
            self._require_execution_hold(cursor, org, execution_id)
            cursor.execute('''SELECT task_run_id FROM workflow_step_runs WHERE organization_id=%s
                AND execution_id=%s AND id=%s FOR SHARE''', (org, execution_id, step_id))
            step = cursor.fetchone()
            if step is None or step['task_run_id'] is None:
                return None
            task_id = step['task_run_id']
            reader.require_task(actor, task_id)
            self._require_task_hold(cursor, org, task_id)
            cursor.execute('SELECT created_at,events FROM task_runs WHERE organization_id=%s AND run_id=%s FOR SHARE',
                           (org, task_id))
            task = cursor.fetchone()
            if not task or task['events'] is None or not has_saved_tool_output(json_value(task, 'events', list), call_id):
                return None
            cursor.execute('''SELECT content,truncated FROM task_tool_outputs WHERE organization_id=%s AND task_id=%s
                AND task_created_at=%s AND call_id=%s FOR SHARE''', (org, task_id, task['created_at'], call_id))
            row = cursor.fetchone()
            if row is None:
                return None
            hold = self._record_hold(cursor, org, 'task_tool_outputs', (task_id, call_id))
            encoded = bytes(row['content'])
            if not 0 < len(encoded) <= TOOL_OUTPUT_BYTES or row['truncated'] not in (0, 1):
                raise MigrationConflict('Archived tool output has an invalid stored size or state.')
            try:
                text = encoded.decode('utf-8')
            except UnicodeError:
                raise MigrationConflict('Archived tool output is not UTF-8.') from None
            result = page_tool_output(text, bool(row['truncated']), page)
            return {**result, **hold} if result is not None else None
