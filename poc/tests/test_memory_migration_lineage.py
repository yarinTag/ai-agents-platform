"""Real SQLite/PostgreSQL memory lineage migration boundaries, without live agents."""
import copy
import sqlite3

import pytest

from storage.configuration_snapshot import MigrationConflict
from storage.operational_snapshot import OperationalSnapshot, extract_operational_history, snapshot_digest
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_operational_migration import operational_migration
from poc.tests.test_runner_postgres import journal


FIELDS = ('source_task_id', 'source_run_id')


def set_source(path, field, value):
    assert field in FIELDS
    with sqlite3.connect(path) as connection:
        connection.execute(f'UPDATE project_memories SET {field}=?', (value,))


def other_project_source(path):
    with sqlite3.connect(path) as connection:
        connection.execute('INSERT INTO projects (id,name,working_directory,organization_id,skills,allowed_tools) '
            "VALUES ('project-other','Other','/private/other','org-a','[]','[]')")
        connection.execute('INSERT INTO task_runs (run_id,agent_id,project_id,prompt,status,created_at,organization_id,dependencies) '
            "VALUES ('task-other','agent-a','project-other','Fixture','COMPLETED','2026-12-05','org-a','[]')")


@pytest.mark.parametrize('field', FIELDS)
def test_existing_foreign_source_cannot_be_treated_as_deleted(operational_source, field):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('INSERT INTO agents (id,name,system_prompt,organization_id,department_id) '
            "VALUES ('agent-foreign','Foreign','Fixture','org-b','dept-org-b')")
        connection.execute('INSERT INTO task_runs (run_id,agent_id,prompt,status,created_at,organization_id) '
            "VALUES ('task-foreign','agent-foreign','Fixture','COMPLETED','2026-12-05','org-b')")
    set_source(operational_source, field, 'task-foreign')
    with pytest.raises(MigrationConflict):
        extract_operational_history(operational_source, 'org-a')


@pytest.mark.parametrize('field', FIELDS)
def test_existing_same_org_source_requires_exact_memory_project(operational_source, field):
    other_project_source(operational_source)
    set_source(operational_source, field, 'task-other')
    with pytest.raises(MigrationConflict, match='memory source belongs to another project'):
        extract_operational_history(operational_source, 'org-a')


@pytest.mark.parametrize('field', FIELDS)
def test_empty_declared_source_is_not_source_free(operational_source, field):
    set_source(operational_source, field, '')
    with pytest.raises(MigrationConflict):
        extract_operational_history(operational_source, 'org-a')


def test_both_valid_sources_round_trip_with_quarantine_and_content(operational_source, operational_migration):
    with sqlite3.connect(operational_source) as connection:
        connection.execute("UPDATE project_memories SET source_task_id='task-a',source_run_id='task-a',"
                           'quarantined=1,revision=4')
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute('SELECT source_task_id,source_run_id,quarantined,revision,content FROM project_memories')
        assert dict(cursor.fetchone()) == {
            'source_task_id': 'task-a', 'source_run_id': 'task-a', 'quarantined': 1,
            'revision': 4, 'content': 'private-memory-content'}
        assert operational_migration.read_rows(cursor, 'org-a') == snapshot.rows


@pytest.mark.parametrize('field', FIELDS)
def test_missing_historical_source_is_preserved_without_replay_authority(
        operational_source, operational_migration, field):
    set_source(operational_source, field, 'deleted-source')
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        assert operational_migration.read_rows(cursor, 'org-a')['project_memories'][0][field] == 'deleted-source'
    assert snapshot.report()['replay_allowed'] is False
    assert snapshot.report()['cutover_ready'] is False


@pytest.mark.parametrize('field', FIELDS)
def test_supplied_snapshot_cannot_bypass_same_project_validation(
        operational_source, operational_migration, field):
    other_project_source(operational_source)
    original = extract_operational_history(operational_source, 'org-a')
    rows = copy.deepcopy(original.rows)
    rows['project_memories'][0][field] = 'task-other'
    checksum = snapshot_digest('org-a', rows)
    changed = OperationalSnapshot('org-a', rows, checksum)
    with pytest.raises(MigrationConflict, match='memory source belongs to another project'):
        operational_migration.apply(changed, expected_sha256=checksum)


def test_source_free_legacy_memory_remains_archivable(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('UPDATE project_memories SET source_task_id=NULL,source_run_id=NULL')
    snapshot = extract_operational_history(operational_source, 'org-a')
    memory = snapshot.rows['project_memories'][0]
    assert memory['source_task_id'] is None and memory['source_run_id'] is None
    assert memory['content'] == 'private-memory-content'
