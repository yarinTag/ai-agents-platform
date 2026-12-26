"""Read-only scoped agent/task extraction; imported work never grants replay."""
from dataclasses import dataclass

from . import agent_migration_spec as spec
from . import execution_migration_spec as history
from .configuration_snapshot import MigrationConflict, digest, extract_rows, validate_inventory
from .execution_snapshot import ExecutionSnapshot, json_value, validate_rows as validate_history


def optional_json(row, column, kind):
    return None if row[column] is None else json_value(row, column, kind)


def string_list(row, column):
    values = optional_json(row, column, list)
    if values is not None and any(not isinstance(x, str) or not x for x in values):
        raise MigrationConflict(f'Invalid identifier list in {column}.')
    return values or []


def validate_parent_forest(records, parent_field, label):
    complete = set()
    for identifier in records:
        path, current = set(), identifier
        while current in records and current not in complete:
            if current in path:
                raise MigrationConflict(f'{label} contains a cycle.')
            path.add(current)
            current = records[current][parent_field]
        complete.update(path)


def validate_rows(org, rows):
    validate_inventory(org, rows, spec.TABLES, spec.REFERENCES, spec.REQUIRED, spec.UNIQUES)
    validate_history(org, {table.name: rows[table.name] for table in history.TABLES})
    agents = {row['id']: row for row in rows['agents']}
    tasks = {row['run_id']: row for row in rows['task_runs']}
    owners = {(r['resource_type'], r['resource_id']): r for r in rows['access_resource_owners']}
    for agent in agents.values():
        for field in ('skills', 'allowed_tools', 'allowed_child_ids', 'allowed_peer_ids', 'mcp_permissions'):
            string_list(agent, field)
        for field in ('dangerously_skip_permissions', 'allow_sibling_communication', 'is_workflow_agent'):
            if agent[field] is not None and agent[field] not in (0, 1):
                raise MigrationConflict('Invalid agent permission flag.')
    validate_parent_forest(agents, 'parent_id', 'Agent hierarchy')
    for table, fields in (('projects', ('skills', 'allowed_tools')),
                          ('agent_templates', ('skills', 'tools', 'suggested_children'))):
        for row in rows[table]:
            for field in fields:
                string_list(row, field)
    for row in rows['skills']:
        if row['is_system'] not in (0, 1):
            raise MigrationConflict('Invalid skill ownership flag.')
    for row in rows['agent_templates']:
        if ('template', row['id']) not in owners:
            raise MigrationConflict('Custom template ownership is missing.')
    for task in tasks.values():
        string_list(task, 'dependencies')
        optional_json(task, 'events', list)
        optional_json(task, 'structured_result', dict)
    validate_parent_forest(tasks, 'parent_task_id', 'Task parent lineage')
    # Validate surviving history links without requiring deleted identities back.
    for step in rows['workflow_step_runs']:
        task = tasks.get(step['task_run_id'])
        if task and step['agent_id'] is not None and step['agent_id'] != task['agent_id']:
            raise MigrationConflict('Workflow step and task agent differ.')
    for call in rows['mcp_tool_calls']:
        task = tasks.get(call['task_id'])
        if task and task['agent_id'] != call['agent_id']:
            raise MigrationConflict('Tool-call task and agent differ.')


def recovery_reasons(rows):
    result = {}
    identifiers = {row['run_id'] for row in rows['task_runs']}
    unresolved = {row['task_id'] for row in rows['mcp_tool_calls'] if row['status'] != 'COMPLETED'}
    for row in rows['task_runs']:
        reasons = {'ARCHIVE_ONLY'}
        if row['status'].lower() not in {'completed', 'failed', 'cancelled'}:
            reasons.add('ACTIVE_OR_UNRECOGNIZED_SOURCE_STATE')
        if row['session_id']:
            reasons.add('LEGACY_RUNTIME_SESSION_NOT_RESUMABLE')
        if row['run_id'] in unresolved:
            reasons.add('TOOL_EFFECT_REQUIRES_RECONCILIATION')
        links = [row['parent_task_id'], row['root_task_id'], *string_list(row, 'dependencies')]
        if any(link is not None and link not in identifiers for link in links):
            reasons.add('MISSING_TASK_LINEAGE')
        result[row['run_id']] = sorted(reasons)
    return result


def snapshot_digest(org, rows):
    return digest({'format_version': 3, 'organization_id': org, 'rows': rows})


@dataclass(frozen=True)
class AgentSnapshot(ExecutionSnapshot):
    def report(self):
        return {**super().report(), 'format_version': 3, 'scope': 'agent_task_history',
                'held_tasks': len(self.rows['task_runs'])}


def extract_agent_history(source_path, organization_id, *, max_rows=100000):
    from .agent_source_ownership import validate_source_ownership
    rows = extract_rows(source_path, organization_id, tables=spec.TABLES,
                        max_rows=max_rows, source_validator=validate_source_ownership)
    validate_rows(organization_id, rows)
    return AgentSnapshot(organization_id, rows, snapshot_digest(organization_id, rows))
