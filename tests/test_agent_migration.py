"""Source-only migration cases using real SQLite/PostgreSQL, never live agents."""
import json
from contextlib import closing
import sqlite3
import uuid

import pytest

from storage.agent_postgres import AgentHistoryMigration
from storage.agent_snapshot import extract_agent_history
from storage.configuration_snapshot import MigrationConflict
from storage.event_schema import initialize as event_schema
from storage.postgres_agent_history import PostgresAgentHistory
from tests.test_configuration_migration import source, authorize_admin
from tests.test_execution_migration import history_source
from tests.test_runner_postgres import journal


@pytest.fixture
def agent_source(history_source):
    with closing(sqlite3.connect(history_source)) as connection, connection:
        event_schema(connection)
        connection.execute('INSERT INTO projects '
            '(id,name,working_directory,organization_id,skills,allowed_tools) '
            "VALUES ('project-a','Private project','/private/source','org-a','[]','[]')")
        connection.execute("UPDATE agents SET skills='[]',allowed_tools='[]',"
            "allowed_child_ids='[]',allowed_peer_ids='[]',mcp_permissions='[]' WHERE id='agent-a'")
        connection.execute("UPDATE task_runs SET project_id='project-a',session_id='private-session',"
            "prompt='private-task-prompt',result='private-result',dependencies='[]' WHERE run_id='task-a'")
        connection.execute('INSERT INTO skills (id,name,content,project_id,organization_id) '
            "VALUES ('skill-a','Private skill','private-skill-content','project-a','org-a')")
        connection.execute('INSERT INTO mcp_connectors (id,name,provider,status,organization_id) '
            "VALUES ('connector-a','Internal Git','gitlab','CONNECTED','org-a')")
        connection.execute('INSERT INTO mcp_agent_permissions (id,agent_id,connector_id,tool_id) '
            "VALUES ('permission-a','agent-a','connector-a','read_file')")
        connection.execute('INSERT INTO mcp_tool_calls '
            '(id,connector_id,tool_id,agent_id,task_id,status,arguments,result,started_at) '
            "VALUES ('call-a','connector-a','read_file','agent-a','task-a','STARTED',"
            "'private-arguments','private-provider-result','2026-11-27')")
        connection.execute('INSERT INTO agent_templates (id,name,role,system_prompt) '
            "VALUES ('template-a','Owned template','WORKER','private-template-content')")
        connection.execute('INSERT INTO agent_templates (id,name,role,system_prompt) '
            "VALUES ('system-template','Global template','WORKER','not-tenant-owned')")
        connection.execute('INSERT INTO access_resource_owners VALUES (?,?,?)',
                           ('template', 'template-a', 'org-a'))
        connection.execute('INSERT INTO access_resource_owners VALUES (?,?,?)',
                           ('skill', 'skill-a', 'org-a'))
    return history_source


@pytest.fixture
def agent_migration(journal):
    value = AgentHistoryMigration(journal.connect, 'agents_' + uuid.uuid4().hex)
    try:
        yield value
    finally:
        from psycopg2 import sql
        with journal.transaction('org-a') as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(
                sql.Identifier(value.namespace)))


def test_v3_preview_captures_authority_without_claiming_cutover_or_exposing_content(agent_source):
    snapshot = extract_agent_history(agent_source, 'org-a')
    assert len(snapshot.rows) == 37
    assert [row['id'] for row in snapshot.rows['agent_templates']] == ['template-a']
    assert snapshot.rows['mcp_agent_permissions'][0]['tool_id'] == 'read_file'
    assert snapshot.rows['task_runs'][0]['status'] == 'WAITING_APPROVAL'
    report = snapshot.report()
    assert report['format_version'] == 3 and report['held_tasks'] == 1
    assert not report['cutover_ready'] and not report['replay_allowed']
    assert 'private-task-prompt' not in json.dumps(report)
    assert 'private-template-content' not in repr(snapshot)
    assert snapshot.sha256 == extract_agent_history(agent_source, 'org-a').sha256


