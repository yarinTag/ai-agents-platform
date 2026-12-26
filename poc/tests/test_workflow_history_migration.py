"""Complete P0–P3 evidence migration with real SQLite and disposable PostgreSQL."""
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path
from subprocess import run

import pytest

from persistence import DatabaseManager
from runtime.models import AgentRun, TaskStatus
from storage.configuration_snapshot import MigrationConflict, digest
from storage.connection import ConnectionStore, SourceAuthorityUnavailable
from storage.direct_budget import DirectBudgetContext, reserve_direct
from storage.hosted_budget import settle
from storage.cutover_contracts import parse_source_proof
from storage.operational_snapshot import extract_operational_history
from storage.postgres_cutover_decisions import PostgresCutoverDecisions, PostgresWorkflowCutoverDecisions
from storage.postgres_authorized_workflow_history import PostgresAuthorizedWorkflowHistory
from storage.source_authority import CONFIG_ENV, configured_source_authority
from storage.sqlite_cutover_fence import freeze_source, inspect_frozen, thaw_aborted_source
from storage.workflow_history_postgres import WorkflowHistoryMigration
from storage.workflow_history_snapshot import extract_workflow_history, recovery_holds
from storage.workflow_history_spec import ADDITIONAL_TABLES
from storage.workflows import WorkflowsRepository
from workflows.evaluation_rubric import EvaluationRubric
from workflows.resource_locks import parse_lock_policy
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.test_runner_postgres import journal

CALL_ID = '1' * 32
TOOL_OUTPUT = ('private-redacted-output\n' + 'א' * 8192 + '\ntoken=synthetic-sensitive-value').encode('utf-8')


