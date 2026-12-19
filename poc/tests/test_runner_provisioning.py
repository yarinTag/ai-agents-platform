"""Unexecuted real PostgreSQL+loopback HTTPS failure integration; no cluster success."""
import pytest

from runner.kubernetes_prerequisites import RuntimeClassExpectation
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.models import RunnerMachineProfiles
from runner.provisioning import PostgresClusterProvisioner
from storage.runner_postgres import RunnerConflict
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from poc.tests.kubernetes_https_support import tls_error_server
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_cluster_dispatch import authority
from poc.tests.test_runner_cluster_receipts import resource


@pytest.mark.parametrize('status,reason,state', [(503, 'ServiceUnavailable', 'UNKNOWN'),
                                               (403, 'Forbidden', 'FAILED')])
def test_real_tls_create_error_is_durably_fenced_without_retry(journal, tls_error_server, status, reason, state):
    gate, _, _, row = authority(journal)
    server, ca_pem = tls_error_server
    server.response_status, server.response_reason = status, reason
    provisioner = PostgresClusterProvisioner(gate,
        ClusterConnection(server=server.endpoint, ca_pem=ca_pem), lambda: 'isolated-token')
    with pytest.raises(ClusterTransportError):
        provisioner.provision_next()
    saved = journal.get('org-a', row['attempt_id'])
    assert saved['revoked'] and saved['operation_state'] == 'UNKNOWN'
    assert saved['state'] == 'CleanupFailed'
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_effects')
        assert cursor.fetchone()['state'] == state
    with pytest.raises(RunnerConflict):
        provisioner.provision_next()
    assert server.mutations == ['POST']


def test_denied_policy_prevents_any_https_and_any_dispatch_intent(journal, tls_error_server):
    gate, _, _, _ = authority(journal, policy=lambda *_: False)
    server, ca_pem = tls_error_server
    provisioner = PostgresClusterProvisioner(gate,
        ClusterConnection(server=server.endpoint, ca_pem=ca_pem), lambda: 'isolated-token')
    with pytest.raises(RunnerConflict):
        provisioner.provision_next()
    assert server.observed == []
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT count(*) AS count FROM sandbox_runner_effects')
        assert cursor.fetchone()['count'] == 0


def test_complete_prerequisite_records_do_not_create_job_or_claim_ready(journal, tls_error_server):
    gate, args, _, row = authority(journal)
    server, ca_pem = tls_error_server
    receipts = PostgresClusterCreateReceipts(gate)
    for kind in PostgresClusterProvisioner.KINDS:
        namespace_uid = None if kind == 'Namespace' else resource(gate).uid
        assert gate(args[0], 'create', kind, args[3], namespace_uid) is True
        receipts.acknowledge(args[3], resource(gate, kind))
    provisioner = PostgresClusterProvisioner(gate,
        ClusterConnection(server=server.endpoint, ca_pem=ca_pem), lambda: 'isolated-token')
    assert provisioner.provision_next() is None
    assert server.observed == []
    assert journal.get('org-a', row['attempt_id'])['state'] == 'Preparing'

    profiles = RunnerMachineProfiles(Standard=gate.plan.profile, Large=gate.plan.profile, **{'X-Large': gate.plan.profile})
    runtime = RuntimeClassExpectation(uid='pinned-class', handler='kata', scheduling_sha256='a' * 64)
    with pytest.raises(ClusterTransportError, match='CLUSTER_READ_REJECTED'):
        provisioner.verify_prerequisites(profiles, 'Standard', runtime)
    assert len(server.observed) == 1 and '/api/v1/namespaces/' in server.observed[0][0]
    assert server.mutations == []
    assert journal.get('org-a', row['attempt_id'])['state'] == 'Preparing'


def test_raw_uid_without_successful_dispatch_provenance_cannot_resume(journal, tls_error_server):
    gate, _, operations, row = authority(journal)
    operations.record_resource('org-a', row['attempt_id'], row['operation_token'], resource(gate))
    server, ca_pem = tls_error_server
    provisioner = PostgresClusterProvisioner(gate,
        ClusterConnection(server=server.endpoint, ca_pem=ca_pem), lambda: 'isolated-token')
    with pytest.raises(RunnerConflict):
        provisioner.provision_next()
    assert server.observed == []