@pytest.mark.parametrize('statement', [
    "UPDATE agents SET department_id='dept-org-b' WHERE id='agent-a'",
    "UPDATE task_runs SET organization_id=NULL WHERE run_id='task-a'",
    "UPDATE skills SET organization_id='org-b' WHERE id='skill-a'",
    "UPDATE mcp_connectors SET organization_id='org-b' WHERE id='connector-a'",
    "UPDATE access_resource_owners SET organization_id='org-b' WHERE resource_id='skill-a'",
])
def test_foreign_and_unowned_authority_are_not_inferred(agent_source, statement):
    with sqlite3.connect(agent_source) as connection:
        connection.execute(statement)
    with pytest.raises(MigrationConflict):
        extract_agent_history(agent_source, 'org-a')


def test_surviving_foreign_dependency_is_not_treated_as_deleted(agent_source):
    with sqlite3.connect(agent_source) as connection:
        connection.execute('INSERT INTO agents (id,name,system_prompt,organization_id) '
                           "VALUES ('agent-b','B','Fixture','org-b')")
        connection.execute('INSERT INTO task_runs (run_id,agent_id,prompt,status,created_at,organization_id) '
                           "VALUES ('foreign-task','agent-b','Fixture','completed','2026-11-27','org-b')")
        connection.execute("UPDATE task_runs SET dependencies='[\"foreign-task\"]' WHERE run_id='task-a'")
    with pytest.raises(MigrationConflict, match='surviving reference'):
        extract_agent_history(agent_source, 'org-a')


@pytest.mark.parametrize('statement', [
    "UPDATE agents SET parent_id='agent-a' WHERE id='agent-a'",
    "UPDATE task_runs SET parent_task_id='task-a' WHERE run_id='task-a'",
])
def test_hierarchy_cycles_are_rejected(agent_source, statement):
    with sqlite3.connect(agent_source) as connection:
        connection.execute(statement)
    with pytest.raises(MigrationConflict, match='cycle'):
        extract_agent_history(agent_source, 'org-a')


def test_duplicate_json_permission_keys_do_not_get_normalized(agent_source):
    with sqlite3.connect(agent_source) as connection:
        connection.execute('UPDATE task_runs SET structured_result=?', ('{"ok":false,"ok":true}',))
    with pytest.raises(MigrationConflict, match='Invalid historical JSON'):
        extract_agent_history(agent_source, 'org-a')


def test_deleted_dependency_is_preserved_as_held_evidence(agent_source, agent_migration):
    with sqlite3.connect(agent_source) as connection:
        connection.execute("UPDATE task_runs SET dependencies='[\"deleted-task\"]' WHERE run_id='task-a'")
    snapshot = extract_agent_history(agent_source, 'org-a')
    agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with agent_migration.transaction('org-a') as cursor:
        cursor.execute('SELECT reasons_json FROM task_recovery_holds')
        assert 'MISSING_TASK_LINEAGE' in json.loads(cursor.fetchone()['reasons_json'])
        cursor.execute("SELECT 1 FROM task_runs WHERE run_id='deleted-task'")
        assert cursor.fetchone() is None


def test_v3_cannot_silently_upgrade_an_existing_v2_namespace(agent_source, agent_migration):
    from storage.execution_postgres import ExecutionHistoryMigration
    from storage.execution_snapshot import extract_execution_history
    previous = ExecutionHistoryMigration(agent_migration.connect, agent_migration.namespace)
    older = extract_execution_history(agent_source, 'org-a')
    previous.apply(older, expected_sha256=older.sha256)
    current = extract_agent_history(agent_source, 'org-a')
    with pytest.raises(MigrationConflict, match='schema version'):
        agent_migration.apply(current, expected_sha256=current.sha256)


def test_step_task_agent_mismatch_is_not_hidden_by_same_tenant(agent_source):
    with sqlite3.connect(agent_source) as connection:
        connection.execute('INSERT INTO agents (id,name,system_prompt,organization_id) '
                           "VALUES ('other-agent','Other','Fixture','org-a')")
        connection.execute("UPDATE workflow_step_runs SET agent_id='other-agent' WHERE id='step-a'")
    with pytest.raises(MigrationConflict, match='step and task agent differ'):
        extract_agent_history(agent_source, 'org-a')


