"""Unexecuted real PostgreSQL cluster-failure fencing and late UID contracts."""
import json

import pytest

from runner.kubernetes_protocol import ClusterTransportError
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from storage.runner_postgres import RunnerConflict
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_cluster_dispatch import authority
from poc.tests.test_runner_cluster_receipts import resource


@pytest.mark.parametrize('outcome,state', [('REJECTED', 'FAILED'),
                                         ('UNKNOWN', 'UNKNOWN'), ('NOT_DISPATCHED', 'UNKNOWN')])
def test_committed_dispatch_failure_fences_operation_without_reset(journal, outcome, state):
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    receipts = PostgresClusterCreateReceipts(gate)
    error = ClusterTransportError('CREATE_NOT_ACKNOWLEDGED', outcome)
    result = receipts.fail(args[3], 'Namespace', error)
    assert result['state'] == state
    assert receipts.fail(args[3], 'Namespace', error) == result
    saved = journal.get('org-a', row['attempt_id'])
    assert saved['revoked'] and saved['operation_state'] == 'UNKNOWN'
    assert saved['state'] == 'CleanupFailed'
    assert saved['operation_token'] == row['operation_token']
    assert saved['resources_json'] == '[]'
    with pytest.raises(RunnerConflict):
        gate(*args)


def test_metadata_drift_retains_uid_without_marking_success(journal):
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    receipts = PostgresClusterCreateReceipts(gate)
    error = ClusterTransportError('CREATE_METADATA_MISMATCH', 'UNKNOWN', resource=resource(gate))
    result = receipts.fail(args[3], 'Namespace', error)
    assert result['state'] == 'UNKNOWN' and result['receipt_json'] is None
    saved = journal.get('org-a', row['attempt_id'])
    assert json.loads(saved['resources_json']) == [resource(gate).model_dump()]
    with pytest.raises(RunnerConflict):
        receipts.fail(args[3], 'Namespace', ClusterTransportError('CREATE_NOT_ACKNOWLEDGED', 'REJECTED'))
    journal.rotate_recovery_epoch('org-a', 'install-a')
    assert receipts.fail(args[3], 'Namespace', error)['state'] == 'UNKNOWN'
    assert journal.get('org-a', row['attempt_id'])['state'] == 'Stopping'


def test_failed_create_cannot_be_rewritten_as_success(journal):
    gate, args, _, _ = authority(journal)
    assert gate(*args) is True
    receipts = PostgresClusterCreateReceipts(gate)
    receipts.fail(args[3], 'Namespace', ClusterTransportError('CREATE_NOT_ACKNOWLEDGED', 'REJECTED'))
    with pytest.raises(RunnerConflict):
        receipts.acknowledge(args[3], resource(gate))


def test_failure_transaction_rolls_back_uid_effect_and_revocation_on_sql_error(journal):
    import psycopg2
    gate, args, _, row = authority(journal)
    assert gate(*args) is True
    with journal.transaction('org-a') as cursor:
        cursor.execute("CREATE FUNCTION reject_failure_fence() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN IF NEW.revoked THEN RAISE EXCEPTION 'isolated fence failure'; END IF; RETURN NEW; END; $$")
        cursor.execute('CREATE TRIGGER reject_fence BEFORE UPDATE ON sandbox_runner_attempts '
            'FOR EACH ROW EXECUTE FUNCTION reject_failure_fence()')
    error = ClusterTransportError('CREATE_METADATA_MISMATCH', 'UNKNOWN', resource=resource(gate))
    with pytest.raises(psycopg2.Error):
        PostgresClusterCreateReceipts(gate).fail(args[3], 'Namespace', error)
    saved = journal.get('org-a', row['attempt_id'])
    assert not saved['revoked'] and saved['resources_json'] == '[]'
    assert saved['operation_state'] == 'STARTED'
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_effects')
        assert cursor.fetchone()['state'] == 'IN_FLIGHT'
