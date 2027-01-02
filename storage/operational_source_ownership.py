"""Validate surviving operational identities using the same source transaction."""
from . import operational_migration_spec as spec
from .agent_snapshot import string_list
from .agent_source_ownership import validate_source_ownership as validate_agent_ownership
from .configuration_snapshot import MigrationConflict
from .execution_snapshot import json_value

SCHEDULE_TABLES = {'workflow_schedules', 'workflow_schedule_deliveries'}
RESOURCE_DISPATCH_TABLES = {'workflow_resource_locks', 'workflow_webhook_dispatches'}
INTERACTIVE_SESSION_TABLES = {'workflow_agent_sessions', 'workflow_agent_session_inputs', 'workflow_agent_turns'}
IMPACT_TABLES = {'workflow_pr_impact_events', 'workflow_pr_impact_reverts', 'workflow_pr_impact_scans'}
EVALUATION_TABLES = {'workflow_evaluation_run_revisions', 'workflow_online_evaluations', 'workflow_evaluation_jobs'}


def check_scoped(connection, org, table, key, identifiers):
    if any(not isinstance(value, str) or not value for value in identifiers):
        raise MigrationConflict('Invalid operational identity reference.')
    inventory = {item.name: item for item in spec.TABLES}
    query = inventory[table].query
    values = sorted(set(identifiers))
    for offset in range(0, len(values), 300):
        batch = values[offset:offset + 300]
        marks = ','.join('?' for _ in batch)
        statement = (f'SELECT 1 FROM {table} existing WHERE existing.{key} IN ({marks}) '
            f'AND NOT EXISTS (SELECT 1 FROM ({query}) selected '
            f'WHERE selected.{key}=existing.{key}) LIMIT 1')
        if connection.execute(statement, (*batch, *((org,) * query.count('?')))).fetchone():
            raise MigrationConflict(f'Foreign or unowned operational reference in {table}.')


def validate_source_ownership(connection, org, rows, *, covered_tables=()):
    present = {row['name'] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")}
    known = {table.name for table in spec.TABLES} | {
        'platform_settings', 'sandbox_runner_attempts', 'platform_authority_fence', 'task_tool_outputs',
        'workflow_agent_session_checkpoints'} | SCHEDULE_TABLES | RESOURCE_DISPATCH_TABLES | INTERACTIVE_SESSION_TABLES | IMPACT_TABLES | EVALUATION_TABLES
    from .domain_history_archive import ORDER
    if present - known - (set(covered_tables) & ORDER.keys()):
        raise MigrationConflict('Source contains tables outside the reviewed operational inventory.')
    covered_tables = set(covered_tables)
    for table in sorted(present & SCHEDULE_TABLES - covered_tables):
        if connection.execute(f'SELECT 1 FROM {table} WHERE organization_id=? LIMIT 1', (org,)).fetchone():
            raise MigrationConflict('Workflow schedule history requires a separate migration inventory.')
    for table in sorted(present & RESOURCE_DISPATCH_TABLES - covered_tables):
        if connection.execute(f'SELECT 1 FROM {table} WHERE organization_id=? LIMIT 1', (org,)).fetchone():
            raise MigrationConflict('Workflow resource dispatch state requires a separate migration inventory.')
    for table in sorted(present & INTERACTIVE_SESSION_TABLES - covered_tables):
        if connection.execute(f'SELECT 1 FROM {table} WHERE organization_id=? LIMIT 1', (org,)).fetchone():
            raise MigrationConflict('Interactive workflow session state requires a separate migration inventory.')
    for table in sorted(present & IMPACT_TABLES - covered_tables):
        if connection.execute(f'SELECT 1 FROM {table} WHERE organization_id=? LIMIT 1', (org,)).fetchone():
            raise MigrationConflict('Workflow impact history requires a separate migration inventory.')
    for table in sorted(present & EVALUATION_TABLES - covered_tables):
        if connection.execute(f'SELECT 1 FROM {table} WHERE organization_id=? LIMIT 1', (org,)).fetchone():
            raise MigrationConflict('Online evaluation history requires a separate migration inventory.')
    if 'sandbox_runner_attempts' in present and connection.execute(
            'SELECT 1 FROM sandbox_runner_attempts WHERE organization_id=? LIMIT 1', (org,)).fetchone():
        raise MigrationConflict('Standalone SQLite Runner state requires separate ownership reconciliation.')
    validate_agent_ownership(connection, org, rows)
    references = {}

    def add(table, key, value):
        if value is not None:
            references.setdefault((table, key), set()).add(value)

    optional = {
        'cron_jobs': (('last_run_id', 'task_runs', 'run_id'),),
        'agent_interactions': (('target_approver_id', 'agents', 'id'), ('resolved_by', 'users', 'id')),
        'agent_conversations': (('task_id', 'task_runs', 'run_id'),
                                ('supervisor_session_id', 'agent_conversations', 'id')),
        'chat_messages': (('task_id', 'task_runs', 'run_id'),),
        'project_memories': (('author_agent_id', 'agents', 'id'), ('source_task_id', 'task_runs', 'run_id'),
                             ('source_run_id', 'task_runs', 'run_id')),
        'agent_messages': (('from_agent_id', 'agents', 'id'), ('task_id', 'task_runs', 'run_id'),
                            ('parent_message_id', 'agent_messages', 'id')),
        'channel_trigger_dispatches': (('binding_id', 'channel_bindings', 'id'),
            ('principal_id', 'users', 'id'), ('sender_user_id', 'users', 'id')),
        'channel_trigger_classifications': (('binding_id', 'channel_bindings', 'id'),
            ('principal_id', 'users', 'id'), ('sender_user_id', 'users', 'id')),
        'hosted_model_requests': (('execution_id', 'workflow_executions', 'id'),
                                  ('task_id', 'task_runs', 'run_id')),
        'workflow_builder_jobs': (('workflow_id', 'workflows', 'id'),),
        'event_log': (('agent_id', 'agents', 'id'), ('task_id', 'task_runs', 'run_id'),
            ('parent_task_id', 'task_runs', 'run_id'), ('project_id', 'projects', 'id'),
            ('execution_id', 'workflow_executions', 'id')),
    }
    for name, fields in optional.items():
        for row in rows[name]:
            for column, table, key in fields:
                add(table, key, row[column])
    for row in rows['task_read_contexts']:
        context = json_value(row, 'context_json', dict)
        add('users', 'id', context.get('initiator_id'))
        add('departments', 'id', context.get('department_id'))
    for row in rows['war_room_sessions']:
        for participant in string_list(row, 'participant_agent_ids'):
            add('agents', 'id', participant)
    for row in rows['audit_logs']:
        add('users', 'id', row['actor'])
        add('users', 'email', row['actor'])
        entity = spec.AUDIT_ENTITIES.get(row['entity_type'])
        if entity:
            add(*entity, row['entity_id'])
    for (table, key), identifiers in references.items():
        check_scoped(connection, org, table, key, identifiers)
