"""Inspect ambiguous surviving references in the same read-only SQLite snapshot."""
from .configuration_snapshot import MigrationConflict
from .execution_source_ownership import validate_source_ownership as validate_history_ownership
from .agent_snapshot import string_list


def check_existing_scope(connection, org, table, identifiers, key='id'):
    # Table/key names are trusted module inventory, never supplied by a client.
    if any(not isinstance(value, str) or not value for value in identifiers):
        raise MigrationConflict('Invalid surviving identity reference.')
    ordered = sorted(set(identifiers))
    for offset in range(0, len(ordered), 400):
        batch = ordered[offset:offset + 400]
        marks = ','.join('?' for _ in batch)
        row = connection.execute(f'SELECT 1 FROM {table} WHERE {key} IN ({marks}) '
            'AND (organization_id IS NULL OR organization_id<>?) LIMIT 1', (*batch, org)).fetchone()
        if row:
            raise MigrationConflict(f'Foreign or unowned surviving reference in {table}.')


def validate_source_ownership(connection, org, rows):
    validate_history_ownership(connection, org, rows, reject_unowned=True)
    agents, tasks = set(), set()
    for row in rows['agents']:
        agents.update(string_list(row, 'allowed_child_ids'))
        agents.update(string_list(row, 'allowed_peer_ids'))
        if row['template_id'] is not None:
            owner = connection.execute("SELECT organization_id FROM access_resource_owners "
                "WHERE resource_type='template' AND resource_id=?", (row['template_id'],)).fetchone()
            if owner is not None and owner['organization_id'] != org:
                raise MigrationConflict('Agent template belongs to another organization.')
    for row in rows['task_runs']:
        tasks.update(string_list(row, 'dependencies'))
        tasks.update(row[name] for name in ('parent_task_id', 'root_task_id') if row[name] is not None)
        # assigned_by is legacy agent attribution, not a user authorization grant.
        if row['assigned_by'] is not None:
            agents.add(row['assigned_by'])
    for row in rows['mcp_tool_calls']:
        if row['task_id'] is not None:
            tasks.add(row['task_id'])
    check_existing_scope(connection, org, 'agents', agents)
    check_existing_scope(connection, org, 'task_runs', tasks, key='run_id')
    for row in rows['skills']:
        owner = connection.execute("SELECT organization_id FROM access_resource_owners "
            "WHERE resource_type='skill' AND resource_id=?", (row['id'],)).fetchone()
        if owner is not None and owner['organization_id'] != org:
            raise MigrationConflict('Skill ownership conflicts with its organization.')
    for row in rows['access_resource_owners']:
        if row['resource_type'] == 'skill':
            check_existing_scope(connection, org, 'skills', [row['resource_id']])
