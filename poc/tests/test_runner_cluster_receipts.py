"""Unexecuted real PostgreSQL atomic UID/effect contracts, no Kubernetes calls."""
import json

import pytest

from governance.sandbox_manifests import build_sandbox_bundle
from runner.models import OwnedResource
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_effects import PostgresRunnerEffects
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_cluster_dispatch import authority


def resource(gate, kind='Namespace'):
    item = next(item for item in build_sandbox_bundle(gate.plan.profile, gate.plan.attempt)
                if item['kind'] == kind)
    return OwnedResource(kind=kind, name=item['metadata']['name'], uid='contract-uid-' + kind)


def test_atomic_receipt_allows_next_ordered_create_without_claiming_readiness(journal):
    gate, args, _, row = authority(journal)
    receipts = PostgresClusterCreateReceipts(gate)
    namespace = resource(gate)
    for kind in gate.ORDER[:-1]:
        uid = None if kind == 'Namespace' else namespace.uid
        assert gate(args[0], 'create', kind, args[3], uid) is True
        result = receipts.acknowledge(args[3], resource(gate, kind))
        assert result['state'] == 'SUCCEEDED'
        assert receipts.acknowledge(args[3], resource(gate, kind)) == result
    saved = journal.get('org-a', row['attempt_id'])
    assert len(json.loads(saved['resources_json'])) == 4
    assert saved['state'] == 'Preparing' and saved['operation_state'] == 'STARTED'
    with pytest.raises(RunnerConflict):
        gate(args[0], 'create', 'Job', args[3], namespace.uid)


def test_late_create_receipt_never_restores_revoked_unknown_authority(journal):
    gate, args, operations, row = authority(journal)
    assert gate(*args) is True
    effect_id = gate.effect_id(row['attempt_id'], 'Namespace')
    PostgresRunnerEffects(journal).settle('org-a', row['attempt_id'], row['claim_token'],
        row['owner_epoch'], effect_id, 'UNKNOWN')
    operations.finish('org-a', row['attempt_id'], row['operation_token'], outcome='UNKNOWN')
    journal.rotate_recovery_epoch('org-a', 'install-a')
    result = PostgresClusterCreateReceipts(gate).acknowledge(args[3], resource(gate))
    assert result['state'] == 'SUCCEEDED'
    saved = journal.get('org-a', row['attempt_id'])
    assert saved['revoked'] and saved['state'] == 'Stopping'
    assert saved['operation_state'] == 'UNKNOWN'
    with pytest.raises(RunnerConflict):
        gate(*args)


def test_wrong_digest_or_replacement_uid_does_not_settle_dispatch(journal):
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    receipts = PostgresClusterCreateReceipts(gate)
    with pytest.raises(RunnerConflict):
        receipts.acknowledge('f' * 64, resource(gate))
    assert journal.get('org-a', row['attempt_id'])['resources_json'] == '[]'
    receipts.acknowledge(args[3], resource(gate))
    with pytest.raises(RunnerConflict):
        receipts.acknowledge(args[3], resource(gate).model_copy(update={'uid': 'replacement'}))


def test_effect_update_failure_rolls_back_uid_in_the_same_transaction(journal):
    import psycopg2
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    with journal.transaction('org-a') as cursor:
        cursor.execute("CREATE FUNCTION reject_create_settlement() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RAISE EXCEPTION 'isolated rollback contract'; END; $$")
        cursor.execute('CREATE TRIGGER reject_settlement BEFORE UPDATE ON sandbox_runner_effects '
            'FOR EACH ROW EXECUTE FUNCTION reject_create_settlement()')
    with pytest.raises(psycopg2.Error):
        PostgresClusterCreateReceipts(gate).acknowledge(args[3], resource(gate))
    assert journal.get('org-a', row['attempt_id'])['resources_json'] == '[]'
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_effects')
        assert cursor.fetchone()['state'] == 'IN_FLIGHT'
        cursor.execute("SELECT count(*) AS count FROM sandbox_runner_history "
                       "WHERE event IN ('RESOURCE_ACKNOWLEDGED','CLUSTER_CREATE_ACKNOWLEDGED')")
        assert cursor.fetchone()['count'] == 0
