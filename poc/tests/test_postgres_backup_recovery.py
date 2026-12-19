"""Restore an encrypted, real PostgreSQL dump of a held cutover into a disposable database."""
from contextlib import contextmanager, closing
import os
import re
import sqlite3
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pytest

from poc.tests.cutover_test_support import single_org_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_operational_migration import operational_migration
from poc.tests.test_runner_postgres import journal
from storage.operational_postgres import OperationalHistoryMigration
from storage.operational_snapshot import extract_operational_history
from storage.postgres_cutover_decisions import PostgresCutoverDecisions
from storage.sqlite_cutover_fence import freeze_source, inspect_frozen


def backup_configuration():
    container = os.getenv('RUNNER_TEST_BACKUP_CONTAINER', '')
    admin_dsn = os.getenv('RUNNER_TEST_BACKUP_ADMIN_DSN', '')
    restricted_dsn = os.getenv('RUNNER_TEST_POSTGRES_DSN', '')
    if not (container and admin_dsn and restricted_dsn):
        if os.getenv('RUNNER_TEST_REQUIRE_BACKUP') == '1':
            pytest.fail('Required disposable PostgreSQL backup fixture is incomplete.')
        pytest.skip('Requires the explicit disposable PostgreSQL backup fixture.')
    assert re.fullmatch('[0-9a-f]{64}', container)
    admin, restricted = urlsplit(admin_dsn), urlsplit(restricted_dsn)
    assert (admin.hostname, admin.port, admin.username, admin.path) == (
        '127.0.0.1', 5432, 'postgres', '/runner_acceptance')
    assert (restricted.hostname, restricted.port, restricted.username, restricted.path) == (
        '127.0.0.1', 5432, 'runner_ci', '/runner_acceptance')
    return container, admin_dsn, restricted_dsn


def postgres_command(container, utility, *args, input_bytes=None):
    result = subprocess.run(['docker', 'exec', '-i', container, utility, *args],
                            input=input_bytes, capture_output=True, timeout=60, check=False)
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


def test_encrypted_postgres_backup_restores_exact_held_authority(single_org_source, operational_migration, tmp_path):
    container, admin_dsn, restricted_dsn = backup_configuration()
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
    with closing(sqlite3.connect(single_org_source)) as connection:
        with connection:
            connection.execute('UPDATE organization_provider_credentials SET ciphertext=?,nonce=? '
                               "WHERE organization_id='org-a' AND provider='fixture'", (ciphertext, nonce))
    snapshot = extract_operational_history(single_org_source, 'org-a')
    migration = operational_migration
    migration.apply(snapshot, expected_sha256=snapshot.sha256)
    proof = freeze_source(single_org_source, 'org-a', 'user-org-a', 'c' * 32,
                          expected_sha256=snapshot.sha256)
    decisions = PostgresCutoverDecisions(migration.connect, migration.namespace)
    decisions.initialize('org-a', 'user-org-a')
    staged = decisions.stage('org-a', single_org_source, 'user-org-a')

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
    with restored_database(admin_dsn, restricted_dsn) as (name, connect):
        postgres_command(container, 'pg_restore', '-U', 'postgres', '-d', name,
                         '--exit-on-error', '--single-transaction',
                         input_bytes=AESGCM(backup_key).decrypt(sealed[:12], sealed[12:], backup_aad))
        restored = PostgresCutoverDecisions(connect, migration.namespace)
        assert restored.stage('org-a', single_org_source, 'user-org-a') == staged
        with restored.transaction('org-a') as cursor:
            cursor.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')
            assert dict(cursor.fetchone()) == {'rolsuper': False, 'rolbypassrls': False}
            rows = OperationalHistoryMigration.read_rows(cursor, 'org-a')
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
    assert inspect_frozen(single_org_source, 'org-a') == proof
