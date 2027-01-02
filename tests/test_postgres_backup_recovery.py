"""Restore an encrypted, real PostgreSQL dump of a held cutover into a disposable database."""
from contextlib import contextmanager, closing
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

from tests.cutover_test_support import single_org_source, domain_source
from tests.operational_migration_support import operational_source
from tests.test_agent_migration import agent_source
from tests.test_configuration_migration import source
from tests.test_execution_migration import history_source
from tests.test_operational_migration import operational_migration
from tests.test_runner_postgres import journal
from tests.test_workflow_history_migration import single_workflow_source, workflow_source, workflow_migration, CALL_ID
from storage.operational_snapshot import extract_operational_history
from storage.postgres_authorized_workflow_history import PostgresAuthorizedWorkflowHistory
from storage.postgres_cutover_decisions import PostgresCutoverDecisions, PostgresWorkflowCutoverDecisions
from storage.sqlite_cutover_fence import freeze_source, inspect_frozen
from storage.workflow_history_snapshot import extract_workflow_history


def backup_configuration():
    container = os.getenv('RUNNER_TEST_BACKUP_CONTAINER', '')
    admin_dsn = os.getenv('RUNNER_TEST_BACKUP_ADMIN_DSN', '')
    restricted_dsn = os.getenv('RUNNER_TEST_POSTGRES_DSN', '')
    native = os.getenv('RUNNER_TEST_BACKUP_BIN')
    if not ((container or native) and admin_dsn and restricted_dsn):
        if os.getenv('RUNNER_TEST_REQUIRE_BACKUP') == '1':
            pytest.fail('Required disposable PostgreSQL backup fixture is incomplete.')
        pytest.skip('Requires the explicit disposable PostgreSQL backup fixture.')
    admin, restricted = urlsplit(admin_dsn), urlsplit(restricted_dsn)
    if native and not container:
        import psycopg2
        cluster = Path(os.environ['RUNNER_TEST_BACKUP_CLUSTER']).resolve(strict=True)
        assert cluster.is_relative_to(Path('.pytest_cache').resolve()) and cluster.name == 'data'
        assert cluster.parent.name.startswith('pilotpg-')
        assert Path(native).is_absolute()
        assert admin.port == restricted.port and admin.port and admin.port != 5432
        for dsn, role in ((admin, 'postgres'), (restricted, 'runner_ci')):
            assert dsn.hostname == '127.0.0.1' and dsn.username == role
            assert dsn.path == '/runner_acceptance' and not dsn.query and not dsn.fragment
        with closing(psycopg2.connect(admin_dsn)) as db, db.cursor() as cursor:
            cursor.execute('SHOW data_directory')
            assert Path(cursor.fetchone()[0]).resolve(strict=True) == cluster
        return None, admin_dsn, restricted_dsn
    assert re.fullmatch('[0-9a-f]{64}', container)
    assert (admin.hostname, admin.port, admin.username, admin.path) == (
        '127.0.0.1', 5432, 'postgres', '/runner_acceptance')
    assert (restricted.hostname, restricted.port, restricted.username, restricted.path) == (
        '127.0.0.1', 5432, 'runner_ci', '/runner_acceptance')
    return container, admin_dsn, restricted_dsn


def postgres_command(container, utility, *args, input_bytes=None):
    if container:
        command = ['docker', 'exec', '-i', container, utility, *args]
        env = None
    else:
        assert utility in ('pg_dump', 'pg_restore', 'psql')
        admin = urlsplit(os.environ['RUNNER_TEST_BACKUP_ADMIN_DSN'])
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('PG', 'RUNNER_TEST_'))}
        env.update(PGHOST='127.0.0.1', PGPORT=str(admin.port), PGPASSWORD=admin.password)
        command = [str(Path(os.environ['RUNNER_TEST_BACKUP_BIN']) / utility), *args]
    result = subprocess.run(command, env=env, input=input_bytes, capture_output=True, timeout=60, check=False)
    assert result.returncode == 0, f'Disposable {utility} exited with {result.returncode}'
    return result.stdout


