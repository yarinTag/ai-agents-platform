"""Unexecuted real PostgreSQL create-dispatch contracts, never cluster success."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from runner.models import RunnerPlan
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_postgres import RunnerConflict
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_postgres_operations import operation


def authority(journal, *, policy=lambda *_: True):
    operations, row = operation(journal)
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    gate = PostgresClusterCreateAuthority(journal, plan, row['claim_token'],
        row['owner_epoch'], row['operation_token'], policy)
    args = (plan.fingerprint(), 'create', 'Namespace', 'd' * 64, None)
    return gate, args, operations, row


def test_concurrent_callbacks_commit_one_dispatch_permission(journal):
    gate, args, _, row = authority(journal)
    def authorize(_):
        try:
            return gate(*args)
        except RunnerConflict:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(authorize, range(2))) == [False, True]
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT * FROM sandbox_runner_effects')
        effect, = cursor.fetchall()
        assert effect['state'] == 'IN_FLIGHT'
        assert effect['request_sha256'] == 'd' * 64
        assert effect['attempt_id'] == row['attempt_id']


@pytest.mark.parametrize('invalid', ['deny', 'wrong-token', 'revoke', 'recovery',
                                      'expire', 'unknown', 'wrong-plan', 'wrong-namespace', 'order', 'delete'])
def test_denied_dispatch_leaves_no_effect(journal, invalid):
    gate, args, operations, row = authority(journal, policy=lambda *_: invalid != 'deny')
    if invalid == 'wrong-token':
        gate.operation_token = 'e' * 64
    elif invalid == 'revoke':
        journal.revoke('org-a', row['attempt_id'])
    elif invalid == 'recovery':
        journal.rotate_recovery_epoch('org-a', 'install-a')
    elif invalid == 'expire':
        with journal.transaction('org-a') as cursor:
            cursor.execute('UPDATE sandbox_runner_attempts SET lease_until=0')
    elif invalid == 'unknown':
        operations.finish('org-a', row['attempt_id'], row['operation_token'], outcome='UNKNOWN')
    elif invalid == 'wrong-plan':
        args = ('f' * 64, *args[1:])
    elif invalid == 'wrong-namespace':
        args = (*args[:4], 'unexpected-uid')
    elif invalid == 'order':
        args = (*args[:2], 'ServiceAccount', *args[3:])
    elif invalid == 'delete':
        args = (args[0], 'delete', *args[2:])
    with pytest.raises(RunnerConflict):
        gate(*args)
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS count FROM sandbox_runner_effects')
        assert cursor.fetchone()['count'] == 0


def test_committed_permission_survives_owner_revocation_without_replay(journal):
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    journal.revoke('org-a', row['attempt_id'])
    with pytest.raises(RunnerConflict):
        gate(*args)
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_effects')
        assert cursor.fetchone()['state'] == 'IN_FLIGHT'
