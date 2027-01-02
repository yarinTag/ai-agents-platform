"""Actual PostgreSQL and filesystem; no mocked database, blob or runtime."""
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from storage.artifact_blobs import BlobConflict, LocalArtifactBlobs
from storage.artifact_postgres import PostgresArtifacts, initialize
from storage.runner_postgres import RunnerConflict
from tests.test_runner_postgres import journal, owned, plan

POC_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def artifacts(journal, tmp_path):
    with journal.connect() as connection:
        initialize(connection)
        initialize(connection)
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE test_artifact_policy '
                           '(organization_id TEXT PRIMARY KEY, allowed BOOLEAN NOT NULL)')
            cursor.execute("INSERT INTO test_artifact_policy VALUES ('org-a',TRUE)")

    def authorize(cursor, row, action):
        cursor.execute('SELECT allowed FROM test_artifact_policy '
                       'WHERE organization_id=%s FOR SHARE', (row['organization_id'],))
        policy = cursor.fetchone()
        return policy is not None and policy['allowed']

    return PostgresArtifacts(journal, LocalArtifactBlobs(tmp_path / 'blobs'), authorize)


def args(owner):
    return ('org-a', owner['attempt_id'], owner['claim_token'], owner['owner_epoch'])


def commit(artifacts, owner, content=b'approved data', **kwargs):
    return artifacts.commit(*args(owner), content, provenance={'source': 'test-repo'},
                            retention_until=owner['deadline_at'] + 3600, **kwargs)


def test_pending_manifest_is_invisible_then_atomic_idempotent_promotion(artifacts, journal):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    assert commit(artifacts, owner) == snapshot
    assert artifacts.read_current(*args(owner)) is None
    first = artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    assert artifacts.promote(*args(owner), snapshot, expected_base_version=0) == first
    current = artifacts.read_current(*args(owner))
    assert current['version'] == 1 and current['content'] == b'approved data'
    assert current['manifest']['trust_level'] == 'untrusted'
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_promotions')
        assert cursor.fetchone()['n'] == 1


def test_support_projection_binds_runner_artifact_and_installation(artifacts, journal):
    from storage.execution_support import _runner
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    with journal.transaction('org-a') as cursor:
        def report(site, agent):
            return _runner(cursor, 'org-a', 'execution-a', [{'agent_id': agent}],
                           lambda kind, value: hashlib.sha256(value.encode()).hexdigest(), site)
        assert report('another', 'agent-a') == []
        with pytest.raises(PermissionError):
            report('install-a', 'foreign')
        attempt, = report('install-a', 'agent-a')
        assert attempt['cleanup'] == [] and attempt['job'] is None
        assert attempt['artifacts'] == [dict(snapshot=hashlib.sha256(snapshot.encode()).hexdigest(),
                                             promoted=True, quarantined=False)]
        assert 'approved data' not in json.dumps(attempt) and owner['claim_token'] not in json.dumps(attempt)


def test_two_attempts_cannot_overwrite_same_environment_head(artifacts, journal):
    first = owned(journal)
    journal.create(plan(attempt='e' * 32), 'install-a', 'execution-b')
    second = journal.claim('org-a', 'e' * 32, 1, 30)
    snapshots = [(first, commit(artifacts, first, b'first')),
                 (second, commit(artifacts, second, b'second'))]

    def promote(pair):
        owner, snapshot = pair
        try:
            return artifacts.promote(*args(owner), snapshot, expected_base_version=0)
        except RunnerConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        winners = [x for x in workers.map(promote, snapshots) if x]
    assert len(winners) == 1 and winners[0]['version'] == 1
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_promotions')
        assert cursor.fetchone()['n'] == 1


@pytest.mark.parametrize('fence', ['revoked', 'recovery', 'lease', 'successor'])
def test_late_commit_and_promotion_are_fenced(artifacts, journal, fence):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    if fence == 'revoked':
        journal.revoke('org-a', owner['attempt_id'])
    elif fence == 'recovery':
        journal.rotate_recovery_epoch('org-a', 'install-a')
    else:
        with journal.transaction('org-a') as cursor:
            cursor.execute('UPDATE sandbox_runner_attempts SET lease_until=0')
        if fence == 'successor':
            journal.claim('org-a', owner['attempt_id'], owner['revision'], 30)
    with pytest.raises(RunnerConflict):
        commit(artifacts, owner, b'late')
    with pytest.raises(RunnerConflict):
        artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_environment_heads')
        assert cursor.fetchone()['n'] == 0