@contextmanager
def restored_database(admin_dsn, restricted_dsn):
    import psycopg2
    from psycopg2 import sql
    from psycopg2.extras import RealDictCursor

    name = 'runner_restore_' + uuid4().hex
    with closing(psycopg2.connect(admin_dsn)) as admin:
        admin.autocommit = True
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO runner_ci').format(sql.Identifier(name)))
            @contextmanager
            def connect():
                with closing(psycopg2.connect(restricted_dsn, dbname=name,
                                              cursor_factory=RealDictCursor)) as connection:
                    with connection:
                        yield connection

            yield name, connect
        finally:
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.mark.parametrize('profile', ['operational-history', 'workflow-history'])
def test_encrypted_postgres_backup_restores_exact_held_authority(profile, request, tmp_path):
    container, admin_dsn, restricted_dsn = backup_configuration()
    if profile == 'workflow-history':
        source_path = request.getfixturevalue('single_workflow_source')
        migration = request.getfixturevalue('workflow_migration')
        extractor = extract_workflow_history
        decisions_class = PostgresWorkflowCutoverDecisions
    else:
        source_path = request.getfixturevalue('single_org_source')
        migration = request.getfixturevalue('operational_migration')
        extractor = extract_operational_history
        decisions_class = PostgresCutoverDecisions
    import psycopg2
    remote_identity = postgres_command(container, 'psql', '-XAt', '-U', 'postgres', '-d', 'runner_acceptance',
                                       '-c', 'SELECT system_identifier FROM pg_control_system()').decode().strip()
    with closing(psycopg2.connect(admin_dsn)) as admin:
        with admin.cursor() as cursor:
            cursor.execute('SELECT system_identifier FROM pg_control_system()')
            assert str(cursor.fetchone()[0]) == remote_identity
    content_key = AESGCM.generate_key(bit_length=256)
    credential = b'isolated-backup-fixture-credential'
    aad = b'organization-provider:v1:org-a:fixture'
    nonce = os.urandom(12)
    ciphertext = AESGCM(content_key).encrypt(nonce, credential, aad)
    with closing(sqlite3.connect(source_path)) as connection:
        with connection:
            connection.execute('UPDATE organization_provider_credentials SET ciphertext=?,nonce=? '
                               "WHERE organization_id='org-a' AND provider='fixture'", (ciphertext, nonce))
    snapshot = extractor(source_path, 'org-a')
    migration.apply(snapshot, expected_sha256=snapshot.sha256)
    proof = freeze_source(source_path, 'org-a', 'user-org-a', 'c' * 32,
                          expected_sha256=snapshot.sha256, profile=profile)
    decisions = decisions_class(migration.connect, migration.namespace)
    decisions.initialize('org-a', 'user-org-a')
    staged = decisions.stage('org-a', source_path, 'user-org-a')

    dump = postgres_command(container, 'pg_dump', '-U', 'postgres', '-d', 'runner_acceptance',
                            '--format=custom', '--schema', migration.namespace)
    assert dump.startswith(b'PGDMP') and credential not in dump
    backup_key = AESGCM.generate_key(bit_length=256)
    backup_nonce = os.urandom(12)
    backup_aad = f'{migration.namespace}:{snapshot.sha256}'.encode()
    backup = tmp_path / 'operational-backup.pg.enc'
    with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as handle:
        handle.write(backup_nonce + AESGCM(backup_key).encrypt(backup_nonce, dump, backup_aad))
    del dump
    sealed = backup.read_bytes()
    with pytest.raises(InvalidTag):
        AESGCM(AESGCM.generate_key(bit_length=256)).decrypt(sealed[:12], sealed[12:], backup_aad)
    with pytest.raises(InvalidTag):
        AESGCM(backup_key).decrypt(sealed[:12], sealed[12:], backup_aad + b':wrong-snapshot')
    with pytest.raises(InvalidTag):
        AESGCM(backup_key).decrypt(sealed[:12], sealed[12:-1], backup_aad)
    with restored_database(admin_dsn, restricted_dsn) as (name, connect):
        postgres_command(container, 'pg_restore', '-U', 'postgres', '-d', name,
                         '--exit-on-error', '--single-transaction',
                         input_bytes=AESGCM(backup_key).decrypt(sealed[:12], sealed[12:], backup_aad))
        restored = decisions_class(connect, migration.namespace)
        assert restored.stage('org-a', source_path, 'user-org-a') == staged
        with restored.transaction('org-a') as cursor:
            cursor.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')
            assert dict(cursor.fetchone()) == {'rolsuper': False, 'rolbypassrls': False}
            rows = migration.read_rows(cursor, 'org-a')
            assert rows == snapshot.rows
            cursor.execute('SELECT ciphertext,nonce FROM organization_provider_credentials '
                           "WHERE organization_id='org-a' AND provider='fixture'")
            stored = cursor.fetchone()
            assert AESGCM(content_key).decrypt(bytes(stored['nonce']), bytes(stored['ciphertext']), aad) == credential
            with pytest.raises(InvalidTag):
                AESGCM(backup_key).decrypt(bytes(stored['nonce']), bytes(stored['ciphertext']), aad)
            for table in ('execution_recovery_holds', 'task_recovery_holds', 'operational_recovery_holds'):
                cursor.execute(f'SELECT replay_allowed,source_sha256 FROM {table}')
                holds = cursor.fetchall()
                assert holds and all(not row['replay_allowed'] and row['source_sha256'] == snapshot.sha256
                                     for row in holds)
        with restored.transaction('org-b') as cursor:
            cursor.execute('SELECT * FROM installation_cutover_decisions')
            assert cursor.fetchall() == []
            cursor.execute('SELECT * FROM organization_provider_credentials')
            assert cursor.fetchall() == []
        if profile == 'workflow-history':
            history = PostgresAuthorizedWorkflowHistory(connect, migration.namespace)
            page = history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 1, actor_id='viewer-a')
            assert page['archive_only'] and 'token=[REDACTED]' in page['text']
            evidence = history.get_execution_evidence('org-a', 'exec-eval', actor_id='viewer-a')
            assert evidence['evaluations']['items'][0]['score'] == 75
            with pytest.raises(PermissionError):
                history.get_tool_output_page('org-a', 'exec-a', 'step-a', CALL_ID, 1, actor_id='user-org-b')
    assert inspect_frozen(source_path, 'org-a') == proof


