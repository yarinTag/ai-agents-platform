"""Single-snapshot operational migration validation; nothing can consume old work."""
from dataclasses import dataclass

from . import agent_migration_spec as agents
from . import operational_migration_spec as spec
from .agent_snapshot import AgentSnapshot, optional_json, string_list, validate_rows as validate_agents
from .configuration_snapshot import (
    MigrationConflict, canonical, digest, extract_rows, extract_rows_on_connection, validate_inventory,
)
from .execution_snapshot import json_value
from .task_read_contexts import validate_context


def validate_rows(org, rows):
    validate_inventory(org, rows, spec.TABLES, spec.REFERENCES, spec.REQUIRED, spec.UNIQUES)
    validate_agents(org, {table.name: rows[table.name] for table in agents.TABLES})
    indexes = {name: {row['id']: row for row in rows[name]} for name in (
        'channel_ingress_events', 'workflows', 'workflow_executions', 'channel_bindings',
        'agent_conversations', 'war_room_sessions')}
    revisions = {(r['workflow_id'], r['revision']) for r in rows['workflow_revisions']}
    tasks = {row['run_id']: row for row in rows['task_runs']}
    for row in rows['task_read_contexts']:
        context = json_value(row, 'context_json', dict)
        try:
            validate_context(context)
        except ValueError as error:
            raise MigrationConflict('Invalid archived task read context.') from error
        task = tasks[row['task_id']]
        if (context['task_id'] != row['task_id'] or context['organization_id'] != org
                or task['parent_task_id'] or task['root_task_id']
                or any(task[key] != context[key] for key in ('agent_id', 'project_id', 'organization_id'))):
            raise MigrationConflict('Archived task read context differs from its task scope.')
    for challenge in rows['identity_challenges']:
        if challenge['consumed'] not in (0, 1) or challenge['expires_at'] <= challenge['created_at']:
            raise MigrationConflict('Invalid identity challenge lifecycle.')
    for row in rows['channel_ingress_outbox']:
        if row['status'] not in {'QUEUED', 'PROCESSING', 'RETRY', 'COMPLETED', 'FAILED'} or row['attempts'] < 0:
            raise MigrationConflict('Invalid archived ingress state.')
    for row in rows['channel_ingress_trigger_inputs']:
        if len(row['text']) > 2048:
            raise MigrationConflict('Archived trigger input exceeds its bound.')
    for table in ('channel_trigger_dispatches', 'channel_trigger_classifications'):
        for row in rows[table]:
            if (row['workflow_id'], row['workflow_revision']) not in revisions:
                raise MigrationConflict('Channel trigger pinned workflow revision is missing.')
            event = indexes['channel_ingress_events'][row['event_id']]
            binding = indexes['channel_bindings'].get(row['binding_id'])
            workflow = indexes['workflows'][row['workflow_id']]
            if binding and (binding['connector_id'], binding['channel_id'], binding['department_id']) != (
                    event['connector_id'], event['channel_id'], workflow['department_id']):
                raise MigrationConflict('Channel trigger binding differs from its recorded scope.')
            if binding and binding['provider'] != event['provider']:
                raise MigrationConflict('Channel trigger provider differs from its recorded binding.')
            if table == 'channel_trigger_dispatches':
                execution = indexes['workflow_executions'][row['execution_id']]
                if execution['workflow_id'] != row['workflow_id']:
                    raise MigrationConflict('Channel dispatch execution belongs to another workflow.')
            elif row['state'] not in {'STARTED', 'MATCH', 'NO_MATCH', 'UNCERTAIN', 'ERROR'}:
                raise MigrationConflict('Invalid archived classification state.')
    for table in ('channel_ingress_limits', 'channel_ingress_failures'):
        if any(row['count'] < 0 for row in rows[table]):
            raise MigrationConflict('Invalid channel counter.')
    for row in rows['hosted_model_requests']:
        if (row['reserved_micros'] < 0 or row['charged_micros'] is not None and row['charged_micros'] < 0 or
                row['state'] not in {'RESERVED', 'SETTLED', 'UNKNOWN'} or
                row['state'] == 'SETTLED' and row['charged_micros'] is None):
            raise MigrationConflict('Invalid hosted request reservation evidence.')
        json_value(row, 'pricing_json', dict)
        optional_json(row, 'usage_json', dict)
        execution = indexes['workflow_executions'].get(row['execution_id'])
        if execution and execution['department_id'] != row['department_id']:
            raise MigrationConflict('Hosted request department differs from execution.')
    active_builders = set()
    for row in rows['workflow_builder_jobs']:
        json_value(row, 'request_json', dict)
        optional_json(row, 'result_json', dict)
        if row['status'] == 'GENERATING':
            if row['department_id'] in active_builders:
                raise MigrationConflict('Multiple active authoring jobs in one department.')
            active_builders.add(row['department_id'])
    for row in rows['agent_conversations']:
        task = tasks.get(row['task_id'])
        if task and (task['agent_id'] != row['agent_id'] or
                row['project_id'] is not None and task['project_id'] != row['project_id']):
            raise MigrationConflict('Conversation and task resource scope differ.')
    for row in rows['chat_messages']:
        if indexes['agent_conversations'][row['conversation_id']]['agent_id'] != row['agent_id']:
            raise MigrationConflict('Chat message belongs to another agent conversation.')
        optional_json(row, 'metadata', dict)
    for row in rows['project_memories']:
        string_list(row, 'tags')
        for column in ('source_task_id', 'source_run_id'):
            identifier = row[column]
            if identifier is None:
                continue
            if not isinstance(identifier, str) or not identifier:
                raise MigrationConflict('Invalid archived project memory source identity.')
            source = tasks.get(identifier)
            if source is not None and source['project_id'] != row['project_id']:
                raise MigrationConflict('Project memory source belongs to another project.')
        if (type(row['quarantined']) is not int or row['quarantined'] not in (0, 1)
                or type(row['revision']) is not int or row['revision'] < 1):
            raise MigrationConflict('Invalid archived memory quarantine or revision.')
    for row in rows['war_room_sessions']:
        string_list(row, 'participant_agent_ids')
    for row in rows['agent_messages']:
        optional_json(row, 'metadata', dict)
    for row in rows['super_agent_configs']:
        string_list(row, 'require_human_approval_for')
        for field in ('can_answer_questions', 'can_delegate', 'can_create_subtasks', 'can_use_mcp',
                      'can_make_project_decisions', 'can_modify_files', 'can_execute_commands'):
            if row[field] is not None and row[field] not in (0, 1):
                raise MigrationConflict('Invalid archived super-agent flag.')
    for table, column in (('event_log', 'payload'), ('audit_logs', 'details')):
        for row in rows[table]:
            value = optional_json(row, column, (dict, list) if table == 'event_log' else dict)
            if isinstance(value, dict) and 'organization_id' in value and value['organization_id'] != org:
                raise MigrationConflict('Operational log payload ownership conflicts with its anchors.')
    canonical(rows)