def test_current_policy_revocation_blocks_promote_and_reads(artifacts, journal):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_artifact_policy SET allowed=FALSE')
    with pytest.raises(PermissionError):
        artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    with pytest.raises(PermissionError):
        artifacts.read_current(*args(owner))


@pytest.mark.parametrize('damage', ['missing', 'corrupt', 'symlink'])
def test_bad_blob_never_becomes_current(artifacts, journal, tmp_path, damage):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    path = (artifacts.blobs.root / hashlib.sha256(b'org-a').hexdigest() /
            hashlib.sha256(b'approved data').hexdigest())
    path.unlink()
    if damage == 'corrupt':
        path.write_bytes(b'corrupt data!')
    elif damage == 'symlink':
        target = tmp_path / 'outside'
        target.write_bytes(b'approved data')
        path.symlink_to(target)
    with pytest.raises((BlobConflict, OSError)):
        artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    assert artifacts.read_current(*args(owner)) is None


def test_tenant_scope_and_wrong_base_cannot_promote(artifacts, journal):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    with pytest.raises(RunnerConflict):
        artifacts.promote('org-b', *args(owner)[1:], snapshot, expected_base_version=0)
    with pytest.raises(RunnerConflict):
        artifacts.promote(*args(owner), snapshot, expected_base_version=1)
    with journal.transaction('org-b') as cursor:
        cursor.execute('SELECT * FROM agent_artifact_manifests')
        assert cursor.fetchall() == []


def test_crash_after_blob_before_metadata_cannot_expose_partial_snapshot(artifacts, journal):
    owner = owned(journal)
    code = """import os,sys
from storage.artifact_blobs import LocalArtifactBlobs
LocalArtifactBlobs(sys.argv[1]).put('org-a',b'orphaned bytes')
os._exit(73)
"""
    result = subprocess.run([sys.executable, '-c', code, str(artifacts.blobs.root)],
                            cwd=POC_ROOT, timeout=10, check=False)
    assert result.returncode == 73
    assert artifacts.read_current(*args(owner)) is None
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_manifests')
        assert cursor.fetchone()['n'] == 0


def test_crash_after_manifest_before_promotion_is_invisible(artifacts, journal):
    owner = owned(journal)
    # Abrupt child exit after COMMIT, against this test's actual isolated schema.
    with journal.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute('SELECT current_schema() AS schema')
            schema = cursor.fetchone()['schema']
    code = """import os,sys,json
from contextlib import contextmanager
from storage.runner_postgres import connection_factory,PostgresRunnerJournal
from storage.artifact_postgres import PostgresArtifacts
from storage.artifact_blobs import LocalArtifactBlobs
base=connection_factory(os.environ['RUNNER_TEST_POSTGRES_DSN'])
@contextmanager
def connect():
 with base() as c:
  from psycopg2 import sql
  with c.cursor() as q:q.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(sys.argv[1])))
  yield c
def authorize(c,row,action):
 c.execute('SELECT allowed FROM test_artifact_policy WHERE organization_id=%s FOR SHARE',(row['organization_id'],))
 return c.fetchone()['allowed']
a=PostgresArtifacts(PostgresRunnerJournal(connect),LocalArtifactBlobs(sys.argv[2]),authorize)
owner=json.loads(sys.argv[3])
a.commit('org-a',owner['attempt_id'],owner['claim_token'],owner['owner_epoch'],b'committed child',provenance={},retention_until=int(__import__('time').time())+3600)
os._exit(74)
"""
    result = subprocess.run([sys.executable, '-c', code, schema,
        str(artifacts.blobs.root), json.dumps(owner)], cwd=POC_ROOT, timeout=10, check=False)
    assert result.returncode == 74
    assert artifacts.read_current(*args(owner)) is None
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_manifests')
        assert cursor.fetchone()['n'] == 1


def test_existing_head_survives_failed_replacement(artifacts, journal):
    first = owned(journal)
    snapshot = commit(artifacts, first, b'v1')
    artifacts.promote(*args(first), snapshot, expected_base_version=0)
    next_plan = plan(attempt='e' * 32).model_copy(update={'base_version': 1})
    journal.create(next_plan, 'install-a', 'execution-b')
    second = journal.claim('org-a', 'e' * 32, 1, 30)
    replacement = commit(artifacts, second, b'v2')
    journal.revoke('org-a', second['attempt_id'])
    with pytest.raises(RunnerConflict):
        artifacts.promote(*args(second), replacement, expected_base_version=1)
    assert artifacts.read_current(*args(first))['content'] == b'v1'