@pytest.mark.parametrize('active', [True, False])
def test_restore_active_target_fences_surviving_work(domain_source, journal, tmp_path, monkeypatch, active):
    from psycopg2 import sql
    from deploy.oidc_profile import profile
    from storage.backend_selection import BackendSelectionError, StorageBackendConfig
    from storage.configuration_snapshot import MigrationConflict
    from storage.installation_recovery import fence_restored_target, release_recovery_hold
    from storage.postgres_installation import activate_target
    from storage.postgres_oidc import PostgresIdentityStore
    from storage.runner_postgres import PostgresRunnerJournal, RunnerConflict
    from storage.runner_postgres_effects import PostgresRunnerEffects
    from storage.workflow_history_postgres import WorkflowHistoryMigration
    from tests.test_postgres_live_ports import _assert_identity_routes
    from tests.test_runner_postgres import plan
    import hashlib

    container, admin_dsn, restricted_dsn = backup_configuration()
    ns = 'restored_' + uuid4().hex
    org, user, cutover = 'org-a', 'user-org-a', 'a' * 32
    config = StorageBackendConfig('postgres', org, 1, cutover, ns)
    migration = WorkflowHistoryMigration(journal.connect, ns)
    snapshot = extract_workflow_history(domain_source, org)
    migration.apply(snapshot, expected_sha256=snapshot.sha256)

    def runner(store):
        @contextmanager
        def connect():
            with store.transaction(org) as cursor:
                yield cursor.connection
        return PostgresRunnerJournal(connect)

    try:
        decisions = PostgresWorkflowCutoverDecisions(journal.connect, ns)
        decisions.initialize(org, user)
        freeze_source(domain_source, org, user, cutover, expected_sha256=snapshot.sha256,
                      profile='workflow-history', expected_domain_sha256=snapshot.domain_report['sha256'])
        decisions.stage(org, domain_source, user)
        activate_target(config, domain_source, actor_id=user, expected_revision=1,
                        change_id='initial', connect=journal.connect)
        _assert_identity_routes(config, journal.connect, tmp_path, monkeypatch, active=active)
        initial = profile()
        running = runner(PostgresIdentityStore(config, connect=journal.connect))
        if active:
            claimed = running.claim(org, 'b' * 32, 1, 120)
            args = (org, claimed['attempt_id'], claimed['claim_token'], claimed['owner_epoch'])
            effects = PostgresRunnerEffects(running)
            effects.reserve(*args, 'publish', 'a' * 64)
            effects.begin(*args, 'publish')
        raw = postgres_command(container, 'pg_dump', '-U', 'postgres', '-d', 'runner_acceptance',
                               '--format=custom', '--schema', ns)
        key, nonce = AESGCM.generate_key(bit_length=256), os.urandom(12)
        sealed = AESGCM(key).encrypt(nonce, raw, ns.encode())
        with restored_database(admin_dsn, restricted_dsn) as (name, connect):
            postgres_command(container, 'pg_restore', '-U', 'postgres', '-d', name,
                             '--exit-on-error', '--single-transaction',
                             input_bytes=AESGCM(key).decrypt(nonce, sealed, ns.encode()))
            options = dict(actor_id=user, expected_revision=2, change_id='restore',
                           backup_sha256=hashlib.sha256(sealed).hexdigest(), connect=connect)
            with pytest.raises(ValueError):
                fence_restored_target(config, next_epoch=1, **options)
            current = fence_restored_target(config, next_epoch=7, **options)
            with pytest.raises(MigrationConflict):
                fence_restored_target(config, next_epoch=8, **options)
            with pytest.raises(BackendSelectionError):
                PostgresIdentityStore(config, connect=connect).ready()
            store = PostgresIdentityStore(current, connect=connect)
            assert store.ready()
            with pytest.raises(ValueError):
                store.check_identity(initial)
            restored = runner(store)
            review = dict(actor_id=user, expected_revision=3, change_id='review',
                          review_sha256='d' * 64, connect=connect)
            with pytest.raises(MigrationConflict, match='rotated'):
                release_recovery_hold(current, **review)
            store.activate_identity(initial.model_copy(update={'revision': 2}), actor=user,
                                    ticket='rotation', previous=initial.digest())
            if not active:
                assert release_recovery_hold(current, **review) == 4
                assert restored.create(plan(), 'site', 'exec-a')['recovery_epoch'] == 7
                return
            assert restored.get(org, args[1])['revoked']
            with pytest.raises(RunnerConflict):
                restored.renew(*args, 30)
            with pytest.raises(RunnerConflict):
                restored.create(plan(attempt='f' * 32), 'site', 'exec-a')
            with store.transaction(org) as cursor:
                cursor.execute("SELECT state FROM sandbox_runner_effects WHERE effect_id='publish'")
                assert cursor.fetchone()['state'] == 'UNKNOWN'
            late = PostgresRunnerEffects(restored).settle(*args, 'publish', 'SUCCEEDED', {'receipt': 'provider'})
            assert late['state'] == 'SUCCEEDED'
            with pytest.raises(MigrationConflict, match='reconciliation'):
                release_recovery_hold(current, **review)
    finally:
        with journal.transaction(org) as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(ns)))
