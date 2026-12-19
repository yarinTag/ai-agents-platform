"""Real SQLite/PostgreSQL cutover decision, abort and source-thaw contracts."""
import shutil
import sqlite3
import json
import os

import pytest

from storage.configuration_snapshot import MigrationConflict
from storage.connection import ConnectionStore, SourceAuthorityUnavailable
from storage.source_authority import CONFIG_ENV, configured_source_authority
from storage.sqlite_cutover_fence import freeze_source, inspect_frozen, thaw_aborted_source
from poc.tests.cutover_test_support import single_org_source, decisions
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_operational_migration import operational_migration
from poc.tests.test_runner_postgres import journal


def freeze(path, identifier='a' * 32):
    from storage.operational_snapshot import extract_operational_history
    snapshot = extract_operational_history(path, 'org-a')
    return freeze_source(path, 'org-a', 'user-org-a', identifier, expected_sha256=snapshot.sha256)


def test_target_stage_reverifies_real_rows_holds_and_source(single_org_source, decisions):
    proof = freeze(single_org_source)
    first = decisions.stage('org-a', single_org_source, 'user-org-a')
    assert first == decisions.stage('org-a', single_org_source, 'user-org-a')
    assert first == dict(cutover_id=proof.cutover_id, state='STAGED', revision=1,
                         snapshot_sha256=proof.snapshot_sha256, activation_allowed=False)
    with pytest.raises(MigrationConflict, match='Durable target abort'):
        thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    assert inspect_frozen(single_org_source, 'org-a') == proof


def test_abort_is_durable_before_source_thaw_and_never_reopens_same_id(single_org_source, decisions, tmp_path):
    proof = freeze(single_org_source)
    store = ConnectionStore(single_org_source, lambda: None)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    with pytest.raises(MigrationConflict, match='revision changed'):
        decisions.abort('org-a', proof.cutover_id, 999, 'user-org-a')
    aborted = decisions.abort('org-a', proof.cutover_id, 1, 'user-org-a')
    assert aborted == decisions.abort('org-a', proof.cutover_id, 1, 'user-org-a')
    assert aborted['revision'] == 2 and not aborted['activation_allowed']
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        with store.connect():
            pytest.fail('Target abort alone opened the frozen SQLite source.')
    thawed = thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    assert thawed['source_state'] == 'THAWED' and not thawed['dispatch_allowed']
    assert thawed == thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    with store.connect() as connection:
        connection.execute("UPDATE task_runs SET result='source restored after abort' WHERE run_id='task-a'")
    copied = tmp_path / 'copied-thawed.sqlite'
    shutil.copyfile(single_org_source, copied)
    with pytest.raises(SourceAuthorityUnavailable, match='identity could not be verified'):
        with ConnectionStore(copied, lambda: None).connect():
            pytest.fail('Copied source inherited another physical file\'s thaw.')
    with pytest.raises(MigrationConflict, match='aborted cutover identity'):
        freeze_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id,
                      expected_sha256=proof.snapshot_sha256)


@pytest.mark.parametrize('damage', ['content', 'holds'])
def test_failed_target_verification_has_explicit_abort_path(single_org_source, decisions, damage):
    proof = freeze(single_org_source)
    with decisions.transaction('org-a') as cursor:
        if damage == 'content':
            cursor.execute("UPDATE task_runs SET result='target drift' WHERE run_id='task-a'")
        else:
            cursor.execute('DELETE FROM operational_recovery_holds')
    with pytest.raises(MigrationConflict):
        decisions.stage('org-a', single_org_source, 'user-org-a')
    assert decisions.record_abort('org-a', single_org_source, 'user-org-a')['state'] == 'ABORTED'
    with decisions.transaction('org-a') as cursor:
        cursor.execute('SELECT staged_by,staged_at FROM installation_cutover_decisions')
        assert dict(cursor.fetchone()) == dict(staged_by=None, staged_at=None)
    thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    with sqlite3.connect(single_org_source) as connection:
        connection.execute("UPDATE task_runs SET result='safe source recovery' WHERE run_id='task-a'")


def test_second_physical_source_cannot_create_another_staged_cutover(single_org_source, decisions, tmp_path):
    second = tmp_path / 'another.sqlite'
    shutil.copyfile(single_org_source, second)
    freeze(single_org_source)
    freeze(second, 'b' * 32)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    with pytest.raises(MigrationConflict, match='already staged'):
        decisions.stage('org-a', second, 'user-org-a')


def test_current_target_admin_revocation_blocks_abort_and_thaw(single_org_source, decisions):
    proof = freeze(single_org_source)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    decisions.abort('org-a', proof.cutover_id, 1, 'user-org-a')
    with decisions.transaction('org-a') as cursor:
        cursor.execute("UPDATE users SET status='SUSPENDED' WHERE id='user-org-a'")
    with pytest.raises(PermissionError):
        thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    assert inspect_frozen(single_org_source, 'org-a') == proof


