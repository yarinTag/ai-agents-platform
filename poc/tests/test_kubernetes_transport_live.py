"""Manual-only real isolated-cluster API contracts. No Job/Pod may be created.

Not part of default CI acceptance. Nothing was executed in the source-only task.
"""
import os
import re
import time
import uuid
from pathlib import Path

import pytest

from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.kubernetes_transport import KubernetesTransport
from poc.tests.test_runner_postgres import plan


@pytest.fixture
def live_transport():
    if os.environ.get('RUNNER_TEST_KUBERNETES_MUTATIONS') != 'isolated-cluster-only':
        pytest.skip('Explicit isolated-cluster mutation authorization required.')
    required = ('RUNNER_TEST_KUBERNETES_SERVER', 'RUNNER_TEST_KUBERNETES_CA_FILE',
                'RUNNER_TEST_KUBERNETES_TOKEN_FILE')
    if any(not os.environ.get(key) for key in required):
        pytest.fail('Explicit test cluster endpoint/CA/token-file configuration required.')
    definition = plan(org='isolated-transport-test', attempt=uuid.uuid4().hex)
    connection = ClusterConnection(server=os.environ[required[0]],
        ca_pem=Path(os.environ[required[1]]).read_text())
    token_path = Path(os.environ[required[2]])
    namespace = None

    def authorize(plan_hash, action, kind, request_hash, namespace_uid, *, cluster_connection_sha256=None):
        if plan_hash != definition.fingerprint() or not re.fullmatch('[0-9a-f]{64}', request_hash):
            return False
        if kind not in {'Namespace', 'ServiceAccount'} or action not in {'create', 'delete'}:
            return False
        if action == 'create' and int(time.time()) >= definition.deadline_at:
            return False
        return namespace_uid is None if kind == 'Namespace' and action == 'create' else (
            namespace is not None and namespace_uid == namespace.uid)

    with KubernetesTransport(definition, connection, lambda: token_path.read_text().strip(), authorize) as transport:
        try:
            try:
                namespace = transport.create('Namespace')
            except ClusterTransportError as error:
                namespace = error.resource
                raise
            yield transport, namespace
        finally:
            if namespace is not None:
                # UID precondition only. Absence is API cleanup evidence, not VM termination.
                transport.delete(namespace)
                deadline = time.monotonic() + 60
                while transport.get(transport.paths['Namespace']) is not None:
                    if time.monotonic() >= deadline:
                        pytest.fail('Test namespace cleanup not observed; operator reconciliation required.')
                    time.sleep(0.2)


def test_real_namespace_and_service_account_receipts(live_transport):
    transport, namespace = live_transport
    account = transport.create('ServiceAccount', namespace_receipt=namespace)
    assert account.kind == 'ServiceAccount' and account.uid
    observed = transport.get(transport.paths['ServiceAccount'])
    assert observed['metadata']['uid'] == account.uid
    acknowledgement = transport.delete(account, namespace_receipt=namespace)
    assert not acknowledgement.termination_verified


def test_real_create_conflict_never_adopts_existing_resource(live_transport):
    transport, _ = live_transport
    with pytest.raises(ClusterTransportError) as failure:
        transport.create('Namespace')
    assert failure.value.outcome == 'REJECTED'
    assert failure.value.resource is None


def test_manual_transport_scope_never_authorizes_a_job(live_transport):
    transport, namespace = live_transport
    with pytest.raises(ClusterTransportError, match='CURRENT_MUTATION_AUTHORITY_DENIED'):
        transport.create('Job', namespace_receipt=namespace)