def test_import_preserves_all_rows_and_both_task_and_execution_holds(agent_source, agent_migration):
    snapshot = extract_agent_history(agent_source, 'org-a')
    report = agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    assert report == agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    assert report['held_tasks'] == report['held_executions'] == 1
    with agent_migration.transaction('org-a') as cursor:
        assert agent_migration.read_rows(cursor, 'org-a') == snapshot.rows
        for table in ('task_recovery_holds', 'execution_recovery_holds'):
            cursor.execute('SELECT * FROM ' + table)
            hold = cursor.fetchone()
            assert hold['source_sha256'] == snapshot.sha256 and not hold['replay_allowed']
        cursor.execute('SELECT reasons_json FROM task_recovery_holds')
        reasons = json.loads(cursor.fetchone()['reasons_json'])
        assert 'LEGACY_RUNTIME_SESSION_NOT_RESUMABLE' in reasons
        assert 'TOOL_EFFECT_REQUIRES_RECONCILIATION' in reasons
    view = PostgresAgentHistory(agent_migration.connect, agent_migration.namespace)
    task = view.get_task('org-a', 'task-a', validator=authorize_admin)
    assert task['status'] == 'WAITING_APPROVAL' and not task['replay_allowed']
    assert not {'prompt', 'result', 'events', 'session_id'} & task.keys()
    agent = view.get_agent('org-a', 'agent-a', validator=authorize_admin)
    assert 'system_prompt' not in agent and 'mcp_permissions' not in agent
    with pytest.raises(MigrationConflict, match='cannot dispatch'):
        view.claim_task()
    with pytest.raises(MigrationConflict, match='read-only'):
        view.save_agent()
    with pytest.raises(MigrationConflict, match='not current execution authority'):
        view.capture_policies()


@pytest.mark.parametrize('table', ['task_recovery_holds', 'execution_recovery_holds'])
def test_missing_recovery_hold_cannot_be_recreated_on_retry(agent_source, agent_migration, table):
    snapshot = extract_agent_history(agent_source, 'org-a')
    agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with agent_migration.transaction('org-a') as cursor:
        cursor.execute('DELETE FROM ' + table)
    with pytest.raises(MigrationConflict, match='hold is missing'):
        agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)


def test_source_change_and_mismatched_preview_do_not_merge(agent_source, agent_migration):
    snapshot = extract_agent_history(agent_source, 'org-a')
    with pytest.raises(MigrationConflict, match='approved preview'):
        agent_migration.apply(snapshot, expected_sha256='0' * 64)
    agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with sqlite3.connect(agent_source) as connection:
        connection.execute("UPDATE agents SET name='Updated' WHERE id='agent-a'")
    changed = extract_agent_history(agent_source, 'org-a')
    with pytest.raises(MigrationConflict, match='another snapshot'):
        agent_migration.apply(changed, expected_sha256=changed.sha256)


def test_rls_and_current_reader_revocation_cover_new_tables(agent_source, agent_migration):
    snapshot = extract_agent_history(agent_source, 'org-a')
    agent_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with agent_migration.transaction('org-b') as cursor:
        for table in ('agents', 'projects', 'skills', 'task_runs', 'mcp_agent_permissions',
                      'mcp_tool_calls', 'agent_templates', 'access_resource_owners', 'task_recovery_holds'):
            cursor.execute('SELECT * FROM ' + table)
            assert cursor.fetchall() == []
    view = PostgresAgentHistory(agent_migration.connect, agent_migration.namespace)
    assert view.get_task('org-b', 'task-a', validator=authorize_admin) is None
    with agent_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE users SET status='SUSPENDED' WHERE id='user-org-a'")
    with pytest.raises(MigrationConflict, match='Current administrator'):
        view.get_task('org-a', 'task-a', validator=authorize_admin)
