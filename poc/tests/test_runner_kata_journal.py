"""Verify Runner startup and workload termination on the disposable Kata cluster."""
import base64
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi import FastAPI

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.kata_lifecycle_checks import (
    assert_bootstrap_denied, consume_and_start_engine, digest, settle_release, verify_stop_and_cleanup,
)
from poc.tests.kata_private_services import private_https, private_monitor, revoke_certificate
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.runner_kata_acceptance import RUNTIME, kubectl, qemu_processes, require_disposable_cluster, wait_for
from poc.tests.test_artifact_access import bind, secured
from poc.tests.test_artifact_postgres import args, artifacts
from poc.tests.test_runner_input_payload import SOURCE
from poc.tests.test_runner_monitor import certificate
from poc.tests.test_runner_postgres import journal, plan
from runner.input_delivery_http import (
    RunnerInputDeliveryClient, input_delivery_router, ready_input_router, workload_input_router,
)
from runner.input_payload import canonical, encode_input_payload
from runner.input_receiver import InputCapsuleBlobs, RunnerInputReceiver
from runner.kubernetes_api import KubernetesCleanupApi
from runner.kubernetes_inspect import Inspection
from runner.kubernetes_prerequisites import RuntimeClassExpectation, scheduling_sha256
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.kubernetes_workload import KubernetesWorkloadObserver
from runner.models import OwnedResource, RunnerMachineProfiles
from runner.provisioning import PostgresClusterProvisioner
from runner.readiness import InstallationAcceptance, connection_sha256, receiver_key_sha256, sign_installation
from runner.starting import PostgresClusterStarter
from runner.workload_input_broker import RunnerWorkloadInputBroker
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_input_dispatch import destination_resolver, locked_delivery, readiness_input_resolver
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_ready import RunnerReadyTrust
from storage.runner_release import capsule_retirement_resolver
from storage.runner_workload_input import workload_input_resolver


def create(document):
    return json.loads(kubectl('create', '-f', '-', '-o', 'json', document=document))


def controller_account(namespace):
    return 'kata-journal-' + namespace[-12:]


def release_account(namespace):
    return 'kata-release-' + namespace[-12:]


def temporary_credential(namespace):
    account = controller_account(namespace)
    create({'apiVersion': 'v1', 'kind': 'ServiceAccount',
            'metadata': {'name': account, 'namespace': 'default'}, 'automountServiceAccountToken': False})
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': account},
            'rules': [
                {'apiGroups': [''], 'resources': ['namespaces'], 'verbs': ['create']},
                {'apiGroups': [''], 'resources': ['namespaces'], 'resourceNames': [namespace],
                 'verbs': ['get', 'delete', 'retire']},
                {'apiGroups': ['node.k8s.io'], 'resources': ['runtimeclasses'], 'resourceNames': [RUNTIME],
                 'verbs': ['get']},
            ]})
    bind_role('ClusterRole', account)
    return kubectl('-n', 'default', 'create', 'token', account, '--duration=10m')


def read_only_release_credential(namespace):
    account = release_account(namespace)
    create({'apiVersion': 'v1', 'kind': 'ServiceAccount',
            'metadata': {'name': account, 'namespace': 'default'}, 'automountServiceAccountToken': False})
    resources = [('', 'namespaces', namespace), ('', 'serviceaccounts', 'sandbox'),
                 ('', 'resourcequotas', 'attempt'), ('networking.k8s.io', 'networkpolicies', 'deny-all'),
                 ('batch', 'jobs', 'agent')]
    rules = [{'apiGroups': [group], 'resources': [kind], 'resourceNames': [name], 'verbs': ['get']}
             for group, kind, name in resources]
    # The named disposable installation permits post-namespace reads through a
    # distinct observer credential. The mutation credential remains namespace-scoped.
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': account}, 'rules': rules})
    bind_role('ClusterRole', account)
    return kubectl('-n', 'default', 'create', 'token', account, '--duration=10m')


def bind_role(kind, name, namespace=None):
    metadata = {'name': name}
    if namespace is not None:
        metadata['namespace'] = namespace
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': f'{kind}Binding', 'metadata': metadata,
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': name},
            'subjects': [{'kind': 'ServiceAccount', 'name': name, 'namespace': 'default'}]})


def authorize_namespace(namespace):
    account = controller_account(namespace)
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role',
            'metadata': {'name': account, 'namespace': namespace}, 'rules': [
                {'apiGroups': [''], 'resources': ['serviceaccounts', 'resourcequotas'], 'verbs': ['create', 'get']},
                {'apiGroups': [''], 'resources': ['serviceaccounts'], 'resourceNames': ['sandbox'],
                 'verbs': ['delete']},
                {'apiGroups': [''], 'resources': ['resourcequotas'], 'resourceNames': ['attempt'],
                 'verbs': ['delete']},
                {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'],
                 'verbs': ['create', 'get', 'list']},
                {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'],
                 'resourceNames': ['deny-all'], 'verbs': ['delete', 'retire']},
                {'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['create', 'get']},
                {'apiGroups': ['batch'], 'resources': ['jobs'], 'resourceNames': ['agent'], 'verbs': ['delete']},
                {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['get', 'list']},
            ]})
    bind_role('Role', account, namespace)