@pytest.fixture
def workflow_source(operational_source):
    connection_store = ConnectionStore(operational_source, lambda: None)
    repository = WorkflowsRepository(connection_store.connect)
    rubric = EvaluationRubric.model_validate({'output_steps': ['verify'],
        'criteria': [{'id': 'quality', 'instruction': 'Check the result', 'weight': 1}],
        'automatic_sample_percent': 100})
    definition = {'lock_key': 'workflow-resource', 'steps': [{'key': 'verify'}],
                  'settings': {'online_evaluation': rubric.model_dump()}}
    workflow = repository.update_workflow('wf-org-a', definition_json=json.dumps(definition),
                                          cron_expression='* * * * *', is_active=True)
    revision = workflow.revision
    resource = parse_lock_policy(definition).resource_key({})
    slot = '2026-12-01T00:00:00+00:00'
    with connection_store.connect() as con:
        con.execute("INSERT INTO users (id,organization_id,email,full_name,role) VALUES "
                    "('viewer-a','org-a','viewer@example.invalid','Viewer','MEMBER')")
        con.execute("INSERT INTO department_members (id,department_id,user_id,role) VALUES "
                    "('viewer-member','dept-org-a','viewer-a','MEMBER')")
        con.executemany('INSERT INTO workflow_executions (id,workflow_id,trigger_type,trigger_payload,status,department_id) '
            "VALUES (?,'wf-org-a',?,?,?,'dept-org-a')", [
                ('exec-cron', 'CRON', json.dumps({'scheduled_at': slot}), 'QUEUED'),
                ('exec-hook', 'WEBHOOK', '{}', 'RUNNING'),
                ('exec-session', 'MANUAL', '{}', 'WAITING_INPUT'),
                ('exec-eval', 'MANUAL', '{}', 'COMPLETED'),
            ])
        con.execute('''INSERT INTO workflow_schedules (workflow_id,organization_id,department_id,workflow_revision,
            principal_id,expression,next_run_at,last_slot,last_status)
            VALUES ('wf-org-a','org-a','dept-org-a',?,'user-org-a','* * * * *',?,?,'QUEUED')''', (revision, slot, slot))
        con.execute('''INSERT INTO workflow_schedule_deliveries (execution_id,workflow_id,organization_id,department_id,
            workflow_revision,principal_id,scheduled_at,next_publish_at)
            VALUES ('exec-cron','wf-org-a','org-a','dept-org-a',?,'user-org-a',?,?)''', (revision, slot, slot))
        con.execute('''INSERT INTO workflow_resource_locks (organization_id,department_id,resource_key,execution_id,pre_dispatch_until)
            VALUES ('org-a','dept-org-a',?,'exec-hook',12345)''', (resource,))
        con.execute('''INSERT INTO workflow_webhook_dispatches (execution_id,workflow_id,organization_id,department_id,
            workflow_revision,resource_key,ready_at,next_offer_at) VALUES ('exec-hook','wf-org-a','org-a','dept-org-a',?,?,100,101)''',
            (revision, resource))

        con.executemany("INSERT INTO mcp_connectors (id,name,provider,status,organization_id) VALUES (?,?,?,'CONNECTED','org-a')",
                        [('connector-slack', 'Slack', 'slack'), ('connector-github', 'GitHub', 'github')])
        session_id = 'api_' + 'a' * 32
        con.execute('''INSERT INTO task_runs (run_id,agent_id,prompt,status,created_at,organization_id,session_id)
            VALUES ('task-session','agent-a','Private prompt','waiting_input','2026-12-01','org-a',?)''', (session_id,))
        con.execute('''INSERT INTO workflow_step_runs (id,execution_id,step_key,agent_id,status,task_run_id)
            VALUES ('step-session','exec-session','interactive','agent-a','WAITING_INPUT','task-session')''')
        con.execute('''INSERT INTO workflow_agent_sessions (id,execution_id,task_id,step_key,session_id,organization_id,
            department_id,workflow_revision,initiator_id,binding_id,binding_revision,connector_id,credential_version,account,
            channel_id,thread_id,expires_at,provider,opened_at,max_turns,turns,state)
            VALUES ('session-a','exec-session','task-session','interactive',?,'org-a','dept-org-a',?,'user-org-a',
            'deleted-slack-binding',1,'connector-slack','private-version','T1','C1','123.456',800,'slack',100,12,1,'WAITING')''',
            (session_id, revision))
        con.execute('''INSERT INTO workflow_agent_session_inputs (session_owner_id,source_event_id,organization_id,sender_subject,
            sender_id,kind,text,state,received_at) VALUES ('session-a','deleted-source-event','org-a','U1','user-org-a',
            'MESSAGE','private-interactive-reply','QUEUED',101)''')
        con.execute('''INSERT INTO workflow_agent_session_checkpoints (owner_id,checkpoint_json,pause_clean,input_tokens,cost_usd)
            VALUES ('session-a',?,1,5,0.01)''', (json.dumps({'outputs': {'verify': 'private-checkpoint'}}),))
        con.execute('''INSERT INTO workflow_agent_turns (task_id,turn,organization_id,created_at,finished_at,source_json)
            VALUES ('task-session',0,'org-a',100,101,?)''', (json.dumps({'initiator_id': 'user-org-a',
            'connector_id': 'connector-slack', 'binding_id': 'deleted-slack-binding', 'provider': 'slack'}),))

        con.execute('''INSERT INTO workflow_pr_impact_events (organization_id,connector_id,installation_id,repository_id,
            repository,pull_number,pull_id,head_ref,head_sha,opened_at,event_key,state,occurred_at,merge_sha)
            VALUES ('org-a','connector-github','1','2','example/repo',1,3,'branch',?,100,'merged-event','MERGED',200,?)''',
            ('a' * 40, 'b' * 40))
        con.execute('''INSERT INTO workflow_pr_impact_reverts (organization_id,connector_id,installation_id,repository_id,pull_id,
            merge_sha,revert_sha,target_ref,observed_tip,observed_at)
            VALUES ('org-a','connector-github','1','2',3,?,?,'main',?,300)''', ('b' * 40, 'c' * 40, 'd' * 40))
        con.execute('''INSERT INTO workflow_pr_impact_scans (organization_id,execution_id,evidence_id,next_scan_at,lease_token,lease_until)
            VALUES ('org-a','exec-eval','evidence-id',400,'private-scan-token',500)''')
        con.execute('''INSERT INTO workflow_evaluation_run_revisions (execution_id,organization_id,department_id,
            workflow_id,workflow_revision,rubric_sha256) VALUES ('exec-eval','org-a','dept-org-a','wf-org-a',?,?)''',
            (revision, rubric.digest))
        con.execute('''INSERT INTO workflow_online_evaluations (id,organization_id,execution_id,workflow_id,department_id,
            workflow_revision,rubric_sha256,evidence_sha256,provider,model,requested_by,created_at,finished_at,state,score,scores_json)
            VALUES ('judge-a','org-a','exec-eval','wf-org-a','dept-org-a',?,?,?,'anthropic','model','user-org-a',100,101,'SCORED',75,?)''',
            (revision, rubric.digest, 'e' * 64, '{"quality":75}'))
        con.execute('''INSERT INTO workflow_evaluation_jobs (execution_id,organization_id,initiator_id,state,
            next_attempt_at,lease_until,token) VALUES ('exec-eval','org-a','user-org-a','LEASED',200,300,'private-eval-token')''')
        con.execute("UPDATE task_runs SET events=? WHERE run_id='task-a'", (json.dumps([{'type': 'tool_finished',
            'name': 'Read', 'tool_call_id': CALL_ID, 'turn': 1, 'outcome': 'returned', 'output_available': True}]),))
        con.execute('''INSERT INTO task_tool_outputs (task_id,call_id,task_created_at,content,truncated)
            VALUES ('task-a',?,'2026-11-20',?,0)''', (CALL_ID, TOOL_OUTPUT))
    return operational_source


