"""Real PostgreSQL cleanup claims, revocation, uncertainty and UID fencing."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from runner.models import OwnedResource
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from storage.runner_postgres_effects import PostgresRunnerEffects
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_postgres_operations import namespace, operation


def recorded(journal):
    ops, row = operation(journal)
    resource = namespace()
    row = ops.record_resource('org-a', row['attempt_id'], row['operation_token'], resource)
    return PostgresRunnerCleanup(journal), ops, row, resource


def begin(cleanup, row, resource, operation='Delete'):
    return cleanup.begin('org-a', row['attempt_id'], row['revision'], operation, resource)


def finish(cleanup, claim, outcome, uid=None):
    return cleanup.finish('org-a', claim['attempt_id'], claim['cleanup_id'],
                          claim['operation_token'], outcome=outcome, acknowledged_uid=uid)


def test_cleanup_revokes_atomically_and_preserves_inflight_creation(journal):
    cleanup, ops, row, resource = recorded(journal)
    claim = begin(cleanup, row, resource)
    current = journal.get('org-a', row['attempt_id'])
    assert current['revoked'] and current['state'] == 'Stopping'
    assert current['operation_token'] == row['operation_token']
    assert current['operation_state'] == 'STARTED'
    assert claim['operation_token'] not in {row['claim_token'], row['operation_token']}
    assert claim['plan_sha256'] == row['plan_sha256']
    assert ops.record_resource('org-a', row['attempt_id'], row['operation_token'], resource)['revoked']
    with pytest.raises(RunnerConflict):
        journal.renew('org-a', row['attempt_id'], row['claim_token'], row['owner_epoch'], 30)


def test_concurrent_cleanup_has_one_dispatch_claim(journal):
    cleanup, _, row, resource = recorded(journal)

    def contender(_):
        try:
            return begin(cleanup, row, resource)
        except RunnerConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert len([claim for claim in workers.map(contender, range(2)) if claim]) == 1


def test_unknown_cleanup_blocks_replay_but_retains_late_ack_after_restore(journal):
    cleanup, _, row, resource = recorded(journal)
    claim = begin(cleanup, row, resource)
    finish(cleanup, claim, 'UNKNOWN')
    journal.rotate_recovery_epoch('org-a', 'install-a')
    with pytest.raises(RunnerConflict, match='Unresolved'):
        begin(cleanup, journal.get('org-a', row['attempt_id']), resource)
    receipt = finish(cleanup, claim, 'REQUEST_ACCEPTED', resource.uid)
    assert receipt['state'] == 'REQUEST_ACCEPTED'
    assert finish(cleanup, claim, 'REQUEST_ACCEPTED', resource.uid)['revision'] == receipt['revision']
    current = journal.get('org-a', row['attempt_id'])
    assert current['revoked'] and current['state'] != 'Released'
    assert current['operation_token'] == row['operation_token']
    with pytest.raises(RunnerConflict, match='again'):
        begin(cleanup, current, resource)


def test_only_definitely_unsent_cleanup_can_claim_again_with_new_token(journal):
    cleanup, _, row, resource = recorded(journal)
    first = begin(cleanup, row, resource)
    finish(cleanup, first, 'NOT_DISPATCHED')
    current = journal.get('org-a', row['attempt_id'])
    second = begin(cleanup, current, resource)
    assert first['cleanup_id'] == second['cleanup_id']
    assert first['operation_token'] != second['operation_token']
    assert second['revision'] > first['revision']
    with pytest.raises(RunnerConflict, match='claim'):
        finish(cleanup, first, 'REQUEST_ACCEPTED', resource.uid)
    assert journal.get('org-a', row['attempt_id'])['revoked']


def test_cleanup_can_retire_known_uid_after_deadline_and_recovery(journal):
    cleanup, _, row, resource = recorded(journal)
    journal.rotate_recovery_epoch('org-a', 'install-a')
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE sandbox_runner_attempts SET lease_until=0,deadline_at=0')
    current = journal.get('org-a', row['attempt_id'])
    claim = begin(cleanup, current, resource)
    assert claim['recovery_epoch'] == 2
    assert finish(cleanup, claim, 'REQUEST_ACCEPTED', resource.uid)['state'] == 'REQUEST_ACCEPTED'


def test_unknown_creation_and_late_resources_survive_cleanup(journal):
    cleanup, ops, row, resource = recorded(journal)
    row = ops.finish('org-a', row['attempt_id'], row['operation_token'], outcome='UNKNOWN')
    claim = begin(cleanup, row, resource)
    finish(cleanup, claim, 'REQUEST_ACCEPTED', resource.uid)
    current = ops.record_resource('org-a', row['attempt_id'], row['operation_token'], resource)
    assert current['operation_state'] == 'UNKNOWN' and current['revoked']
    assert json.loads(current['resources_json']) == [resource.model_dump()]


def test_unowned_replaced_uid_invalid_stop_and_stale_revision_do_not_revoke(journal):
    cleanup, _, row, resource = recorded(journal)
    for target in (resource.model_copy(update={'uid': 'replacement'}),
                   resource.model_copy(update={'name': 'another-name'})):
        with pytest.raises(RunnerConflict, match='exact'):
            begin(cleanup, row, target)
    with pytest.raises(RunnerConflict, match='Stop'):
        begin(cleanup, row, resource, 'Stop')
    with pytest.raises(RunnerConflict, match='Stale'):
        cleanup.begin('org-a', row['attempt_id'], True, 'Delete', resource)
    current = journal.get('org-a', row['attempt_id'])
    assert not current['revoked'] and current['revision'] == row['revision']


def test_receipts_require_exact_token_and_uid_and_cannot_claim_release(journal):
    cleanup, _, row, resource = recorded(journal)
    claim = begin(cleanup, row, resource)
    with pytest.raises(RunnerConflict, match='claim'):
        cleanup.finish('org-a', row['attempt_id'], claim['cleanup_id'], row['operation_token'],
                       outcome='REQUEST_ACCEPTED', acknowledged_uid=resource.uid)
    for outcome in ('Released', 'SUCCEEDED', 'Running'):
        with pytest.raises(RunnerConflict):
            finish(cleanup, claim, outcome)
    with pytest.raises(RunnerConflict, match='UID'):
        finish(cleanup, claim, 'REQUEST_ACCEPTED', 'replacement')
    with pytest.raises(RunnerConflict):
        finish(cleanup, claim, 'REQUEST_ACCEPTED')
    finish(cleanup, claim, 'REQUEST_ACCEPTED', resource.uid)
    with pytest.raises(RunnerConflict, match='immutable'):
        finish(cleanup, claim, 'NOT_DISPATCHED')


def test_cleanup_cannot_cross_tenants_and_rls_hides_claims(journal):
    cleanup, _, row, resource = recorded(journal)
    claim = begin(cleanup, row, resource)
    with pytest.raises(RunnerConflict, match='not found'):
        cleanup.begin('org-b', row['attempt_id'], row['revision'], 'Delete', resource)
    with pytest.raises(RunnerConflict, match='not found'):
        cleanup.finish('org-b', row['attempt_id'], claim['cleanup_id'], claim['operation_token'],
                       outcome='REQUEST_ACCEPTED', acknowledged_uid=resource.uid)
    with journal.transaction('org-b') as cursor:
        cursor.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user')
        role = cursor.fetchone()
        if role['rolsuper'] or role['rolbypassrls']:
            pytest.skip('RLS evidence requires a restricted PostgreSQL role.')
        cursor.execute('SELECT count(*) AS total FROM sandbox_runner_cleanup')
        assert cursor.fetchone()['total'] == 0


def test_failed_intent_insert_rolls_back_revocation_and_history(journal):
    import psycopg2

    cleanup, _, row, resource = recorded(journal)
    with journal.transaction('org-a') as cursor:
        cursor.execute("""CREATE FUNCTION reject_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'intentional cleanup insertion failure'; END; $$""")
        cursor.execute('CREATE TRIGGER reject_cleanup BEFORE INSERT ON sandbox_runner_cleanup '
                       'FOR EACH ROW EXECUTE FUNCTION reject_cleanup()')
    with pytest.raises(psycopg2.errors.RaiseException):
        begin(cleanup, row, resource)
    current = journal.get('org-a', row['attempt_id'])
    assert current['revision'] == row['revision'] and not current['revoked']
    with journal.transaction('org-a') as cursor:
        cursor.execute("SELECT count(*) AS total FROM sandbox_runner_history WHERE event LIKE 'CLEANUP_%'")
        assert cursor.fetchone()['total'] == 0


def test_cleanup_revocation_blocks_new_external_effects(journal):
    cleanup, _, row, resource = recorded(journal)
    begin(cleanup, row, resource)
    with pytest.raises(RunnerConflict):
        PostgresRunnerEffects(journal).reserve('org-a', row['attempt_id'], row['claim_token'],
                                              row['owner_epoch'], 'publish', 'e' * 64)


def test_job_stop_and_delete_are_serialized_and_keep_distinct_intents(journal):
    cleanup, _, row, resource = recorded(journal)
    job = OwnedResource(kind='Job', name='agent', uid='recorded-job-uid')
    # Seed the acknowledged Job identity in the disposable database. No cluster
    # readiness or transport success is inferred from this fixture.
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE sandbox_runner_attempts SET resources_json=%s,revision=revision+1',
                       (json.dumps([resource.model_dump(), job.model_dump()]),))
    row = journal.get('org-a', row['attempt_id'])
    stop = begin(cleanup, row, job, 'Stop')
    with pytest.raises(RunnerConflict, match='Unresolved'):
        begin(cleanup, journal.get('org-a', row['attempt_id']), resource)
    finish(cleanup, stop, 'REQUEST_ACCEPTED', job.uid)
    delete = begin(cleanup, journal.get('org-a', row['attempt_id']), job)
    assert delete['cleanup_id'] != stop['cleanup_id']
    assert delete['operation_token'] != stop['operation_token']
    current = journal.get('org-a', row['attempt_id'])
    assert current['state'] == 'Stopping' and current['revoked']


def test_database_rejects_accepted_cleanup_without_uid_receipt(journal):
    import psycopg2

    cleanup, _, row, resource = recorded(journal)
    begin(cleanup, row, resource)
    with pytest.raises(psycopg2.errors.CheckViolation):
        with journal.transaction('org-a') as cursor:
            cursor.execute("UPDATE sandbox_runner_cleanup SET state='REQUEST_ACCEPTED'")
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_cleanup')
        assert cursor.fetchone()['state'] == 'STARTED'
