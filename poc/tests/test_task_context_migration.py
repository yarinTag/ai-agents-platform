"""Real SQLite/PostgreSQL preservation; archived identities never authorize replay."""
import copy
import json
import sqlite3

import pytest

from storage.configuration_snapshot import MigrationConflict
from storage.operational_snapshot import extract_operational_history
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_operational_migration import operational_migration
from poc.tests.test_runner_postgres import journal


def insert_context(path, **changes):
    context = {'version': 1, 'task_id': 'task-a', 'agent_id': 'agent-a',
        'project_id': 'project-a', 'organization_id': 'org-a',
        'initiator_id': 'deleted-personal-initiator', 'department_id': 'dept-org-a', **changes}
    with sqlite3.connect(path) as connection:
        task = connection.execute('SELECT project_id FROM task_runs WHERE run_id=?', ('task-a',)).fetchone()
        context['project_id'] = task[0]
        connection.execute('INSERT INTO task_read_contexts(task_id,context_json) VALUES (?,?)',
            ('task-a', json.dumps(context)))
    return context


@pytest.mark.parametrize('initiator', ['deleted-personal-initiator', None])
def test_task_context_round_trip_is_preserved_under_nonreleasable_hold(
        operational_source, operational_migration, initiator):
    expected = insert_context(operational_source, initiator_id=initiator)
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        rows = operational_migration.read_rows(cursor, 'org-a')
        assert json.loads(rows['task_read_contexts'][0]['context_json']) == expected
        cursor.execute("SELECT replay_allowed,reasons_json FROM operational_recovery_holds "
            "WHERE source_table='task_read_contexts'")
        hold, = cursor.fetchall()
        assert hold['replay_allowed'] is False
        assert 'ARCHIVE_ONLY' in json.loads(hold['reasons_json'])
    assert snapshot.report()['replay_allowed'] is False


@pytest.mark.parametrize('changes', [{'version': True}, {'organization_id': 'org-b'},
    {'agent_id': 'foreign-agent'}, {'task_id': 'another-task'}, {'initiator_id': ''},
    {'initiator_id': 'user-org-b'}, {'department_id': 'dept-org-b'}])
def test_source_context_scope_and_format_must_match_owned_task(operational_source, changes):
    insert_context(operational_source, **changes)
    with pytest.raises(MigrationConflict):
        extract_operational_history(operational_source, 'org-a')


def test_supplied_snapshot_cannot_bypass_context_scope_validation(
        operational_source, operational_migration):
    insert_context(operational_source)
    snapshot = extract_operational_history(operational_source, 'org-a')
    rows = copy.deepcopy(snapshot.rows)
    value = json.loads(rows['task_read_contexts'][0]['context_json'])
    rows['task_read_contexts'][0]['context_json'] = json.dumps({**value, 'organization_id': 'org-b'})
    with pytest.raises(MigrationConflict):
        operational_migration.validate_rows('org-a', rows)