@pytest.fixture
def workflow_migration(journal):
    migration = WorkflowHistoryMigration(journal.connect, 'workflow_history_' + uuid.uuid4().hex[:24])
    try:
        yield migration
    finally:
        from psycopg2 import sql
        with journal.transaction('org-a') as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(migration.namespace)))


@pytest.fixture
def single_workflow_source(workflow_source):
    with ConnectionStore(workflow_source, lambda: None).connect() as con:
        con.execute("DELETE FROM workflow_revisions WHERE workflow_id='wf-org-b'")
        con.execute("DELETE FROM workflows WHERE organization_id='org-b'")
        con.execute("DELETE FROM departments WHERE organization_id='org-b'")
        con.execute("DELETE FROM users WHERE organization_id='org-b'")
        con.execute("DELETE FROM organizations WHERE id='org-b'")
    return workflow_source


def test_workflow_history_preview_retains_all_new_capabilities(workflow_source):
    with pytest.raises(MigrationConflict, match='schedule history requires a separate migration inventory'):
        extract_operational_history(workflow_source, 'org-a')
    snapshot = extract_workflow_history(workflow_source, 'org-a')
    assert snapshot.sha256 == extract_workflow_history(workflow_source, 'org-a').sha256
    report = snapshot.report()
    assert (report['format_version'], report['scope'], report['cutover_ready'], report['replay_allowed']) == (
        5, 'workflow_capability_history', False, False)
    assert len(snapshot.rows) == 77
    assert all(len(snapshot.rows[table.name]) == 1 for table in ADDITIONAL_TABLES)
    assert all(any(key[0] == table.name for key in recovery_holds(snapshot.rows)) for table in ADDITIONAL_TABLES)
    assert any('RESOURCE_OWNER_REQUIRES_RECONCILIATION' in reasons for reasons in recovery_holds(snapshot.rows).values())
    assert snapshot.rows['task_tool_outputs'][0]['content'] == TOOL_OUTPUT
    assert snapshot.rows['workflow_resource_locks'][0]['pre_dispatch_until'] == 12345
    rendered = json.dumps(report) + repr(snapshot)
    for content in ('private-interactive-reply', 'private-redacted-output', 'private-scan-token', 'private-checkpoint', 'private-eval-token'):
        assert content not in rendered
    cli = Path(__file__).resolve().parents[1] / 'migrate_configuration.py'
    preview = run([sys.executable, str(cli), '--source', str(workflow_source), '--organization', 'org-a',
                   '--profile', 'workflow-history'], capture_output=True, text=True, check=True)
    assert json.loads(preview.stdout) == report