def test_next_pinned_base_advances_version_and_preserves_manifest(artifacts, journal):
    first = owned(journal)
    snapshot = commit(artifacts, first, b'v1')
    artifacts.promote(*args(first), snapshot, expected_base_version=0)
    journal.create(plan(attempt='e' * 32).model_copy(update={'base_version': 1}),
                   'install-a', 'execution-b')
    second = journal.claim('org-a', 'e' * 32, 1, 30)
    replacement = commit(artifacts, second, b'v2')
    head = artifacts.promote(*args(second), replacement, expected_base_version=1)
    assert head['version'] == 2 and artifacts.read_current(*args(second))['content'] == b'v2'
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_manifests')
        assert cursor.fetchone()['n'] == 2
    with pytest.raises(RunnerConflict):
        artifacts.promote(*args(first), snapshot, expected_base_version=0)


def test_failed_receipt_insert_rolls_back_head_and_history(artifacts, journal):
    import psycopg2
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    with journal.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("""CREATE FUNCTION fail_test_promotion() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'controlled abort'; END $$;
                CREATE TRIGGER abort_promotion BEFORE INSERT ON agent_artifact_promotions
                FOR EACH ROW EXECUTE FUNCTION fail_test_promotion();""")
    with pytest.raises(psycopg2.Error, match='controlled abort'):
        artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    assert artifacts.read_current(*args(owner)) is None
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS n FROM agent_environment_heads')
        assert cursor.fetchone()['n'] == 0
        cursor.execute("SELECT count(*) AS n FROM sandbox_runner_history WHERE event='ARTIFACT_PROMOTED'")
        assert cursor.fetchone()['n'] == 0


def test_restricted_role_cannot_read_other_tenant_heads_or_receipts(artifacts, journal):
    owner = owned(journal)
    snapshot = commit(artifacts, owner)
    artifacts.promote(*args(owner), snapshot, expected_base_version=0)
    with journal.transaction('org-b') as cursor:
        for table in ('agent_artifact_manifests', 'agent_environment_heads',
                      'agent_artifact_promotions'):
            cursor.execute('SELECT * FROM ' + table)
            assert cursor.fetchall() == []


@pytest.mark.parametrize('expiry', ['lease', 'retention'])
def test_expiry_while_waiting_for_head_cannot_promote(artifacts, journal, expiry):
    import threading
    owner = owned(journal)
    snapshot = artifacts.commit(*args(owner), b'bounded lifetime', provenance={},
        retention_until=int(time.time()) + (3 if expiry == 'retention' else 3600))
    with journal.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO agent_environment_heads (organization_id,environment_id,"
                       "domain_id,installation_id,agent_id) VALUES "
                       "('org-a','env-a','domain-a','install-a','agent-a')")
        if expiry == 'lease':
            cursor.execute('UPDATE sandbox_runner_attempts SET lease_until=%s',
                           (int(time.time()) + 3,))
    entered = threading.Event()

    def promote():
        entered.set()
        with pytest.raises(RunnerConflict, match='ownership|retention'):
            artifacts.promote(*args(owner), snapshot, expected_base_version=0)

    with ThreadPoolExecutor(max_workers=1) as workers:
        with journal.transaction('org-a') as cursor:
            cursor.execute('SELECT * FROM agent_environment_heads FOR UPDATE')
            future = workers.submit(promote)
            assert entered.wait(2)
            deadline = time.monotonic() + 2
            while True:
                cursor.execute('SELECT pg_stat_clear_snapshot()')
                cursor.execute("SELECT 1 FROM pg_stat_activity WHERE pid<>pg_backend_pid() "
                    "AND wait_event_type='Lock' AND query LIKE 'SELECT * FROM agent_environment_heads%'")
                if cursor.fetchone():
                    break
                assert time.monotonic() < deadline, 'Promotion never reached the blocked head write'
                time.sleep(0.02)
            time.sleep(4)
        future.result(timeout=5)
    assert journal.get('org-a', owner['attempt_id'])['revoked'] is False
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT version FROM agent_environment_heads')
        assert cursor.fetchone()['version'] == 0
