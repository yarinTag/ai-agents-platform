"""Real SQLite/PostgreSQL operational migration source; deliberately unexecuted."""
import json
import sqlite3
import uuid

import pytest

from storage.configuration_snapshot import MigrationConflict
from storage.operational_postgres import OperationalHistoryMigration
from storage.operational_snapshot import extract_operational_history
from storage.postgres_operational_history import PostgresOperationalHistory
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_configuration_migration import source, authorize_admin
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.test_runner_postgres import journal


@pytest.fixture
def operational_migration(journal):
    value = OperationalHistoryMigration(journal.connect, 'operations_' + uuid.uuid4().hex)
    try:
        yield value
    finally:
        from psycopg2 import sql
        with journal.transaction('org-a') as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(
                sql.Identifier(value.namespace)))


def test_preview_covers_operational_inventory_without_exposing_content(operational_source):
    first = extract_operational_history(operational_source, 'org-a')
    assert len(first.rows) == 62
    assert first.sha256 == extract_operational_history(operational_source, 'org-a').sha256
    assert first.rows['channel_ingress_outbox'][0]['lease_token'] == 'private-lease-token'
    assert first.rows['hosted_model_requests'][0]['reserved_micros'] == 1250000
    report = first.report()
    assert report['format_version'] == 4 and report['held_operational_records'] > 0
    assert not report['replay_allowed'] and not report['cutover_ready']
    assert 'private-lease-token' not in json.dumps(report)
    assert 'private-chat-content' not in repr(first)
    assert 'private-invite-token' not in json.dumps(report)


def test_memory_quarantine_and_revision_survive_operational_import(operational_source, operational_migration):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('UPDATE project_memories SET quarantined=1,revision=9')
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute('SELECT quarantined,revision,content FROM project_memories')
        row = cursor.fetchone()
        assert (row['quarantined'], row['revision']) == (1, 9)
        assert row['content'] == 'private-memory-content'
        assert operational_migration.read_rows(cursor, 'org-a') == snapshot.rows


@pytest.mark.parametrize('quarantined,revision', [(2, 9), (-1, 1), (0, 0), (1, -5)])
def test_invalid_memory_review_state_cannot_enter_snapshot(operational_source, quarantined, revision):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('PRAGMA ignore_check_constraints=ON')
        connection.execute('UPDATE project_memories SET quarantined=?,revision=?', (quarantined, revision))
    with pytest.raises(MigrationConflict, match='memory quarantine or revision'):
        extract_operational_history(operational_source, 'org-a')


def test_atomic_import_preserves_raw_states_budget_and_three_hold_layers(
        operational_source, operational_migration):
    snapshot = extract_operational_history(operational_source, 'org-a')
    report = operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    assert report == operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        assert operational_migration.read_rows(cursor, 'org-a') == snapshot.rows
        cursor.execute("SELECT status,lease_token FROM channel_ingress_outbox WHERE event_id='event-a'")
        assert dict(cursor.fetchone()) == dict(status='PROCESSING', lease_token='private-lease-token')
        cursor.execute("SELECT state,reserved_micros,charged_micros FROM hosted_model_requests WHERE id='budget-a'")
        assert dict(cursor.fetchone()) == dict(state='UNKNOWN', reserved_micros=1250000, charged_micros=None)
        for table in ('execution_recovery_holds', 'task_recovery_holds', 'operational_recovery_holds'):
            cursor.execute('SELECT * FROM ' + table)
            records = cursor.fetchall()
            assert records and all(not r['replay_allowed'] and r['source_sha256'] == snapshot.sha256 for r in records)
        cursor.execute("SELECT reasons_json FROM operational_recovery_holds WHERE source_table='hosted_model_requests'")
        assert 'RETAIN_UNRESOLVED_BUDGET_RESERVATION' in json.loads(cursor.fetchone()['reasons_json'])


@pytest.mark.parametrize('table', ['operational_recovery_holds', 'task_recovery_holds', 'execution_recovery_holds'])
def test_missing_hold_is_not_repaired_by_import_retry(operational_source, operational_migration, table):
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute('DELETE FROM ' + table)
    with pytest.raises(MigrationConflict, match='hold is missing'):
        operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)


@pytest.mark.parametrize('statement', [
    "UPDATE identity_challenges SET user_id='user-org-b' WHERE id='challenge-a'",
    "UPDATE org_invitations SET department_id='dept-org-b' WHERE id='invite-a'",
    "UPDATE hosted_model_requests SET organization_id='org-b' WHERE id='budget-a'",
    "UPDATE workflow_builder_jobs SET department_id='dept-org-b' WHERE id='builder-a'",
    "UPDATE channel_trigger_dispatches SET workflow_id='wf-org-b' WHERE event_id='event-a'",
])
def test_foreign_operational_relationship_is_not_filtered_away(operational_source, statement):
    with sqlite3.connect(operational_source) as connection:
        connection.execute(statement)
    with pytest.raises(MigrationConflict):
        extract_operational_history(operational_source, 'org-a')