def test_workflow_history_preserves_direct_standalone_unknown_reservation(workflow_source):
    db = DatabaseManager(str(workflow_source))
    task = AgentRun('direct-personal', 'agent-a', None, 'Fixture', TaskStatus.RUNNING,
                    datetime.now(), organization_id='org-a')
    db.save_task_run(task)
    context = DirectBudgetContext(task.run_id, task.agent_id, 'org-a', 'dept-org-a', 'fixture-model', 'fixture', '7')
    identity = reserve_direct(db, context, 0.05, {'provider': 'fixture', 'rates': [2, 3]})
    settle(db, identity)
    snapshot = extract_workflow_history(workflow_source, 'org-a')
    row, = [row for row in snapshot.rows['hosted_model_requests'] if row['id'] == identity]
    assert (row['execution_id'], row['task_id'], row['state'], row['reserved_micros'], row['charged_micros']) == (
        'direct_personal:' + task.run_id, task.run_id, 'UNKNOWN', 50_000, None)
    assert 'RETAIN_UNRESOLVED_BUDGET_RESERVATION' in recovery_holds(snapshot.rows)[
        'hosted_model_requests', digest([identity])]


@pytest.mark.parametrize('mutation', [
    "UPDATE workflow_webhook_dispatches SET resource_key='incorrect'",
    "UPDATE workflow_agent_sessions SET step_key='foreign-step'",
    "UPDATE workflow_online_evaluations SET score=74",
    "UPDATE task_tool_outputs SET task_created_at='2026-12-12'",
    "UPDATE workflow_schedule_deliveries SET principal_id='user-org-b'",
    "UPDATE workflow_pr_impact_reverts SET merge_sha='missing'",
])
def test_workflow_history_rejects_inconsistent_source_evidence(workflow_source, mutation):
    with sqlite3.connect(workflow_source) as con:
        con.execute(mutation)
    with pytest.raises(MigrationConflict):
        extract_workflow_history(workflow_source, 'org-a')


def test_postgres_workflow_history_keeps_exact_rows_and_holds(workflow_source, workflow_migration):
    snapshot = extract_workflow_history(workflow_source, 'org-a')
    first = workflow_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    assert first == workflow_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    assert first['format_version'] == 5 and not first['cutover_ready'] and not first['replay_allowed']
    with workflow_migration.transaction('org-a') as cursor:
        assert workflow_migration.read_rows(cursor, 'org-a') == snapshot.rows
        cursor.execute('SELECT source_table,record_key,replay_allowed FROM operational_recovery_holds')
        records = {(row['source_table'], row['record_key']): row['replay_allowed'] for row in cursor.fetchall()}
        assert records == {key: False for key in recovery_holds(snapshot.rows)}
    with workflow_migration.transaction('org-b') as cursor:
        cursor.execute('SELECT count(*) AS count FROM workflow_agent_session_inputs')
        assert cursor.fetchone()['count'] == 0
        cursor.execute('SELECT count(*) AS count FROM operational_recovery_holds')
        assert cursor.fetchone()['count'] == 0
    with workflow_migration.transaction('org-a') as cursor:
        cursor.execute("DELETE FROM operational_recovery_holds WHERE source_table='task_tool_outputs'")
    with pytest.raises(MigrationConflict, match='Operational recovery hold is missing'):
        workflow_migration.apply(snapshot, expected_sha256=snapshot.sha256)