@contextmanager
def private_receiver(tmp_path, assembler, signer, attester, observe_workload, workload_policy, workload_peer):
    root = tmp_path / 'receiver'
    root.mkdir(mode=0o700)
    receiver = RunnerInputReceiver('receiver-a', InputCapsuleBlobs(root), os.urandom(64), signer,
        destination_resolver(assembler, lambda cursor, peer, row, binding: peer == 'kata-controller'))
    ready_resolver = readiness_input_resolver(
        assembler, lambda cursor, peer, row, binding: peer == 'kata-controller')
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda request: request.state.peer))
    app.include_router(ready_input_router(receiver, lambda request: request.state.peer, ready_resolver))
    broker = RunnerWorkloadInputBroker(receiver, attester.public_key(),
        workload_input_resolver(assembler, workload_policy), observe_workload)
    app.include_router(workload_input_router(broker, lambda request: request.state.peer))
    ca_key, ca = authority_certificate()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    server_cert = certificate(tmp_path, ca_key, ca, 'kata-receiver', ExtendedKeyUsageOID.SERVER_AUTH)
    client_cert = certificate(tmp_path, ca_key, ca, 'kata-controller', ExtendedKeyUsageOID.CLIENT_AUTH)
    workload_cert = certificate(tmp_path, ca_key, ca, workload_peer, ExtendedKeyUsageOID.CLIENT_AUTH)

    with private_https(app, ca_pem, server_cert) as (connection, context):
        def revoke():
            return revoke_certificate(tmp_path, context, connection, ca_key, ca, workload_cert, client_cert)

        yield (RunnerInputDeliveryClient(connection, 'receiver-a', *client_cert, signer.public_key()),
               receiver, root, workload_cert, revoke)