def test_foreign_conversation_link_cannot_be_classified_as_deleted(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('INSERT INTO agents (id,name,system_prompt,organization_id) '
                           "VALUES ('agent-b','B','Fixture','org-b')")
        connection.execute("INSERT INTO agent_conversations (id,agent_id) VALUES ('foreign-session','agent-b')")
        connection.execute("UPDATE agent_conversations SET supervisor_session_id='foreign-session' WHERE id='conversation-a'")
    with pytest.raises(MigrationConflict, match='operational reference'):
        extract_operational_history(operational_source, 'org-a')


def test_duplicate_log_json_cannot_hide_conflicting_ownership(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('UPDATE event_log SET payload=? WHERE id=?',
            ('{"organization_id":"org-b","organization_id":"org-a"}', 'log-a'))
    with pytest.raises(MigrationConflict, match='Invalid historical JSON'):
        extract_operational_history(operational_source, 'org-a')


def test_log_payload_conflicting_with_anchor_is_rejected(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('UPDATE audit_logs SET details=? WHERE id=?',
                           ('{"organization_id":"org-b"}', 'audit-a'))
    with pytest.raises(MigrationConflict, match='ownership conflicts'):
        extract_operational_history(operational_source, 'org-a')


def test_unattributed_global_logs_are_not_claimed_for_a_tenant(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('INSERT INTO event_log (id,sequence_number,event_type,payload,source,timestamp) '
                           "VALUES ('global-event',2,'SYSTEM','{}','server','2026-11-27')")
    snapshot = extract_operational_history(operational_source, 'org-a')
    assert [row['id'] for row in snapshot.rows['event_log']] == ['log-a']


def test_channel_dispatch_requires_exact_pinned_revision(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('UPDATE channel_trigger_dispatches SET workflow_revision=999')
    with pytest.raises(MigrationConflict, match='pinned workflow revision'):
        extract_operational_history(operational_source, 'org-a')


def test_changed_snapshot_and_target_are_not_merged(operational_source, operational_migration):
    snapshot = extract_operational_history(operational_source, 'org-a')
    with pytest.raises(MigrationConflict, match='approved preview'):
        operational_migration.apply(snapshot, expected_sha256='0' * 64)
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE channel_ingress_outbox SET attempts=attempts+1")
    with pytest.raises(MigrationConflict, match='checksums differ'):
        operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)


def test_force_rls_covers_content_and_replay_holds(operational_source, operational_migration):
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    with operational_migration.transaction('org-b') as cursor:
        for table in ('identity_challenges', 'channel_ingress_outbox', 'chat_messages',
                      'project_memories', 'event_log', 'audit_logs', 'hosted_model_requests',
                      'operational_recovery_holds'):
            cursor.execute('SELECT * FROM ' + table)
            assert cursor.fetchall() == []


def test_current_authorized_views_never_return_tokens_text_or_sessions(operational_source, operational_migration):
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    view = PostgresOperationalHistory(operational_migration.connect, operational_migration.namespace)
    event = view.get_ingress_event('org-a', 'event-a', validator=authorize_admin)
    assert event['outbox']['status'] == 'PROCESSING' and not event['replay_allowed']
    assert not {'lease_token', 'channel_id', 'sender_id', 'text'} & event.keys()
    assert 'private' not in json.dumps(event)
    budget = view.get_hosted_request('org-a', 'budget-a', validator=authorize_admin)
    assert budget['reserved_micros'] == 1250000 and budget['state'] == 'UNKNOWN'
    conversation = view.get_conversation('org-a', 'conversation-a', validator=authorize_admin)
    assert not {'runtime_session_id', 'claude_session_id', 'title'} & conversation.keys()
    assert view.get_ingress_event('org-b', 'event-a', validator=authorize_admin) is None
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE users SET status='SUSPENDED' WHERE id='user-org-a'")
    with pytest.raises(MigrationConflict, match='Current administrator'):
        view.get_ingress_event('org-a', 'event-a', validator=authorize_admin)


def test_v4_does_not_silently_upgrade_a_v3_namespace(operational_source, operational_migration):
    from storage.agent_postgres import AgentHistoryMigration
    from storage.agent_snapshot import extract_agent_history
    previous = AgentHistoryMigration(operational_migration.connect, operational_migration.namespace)
    older = extract_agent_history(operational_source, 'org-a')
    previous.apply(older, expected_sha256=older.sha256)
    current = extract_operational_history(operational_source, 'org-a')
    with pytest.raises(MigrationConflict, match='schema version'):
        operational_migration.apply(current, expected_sha256=current.sha256)


def test_unknown_source_table_is_not_silently_omitted(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('CREATE TABLE unreviewed_state (id TEXT PRIMARY KEY)')
    with pytest.raises(MigrationConflict, match='outside the reviewed operational inventory'):
        extract_operational_history(operational_source, 'org-a')


def test_saved_tool_output_is_excluded_from_operational_history(operational_source):
    before = extract_operational_history(operational_source, 'org-a')
    with sqlite3.connect(operational_source) as connection:
        inserted = connection.execute("""
            INSERT INTO task_tool_outputs (task_id, call_id, task_created_at, content, truncated)
            SELECT run_id, ?, created_at, ?, 0 FROM task_runs WHERE organization_id='org-a' LIMIT 1
        """, ('a' * 32, b'diagnostic text'))
        assert inserted.rowcount == 1
    after = extract_operational_history(operational_source, 'org-a')
    assert 'task_tool_outputs' not in after.rows
    assert after.sha256 == before.sha256