def test_workflow_history_freeze_guards_every_additional_table(single_workflow_source):
    snapshot = extract_workflow_history(single_workflow_source, 'org-a')
    with sqlite3.connect(single_workflow_source) as old_writer:
        proof = freeze_source(single_workflow_source, 'org-a', 'user-org-a', 'e' * 32,
                              expected_sha256=snapshot.sha256, profile='workflow-history')
        assert proof.schema_version == 2 and inspect_frozen(single_workflow_source, 'org-a') == proof
        with pytest.raises(MigrationConflict, match='Invalid historical JSON'):
            parse_source_proof('{"schema_version":1,' + proof.model_dump_json()[1:])
        assert freeze_source(single_workflow_source, 'org-a', 'user-org-a', proof.cutover_id,
                             expected_sha256=snapshot.sha256, profile='workflow-history') == proof
        for table in ADDITIONAL_TABLES:
            column = table.columns[0][0]
            with pytest.raises(sqlite3.IntegrityError, match='SOURCE_AUTHORITY_FROZEN'):
                old_writer.execute(f'UPDATE {table.name} SET {column}={column}')
            old_writer.rollback()
    with pytest.raises(MigrationConflict, match='downgraded'):
        freeze_source(single_workflow_source, 'org-a', 'user-org-a', 'f' * 32, expected_sha256=snapshot.sha256)


