"""Version 4 operational inventory; raw archived state is never dispatch authority."""
from . import agent_migration_spec as agents
from . import channel_migration_inventory as channels
from . import collaboration_migration_inventory as collaboration
from .configuration_migration_spec import spec
from .migration_queries import ScopedInventory


inventory = ScopedInventory(agents.TABLES)
channels.add_tables(inventory)
collaboration.add_tables(inventory)
OPERATIONAL_TABLES = tuple(inventory.added)


def scoped(column, table, key='id'):
    return f't.{column} IN (SELECT s.{key} FROM ({inventory.tables[table].query}) s)'


def marker(column):
    return (f"CASE WHEN json_valid(t.{column}) THEN "
            f"json_extract(t.{column},'$.organization_id')=? ELSE 0 END")


EVENT_QUERY = 'SELECT t.* FROM event_log t WHERE ' + ' OR '.join([
    marker('payload'), scoped('agent_id', 'agents'), scoped('task_id', 'task_runs', 'run_id'),
    scoped('parent_task_id', 'task_runs', 'run_id'), scoped('project_id', 'projects'),
    scoped('execution_id', 'workflow_executions'),
])
AUDIT_ENTITIES = {
    'agent': ('agents', 'id'), 'project': ('projects', 'id'), 'task': ('task_runs', 'run_id'),
    'workflow': ('workflows', 'id'), 'execution': ('workflow_executions', 'id'),
    'department': ('departments', 'id'), 'user': ('users', 'id'),
    'connector': ('mcp_connectors', 'id'), 'skill': ('skills', 'id'),
    'template': ('agent_templates', 'id'), 'schedule': ('cron_jobs', 'id'),
    'team': ('agent_teams', 'id'), 'war_room': ('war_room_sessions', 'id'),
    'external_identity': ('external_identity_links', 'id'),
}
AUDIT_QUERY = 'SELECT t.* FROM audit_logs t WHERE ' + ' OR '.join([
    marker('details'), scoped('actor', 'users'), scoped('actor', 'users', 'email'),
    *[f"(t.entity_type='{kind}' AND {scoped('entity_id', table, key)})"
      for kind, (table, key) in AUDIT_ENTITIES.items()],
])
LOG_TABLES = (
    spec('event_log', 'id event_type agent_id task_id execution_id parent_task_id project_id '
         'correlation_id payload source timestamp', integers='sequence_number', query=EVENT_QUERY),
    spec('audit_logs', 'id action actor entity_type entity_id details ip_address correlation_id timestamp',
         query=AUDIT_QUERY),
)
TABLES = (*agents.TABLES, *OPERATIONAL_TABLES, *LOG_TABLES)
REFERENCES = {**agents.REFERENCES, **channels.REFERENCES, **collaboration.REFERENCES}
REQUIRED = {**agents.REQUIRED, **channels.REQUIRED, **collaboration.REQUIRED,
    'event_log': 'id sequence_number event_type source timestamp',
    'audit_logs': 'id action actor entity_type entity_id timestamp',
}
UNIQUES = {**agents.UNIQUES, **channels.UNIQUES, **collaboration.UNIQUES,
           'event_log': (('id',),), 'audit_logs': (('id',),)}
CHECKS = {**agents.CHECKS, **channels.CHECKS, **collaboration.CHECKS}

# Every row in these tables receives a separate non-releasable replay hold.
HELD_TABLES = (
    'task_read_contexts',
    'org_invitations', 'identity_challenges', 'channel_ingress_events', 'channel_ingress_outbox',
    'channel_ingress_trigger_inputs', 'channel_trigger_dispatches', 'channel_trigger_classifications',
    'hosted_model_requests', 'workflow_builder_jobs', 'cron_jobs', 'agent_interactions',
    'agent_conversations', 'war_room_sessions', 'agent_messages',
)


def schema_document():
    return {'format_version': 4, 'tables': [(t.name, t.columns, t.keys) for t in TABLES],
            'references': REFERENCES, 'required': REQUIRED, 'unique': UNIQUES, 'checks': CHECKS,
            'recovery_policy': 'archive_only_execution_task_and_operational_holds_v1',
            'held_tables': HELD_TABLES,
            'extra_indexes': 'live_terminal_approval_channel_identity_active_builder_v1'}