def recovery_holds(rows):
    tables = {table.name: table for table in spec.TABLES}
    result = {}
    for name in spec.HELD_TABLES:
        for row in rows[name]:
            key = digest([row[column] for column in tables[name].keys])
            reasons = {'ARCHIVE_ONLY'}
            if name in {'org_invitations', 'identity_challenges'}:
                reasons.add('REISSUE_IDENTITY_MATERIAL')
            elif name.startswith('channel_'):
                reasons.add('DO_NOT_DISPATCH_IMPORTED_EVENT')
            elif name == 'hosted_model_requests' and row['state'] in {'RESERVED', 'UNKNOWN'}:
                reasons.add('RETAIN_UNRESOLVED_BUDGET_RESERVATION')
            elif name == 'agent_conversations':
                reasons.add('RUNTIME_SESSION_NOT_RESUMABLE')
            else:
                reasons.add('CURRENT_AUTHORITY_REVALIDATION_REQUIRED')
            result[name, key] = sorted(reasons)
    return result


def snapshot_digest(org, rows):
    return digest({'format_version': 4, 'organization_id': org, 'rows': rows})


@dataclass(frozen=True)
class OperationalSnapshot(AgentSnapshot):
    def report(self):
        return {**super().report(), 'format_version': 4, 'scope': 'operational_history',
                'held_operational_records': len(recovery_holds(self.rows))}


def extract_operational_history(source_path, organization_id, *, max_rows=100000):
    from .operational_source_ownership import validate_source_ownership
    rows = extract_rows(source_path, organization_id, tables=spec.TABLES,
                        max_rows=max_rows, source_validator=validate_source_ownership)
    validate_rows(organization_id, rows)
    return OperationalSnapshot(organization_id, rows, snapshot_digest(organization_id, rows))


def operational_snapshot_on_connection(connection, organization_id, *, max_rows=100000):
    from .operational_source_ownership import validate_source_ownership
    rows = extract_rows_on_connection(connection, organization_id, tables=spec.TABLES,
                                     max_rows=max_rows, source_validator=validate_source_ownership)
    validate_rows(organization_id, rows)
    return OperationalSnapshot(organization_id, rows, snapshot_digest(organization_id, rows))