def test_decision_rows_are_tenant_scoped(single_org_source, decisions):
    freeze(single_org_source)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    with decisions.transaction('org-b') as cursor:
        cursor.execute('SELECT * FROM installation_cutover_decisions')
        assert cursor.fetchall() == []


def test_configured_application_requires_current_external_abort_and_exact_local_thaw(
        single_org_source, decisions, tmp_path, monkeypatch):
    from persistence import DatabaseManager

    second = tmp_path / 'next-source.sqlite'
    shutil.copyfile(single_org_source, second)
    proof = freeze(single_org_source)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    dsn_file = tmp_path / 'target-dsn'
    dsn_file.write_text(os.environ['RUNNER_TEST_POSTGRES_DSN'], encoding='utf-8')
    dsn_file.chmod(0o600)
    config_file = tmp_path / 'source-authority.json'
    config_file.write_text(json.dumps({
        'organization_id': 'org-a', 'cutover_id': proof.cutover_id, 'namespace': decisions.namespace,
        'source_path': str(single_org_source), 'target_dsn_file': str(dsn_file),
    }), encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(config_file))

    with pytest.raises(SourceAuthorityUnavailable, match='Durable target source authority'):
        DatabaseManager(single_org_source)
    authority = configured_source_authority(single_org_source)
    store = ConnectionStore(single_org_source, lambda: None, external_authority=authority)
    decisions.abort('org-a', proof.cutover_id, 1, 'user-org-a')
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        with store.connect():
            pytest.fail('External abort alone opened the source.')
    thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', proof.cutover_id, decisions)
    lock_sql = ("SELECT pg_try_advisory_xact_lock(hashtextextended("
                "'source-cutover:' || current_schema() || ':' || %s,0)) AS acquired")
    with store.connect() as connection:
        assert connection.execute("SELECT 1 FROM organizations WHERE id='org-a'").fetchone()
        with decisions.transaction('org-a') as cursor:
            cursor.execute(lock_sql, ('org-a',))
            assert cursor.fetchone()['acquired'] is False
    with decisions.transaction('org-a') as cursor:
        cursor.execute(lock_sql, ('org-a',))
        assert cursor.fetchone()['acquired'] is True
    application = DatabaseManager(single_org_source)
    assert application.get_workflow('wf-org-a').organization_id == 'org-a'

    unavailable_dsn = tmp_path / 'unavailable-target-dsn'
    dsn_file.rename(unavailable_dsn)
    try:
        with pytest.raises(SourceAuthorityUnavailable, match='Durable target source authority'):
            with store.connect():
                pytest.fail('An unavailable external authority opened a thawed source.')
    finally:
        unavailable_dsn.rename(dsn_file)

    retained = tmp_path / 'retained-source.sqlite'
    single_org_source.rename(retained)
    fresh = ConnectionStore(single_org_source, lambda: pytest.fail('Missing source was recreated.'),
                            external_authority=configured_source_authority(single_org_source))
    try:
        with pytest.raises(SourceAuthorityUnavailable, match='cutover source is missing'):
            with fresh.connect():
                pytest.fail('Missing source yielded an application connection.')
        assert not single_org_source.exists()
    finally:
        retained.rename(single_org_source)

    freeze(second, 'b' * 32)
    decisions.stage('org-a', second, 'user-org-a')
    with pytest.raises(SourceAuthorityUnavailable, match='Durable target source authority'):
        with store.connect():
            pytest.fail('An old abort bypassed the newly staged cutover.')
    with pytest.raises(SourceAuthorityUnavailable, match='Durable target source authority'):
        application.get_workflow('wf-org-a')


def test_thawed_v4_source_can_extend_to_v5_guard_inventory(single_org_source, decisions):
    from storage.workflow_history_snapshot import extract_workflow_history

    first = freeze(single_org_source)
    decisions.stage('org-a', single_org_source, 'user-org-a')
    decisions.abort('org-a', first.cutover_id, 1, 'user-org-a')
    thaw_aborted_source(single_org_source, 'org-a', 'user-org-a', first.cutover_id, decisions)
    snapshot = extract_workflow_history(single_org_source, 'org-a')
    second = freeze_source(single_org_source, 'org-a', 'user-org-a', 'd' * 32,
                           expected_sha256=snapshot.sha256, profile='workflow-history')
    assert second.schema_version == 2 and second.guards_sha256 != first.guards_sha256
    assert inspect_frozen(single_org_source, 'org-a') == second
    with pytest.raises(MigrationConflict, match='profile differs'):
        decisions.record_abort('org-a', single_org_source, 'user-org-a')