@pytest.mark.parametrize('machine_size', ['Standard', 'Large', 'X-Large'])
def test_signed_ready_start_stop_and_cleanup_on_the_kata_cluster(secured, journal, tmp_path, machine_size):
    evidence_path = os.environ.get('RUNNER_KATA_GUEST_EVIDENCE')
    if not evidence_path:
        if os.environ.get('RUNNER_KATA_DISPOSABLE_CLUSTER') == 'ai56-kata':
            pytest.fail('The Kata guest and network evidence is required in this job.')
        pytest.skip('Requires the disposable Kata and Cilium CI cluster.')
    require_disposable_cluster()
    guest_evidence = Path(evidence_path).read_bytes()
    assert b'owned Pod and QEMU process were removed' in guest_evidence
    assert b'DNS IPv4: timeout' in guest_evidence and b'DNS IPv6: timeout' in guest_evidence
    other = plan(attempt=uuid4().hex)
    image = os.environ['RUNNER_KATA_WORKLOAD_IMAGE']
    assert image.startswith('localhost:5001/kata-workload@sha256:')
    profiles = RunnerMachineProfiles.model_validate({
        label: {**other.profile.model_dump(), 'profile_id': f'kata-{label.lower()}',
                'runtime_class': RUNTIME, 'image': image, 'cpu_millis': cpu, 'memory_mib': memory}
        for label, cpu, memory in (
            ('Standard', 500, 512), ('Large', 1000, 1024), ('X-Large', 2000, 2048),
        )
    })
    profile = profiles.for_size(machine_size)
    print(f'Validating full Kata lifecycle for {machine_size}.')
    candidate = other.model_copy(update={
        'profile': profile, 'attempt': other.attempt.model_copy(update={'profile_sha256': profile.fingerprint()}),
    })
    org, attempt = candidate.attempt.organization_id, candidate.attempt.attempt_id
    sources = [{'source': SOURCE, 'content': b'isolated signed Kata acceptance input'}]
    payload = encode_input_payload(candidate, 'install-a', sources, None)
    definition = candidate.model_copy(update={'input_sha256': digest(payload)})
    node_class = json.loads(kubectl('get', 'runtimeclass', RUNTIME, '-o', 'json'))
    runtime = RuntimeClassExpectation(uid=node_class['metadata']['uid'], handler=RUNTIME,
                                      scheduling_sha256=scheduling_sha256(node_class['scheduling']))
    config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
    connection = ClusterConnection(server=config['server'],
                                   ca_pem=base64.b64decode(config['certificate-authority-data'], validate=True).decode())
    namespace = build_sandbox_bundle(profile, definition.attempt)[0]['metadata']['name']
    admission = Path(__file__).resolve().parents[1] / 'governance' / 'sandbox-network-admission.yaml'
    kubectl('apply', '-f', str(admission))
    kubectl('apply', '-f', str(admission.with_name('sandbox-namespace-admission.yaml')))
    credential = temporary_credential(namespace)
    observer_credential = read_only_release_credential(namespace)
    journal.register_installation(org, 'install-a')
    row = journal.create(definition, 'install-a', 'kata-journal-ci')
    owner = journal.claim(org, attempt, row['revision'], 240)
    with journal.transaction(org) as cursor:
        cursor.execute('INSERT INTO test_source_authority VALUES (%s,%s,TRUE)', ('user-a', SOURCE['resource_id']))
    bind(secured, owner, sources=[SOURCE])
    operations = PostgresRunnerOperations(journal)
    operation = operations.begin(*args(owner), owner['revision'], 'Provision')

    def policy(cursor, current):
        cursor.execute('SELECT allowed FROM test_source_authority WHERE actor=%s AND resource_id=%s FOR SHARE',
                       (current.initiator_id, SOURCE['resource_id']))
        permission = cursor.fetchone()
        return current == definition and permission is not None and permission['allowed'] is True

    workload_peer = f'kata-workload-{attempt}'

    def workload_policy(cursor, row, current, claim):
        return claim.peer_sha256 == digest(workload_peer.encode()) and policy(cursor, current)

    gate = PostgresClusterCreateAuthority(journal, definition, owner['claim_token'], owner['owner_epoch'],
                                         operation['operation_token'], policy)
    provisioner = PostgresClusterProvisioner(gate, connection, lambda: credential)
    assembler = PostgresArtifactInputAssembler(secured)
    cleanup_verified = False
    receiver_stack = ExitStack()
    try:
        owned_namespace = provisioner.provision_next()
        assert owned_namespace.kind == 'Namespace' and owned_namespace.name == namespace
        authorize_namespace(namespace)
        for kind in provisioner.KINDS[1:]:
            assert provisioner.provision_next().kind == kind
        assert provisioner.provision_next() is None
        assert journal.get(org, attempt)['state'] == 'Preparing'
        extra = build_sandbox_bundle(profile, definition.attempt)[2]
        extra['metadata']['name'] = 'must-be-denied'

        def admission_rejection():
            try:
                kubectl('create', '--dry-run=server', '-f', '-', document=extra)
            except RuntimeError as error:
                assert 'Runner namespaces require the single deny-all' in str(error), str(error)
                return str(error).encode()
            return None

        fencing_evidence = wait_for(admission_rejection, 'The Runner policy admission check did not take effect.')

        def prerequisites_observed():
            try:
                return provisioner.verify_prerequisites(profiles, machine_size, runtime)
            except ClusterTransportError as error:
                if error.code != 'QUOTA_NOT_OBSERVED':
                    raise
                return None

        wait_for(prerequisites_observed, 'Kubernetes did not report the provisioned quota.')
        different_size = next(size for size in ('Standard', 'Large', 'X-Large') if size != machine_size)
        with pytest.raises(RunnerConflict, match='Machine profile'):
            provisioner.verify_prerequisites(profiles, different_size, runtime)
        sender = Ed25519PrivateKey.generate()
        installer = Ed25519PrivateKey.generate()
        attester = Ed25519PrivateKey.generate()
        monitor = Ed25519PrivateKey.generate()
        cleanup_monitor = Ed25519PrivateKey.generate()
        observations = {}
        monitor_interrupted = Event()
        lifecycle = receiver_stack.enter_context(private_monitor(tmp_path / 'monitor', observations, monitor_interrupted))
        trust = RunnerReadyTrust(installer.public_key(), sender.public_key(), assembler)
        receiver_session = private_receiver(tmp_path, assembler, sender, attester,
            KubernetesWorkloadObserver(connection, lambda: credential), workload_policy, workload_peer)
        client, receiver, blob_root, workload_cert, revoke_workload_cert = receiver_stack.enter_context(receiver_session)
        with provisioner.prepare_input(assembler, tmp_path, sources=sources) as prepared:
            delivery = provisioner.deliver_input(assembler, prepared, client)
            assert journal.get(org, attempt)['state'] == 'Preparing'
            with journal.transaction(org) as cursor:
                now = journal.now(cursor)
            approval = sign_installation(InstallationAcceptance(
                organization_id=org, installation_id='install-a', profile_sha256=profile.fingerprint(),
                cluster_connection_sha256=connection_sha256(connection),
                receiver_connection_sha256=connection_sha256(client.connection), receiver_id='receiver-a',
                receiver_key_sha256=receiver_key_sha256(trust.receiver_key), runtime_class=runtime,
                vm_isolation_sha256=digest(guest_evidence),
                admission_fencing_sha256=digest(fencing_evidence),
                network_enforcement_sha256=digest(guest_evidence),
                bootstrap_input_sha256=digest(canonical(delivery.model_dump())),
                accepted_at=now - 1, expires_at=now + 90, observation_max_age_seconds=60,
            ), installer)
            assert provisioner.mark_ready(prepared, client, profiles, machine_size, approval, trust) == (
                Inspection('READY', 'PREPARATION_VERIFIED'))
        row = journal.get(org, attempt)
        assert row['state'] == 'Ready' and row['operation_state'] == 'IDLE'
        assert not qemu_processes(), 'The isolated Kata node already has a QEMU process.'
        starter = PostgresClusterStarter(journal, connection, lambda: credential, policy, trust,
                                        monitor_key=monitor.public_key())
        job = starter.start(*args(owner), row['revision'])
        persisted = journal.get(org, attempt)
        assert (persisted['state'], persisted['operation'], persisted['operation_state']) == ('Ready', 'Start', 'STARTED')
        assert OwnedResource.model_validate(json.loads(persisted['resources_json'])[-1]) == job
        live = json.loads(kubectl('-n', namespace, 'get', 'job', job.name, '-o', 'json'))
        assert live['metadata']['uid'] == job.uid and live['spec']['template']['spec']['runtimeClassName'] == RUNTIME
        print('Signed Ready and acknowledged Start settled against PostgreSQL and the real Kata cluster API.')
        workload_proof = consume_and_start_engine(starter, definition, journal, owned_namespace, job, client.connection,
            workload_cert, workload_peer, attester, monitor, workload_policy, lifecycle, observations, monitor_interrupted)

        def retire_broker():
            assert_bootstrap_denied(workload_proof, client.connection, workload_cert, journal)
            revocation = revoke_workload_cert()
            return {**revocation, 'workload_proof_sha256': digest(canonical(workload_proof.model_dump())),
                    'revoked_attempt_http_status': 403}
        ca_file = tmp_path / 'kube-ca.pem'
        ca_file.write_bytes(connection.ca_pem.encode('ascii'))
        cleanup_api = KubernetesCleanupApi(server=connection.server, ca_file=ca_file, installation_id='install-a',
                                           token_provider=lambda: credential)
        try:
            cleanup, evidence = verify_stop_and_cleanup(journal, cleanup_api, definition, owned_namespace, job,
                policy, cleanup_monitor, lifecycle, observations, retire_broker, monitor_interrupted)
            cleanup_verified = True
        finally:
            cleanup_api.close()
        stored, = blob_root.rglob(delivery.capsule_sha256)
        resolve = capsule_retirement_resolver(
            journal, cleanup.trust, lambda cursor, peer, plan: peer == 'kata-cleanup' and policy(cursor, plan))
        revision = journal.get(org, attempt)['revision']
        with pytest.raises(RunnerConflict, match='Current release policy denied'):
            receiver.retire('kata-controller', org, attempt, revision, resolve=resolve)
        assert stored.is_file()
        with pytest.raises(RunnerConflict, match='current revoked attempt revision'):
            receiver.retire('kata-cleanup', org, attempt, revision - 1, resolve=resolve)
        assert stored.is_file()
        retired = receiver.retire('kata-cleanup', org, attempt, revision, resolve=resolve)
        with journal.transaction(org) as cursor:
            current, _ = journal.locked_attempt(cursor, org, attempt)
            settled_delivery = locked_delivery(cursor, current, definition)
        assert settled_delivery.readback == delivery
        retired.verify(sender.public_key(), settled_delivery, revision, now=retired.retired_at)
        assert not stored.exists()
        print('The exact encrypted Runner input capsule was durably retired after verified cleanup.')
        observer = KubernetesCleanupApi(server=connection.server, ca_file=ca_file, installation_id='install-a',
                                        token_provider=lambda: observer_credential)
        try:
            settle_release(journal, cleanup, observer, definition, policy, lifecycle, observations,
                           cleanup_monitor, evidence, retired, monitor_interrupted)
            print(f'{machine_size} completed the full Kata Runner lifecycle.')
        finally:
            observer.close()
    finally:
        receiver_stack.close()
        if not cleanup_verified:
            kubectl('delete', 'namespace', namespace, '--ignore-not-found', '--wait=true', '--timeout=60s', timeout=70)
        accounts = (controller_account(namespace), release_account(namespace))
        kubectl('delete', 'serviceaccounts', *accounts, '-n', 'default', '--ignore-not-found')
        kubectl('delete', 'clusterrolebindings', *accounts, '--ignore-not-found')
        kubectl('delete', 'clusterroles', *accounts, '--ignore-not-found')