def test_workflow_history_cutover_stages_and_requires_matching_external_abort(single_workflow_source,
                                                                                workflow_migration, tmp_path, monkeypatch):
    snapshot = extract_workflow_history(single_workflow_source, 'org-a')
    proof = freeze_source(single_workflow_source, 'org-a', 'user-org-a', 'e' * 32,
                          expected_sha256=snapshot.sha256, profile='workflow-history')
    workflow_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    decisions = PostgresWorkflowCutoverDecisions(workflow_migration.connect, workflow_migration.namespace)
    decisions.initialize('org-a', 'user-org-a')
    with pytest.raises(MigrationConflict, match='schema is not initialized'):
        PostgresCutoverDecisions(workflow_migration.connect, workflow_migration.namespace).initialize('org-a', 'user-org-a')
    staged = decisions.stage('org-a', single_workflow_source, 'user-org-a')
    assert staged == {'cutover_id': proof.cutover_id, 'state': 'STAGED', 'revision': 1,
                      'snapshot_sha256': proof.snapshot_sha256, 'activation_allowed': False}
    with pytest.raises(MigrationConflict, match='Durable target abort'):
        thaw_aborted_source(single_workflow_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    dsn_file = tmp_path / 'target-dsn'
    dsn_file.write_text(os.environ['RUNNER_TEST_POSTGRES_DSN'], encoding='utf-8')
    dsn_file.chmod(0o600)
    config_file = tmp_path / 'workflow-authority.json'
    config = {'organization_id': 'org-a', 'cutover_id': proof.cutover_id, 'namespace': decisions.namespace,
              'source_path': str(single_workflow_source), 'target_dsn_file': str(dsn_file), 'profile': 'workflow-history'}
    config_file.write_text(json.dumps(config), encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(config_file))
    store = ConnectionStore(single_workflow_source, lambda: None,
                            external_authority=configured_source_authority(single_workflow_source))
    with pytest.raises(SourceAuthorityUnavailable):
        with store.connect():
            pytest.fail('A staged v5 target permitted source access.')
    assert decisions.abort('org-a', proof.cutover_id, 1, 'user-org-a')['state'] == 'ABORTED'
    thaw_aborted_source(single_workflow_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    with store.connect() as connection:
        assert connection.execute('SELECT count(*) FROM workflow_online_evaluations').fetchone()[0] == 1
    config.pop('profile')
    config_file.write_text(json.dumps(config), encoding='utf-8')
    wrong_profile = ConnectionStore(single_workflow_source, lambda: None,
                                    external_authority=configured_source_authority(single_workflow_source))
    with pytest.raises(SourceAuthorityUnavailable):
        with wrong_profile.connect():
            pytest.fail('A legacy authority profile opened a v5 source.')


def test_v5_archive_views_recheck_current_authority_and_each_tool_page(workflow_source, workflow_migration):
    with sqlite3.connect(workflow_source) as connection:
        connection.execute("UPDATE workflow_executions SET created_at='2026-11-20',total_cost_usd=0.25 WHERE id='exec-a'")
        connection.execute("UPDATE workflow_builder_jobs SET cost_source='API_KEY',cost_usd=0.125 WHERE id='builder-a'")
        connection.executemany('''INSERT INTO hosted_model_requests (id,organization_id,department_id,execution_id,task_id,
            model,reserved_micros,charged_micros,state,pricing_json,created_at)
            VALUES (?,'org-a','dept-org-a',?,?,'fixture',500000,?,'SETTLED','{}','2026-11-20')''',
            [('booked-fixture', 'exec-a', 'task-a', 250000), ('unbooked-fixture', 'standalone-model', 'standalone-model', 125000)])
    snapshot = extract_workflow_history(workflow_source, 'org-a')
    workflow_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    history = PostgresAuthorizedWorkflowHistory(workflow_migration.connect, workflow_migration.namespace)
    schedule = history.get_workflow_schedule('org-a', 'wf-org-a', actor_id='user-org-a')
    assert schedule['expression'] == '* * * * *' and schedule['archive_only'] and not schedule['replay_allowed']
    with pytest.raises(PermissionError):
        history.get_workflow_schedule('org-a', 'wf-org-a', actor_id='viewer-a')
    budget = history.get_department_budget_projection('org-a', 'dept-org-a', '2026-11', actor_id='user-org-a')
    assert budget['booked_micros'] == 500000 and budget['reserved_micros'] == 1250000
    assert budget['remaining_micros'] == budget['monthly_budget_micros'] - 1750000 and budget['non_executable']
    with pytest.raises(PermissionError):
        history.get_department_budget_projection('org-a', 'dept-org-a', '2026-11', actor_id='viewer-a')

    evidence = history.get_execution_evidence('org-a', 'exec-eval', actor_id='viewer-a', limit=1)
    assert evidence['evaluations']['items'][0]['score'] == 75
    assert evidence['evaluation_jobs']['items'][0]['state'] == 'LEASED'
    assert 'private-eval-token' not in str(evidence) and 'private-scan-token' not in str(evidence)
    sessions = history.get_execution_evidence('org-a', 'exec-session', actor_id='viewer-a')['sessions']['items']
    assert sessions[0]['state'] == 'WAITING'
    assert 'session_id' not in sessions[0] and 'credential_version' not in sessions[0]

    page1 = history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 0, actor_id='viewer-a')
    page2 = history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 1, actor_id='viewer-a')
    assert len(page1['text']) == 8192 and page1['next_page'] == 1 and page2['next_page'] is None
    assert not page1['truncated'] and 'token=[REDACTED]' in page2['text']
    assert 'synthetic-sensitive-value' not in page2['text']
    assert history.get_tool_output_page('org-a', 'exec-a', 'step-a', '2' * 32, 0, actor_id='viewer-a') is None
    assert history.get_tool_output_page('org-a', 'exec-eval', 'step-a', CALL_ID, 0, actor_id='viewer-a') is None
    assert history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 2, actor_id='viewer-a') is None
    with pytest.raises(PermissionError):
        history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 0, actor_id='user-org-b')
    with workflow_migration.transaction('org-a') as cursor:
        cursor.execute("DELETE FROM department_members WHERE user_id='viewer-a'")
    with pytest.raises(PermissionError):
        history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 1, actor_id='viewer-a')
    with pytest.raises(PermissionError):
        history.get_execution_evidence('org-a', 'exec-eval', actor_id='viewer-a')
    with workflow_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE operational_recovery_holds SET reasons_json='[\"ARCHIVE_ONLY\"]' WHERE source_table='task_tool_outputs'")
    with pytest.raises(MigrationConflict, match='hold is missing or changed'):
        history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 0, actor_id='user-org-a')
    with workflow_migration.transaction('org-a') as cursor:
        cursor.execute("DELETE FROM operational_recovery_holds WHERE source_table='hosted_model_requests'")
    with pytest.raises(MigrationConflict, match='reservation hold'):
        history.get_department_budget_projection('org-a', 'dept-org-a', '2026-11', actor_id='user-org-a')
    with workflow_migration.transaction('org-a') as cursor:
        cursor.execute("DELETE FROM operational_recovery_holds WHERE source_table='task_tool_outputs'")
    with pytest.raises(MigrationConflict, match='hold is missing or changed'):
        history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 0, actor_id='user-org-a')
