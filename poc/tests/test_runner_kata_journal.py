"""Provision, settle signed Ready and dispatch Start through the real Kata CI API."""
import asyncio
import base64
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import ssl
from threading import Thread
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi import FastAPI

from governance.sandbox_manifests import build_sandbox_bundle
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.runner_kata_acceptance import IMAGE, RUNTIME, kubectl, require_disposable_cluster, wait_for
from poc.tests.test_artifact_access import bind, secured
from poc.tests.test_artifact_postgres import args, artifacts
from poc.tests.test_runner_input_payload import SOURCE
from poc.tests.test_runner_monitor import certificate
from poc.tests.test_runner_postgres import journal, plan
from runner.input_delivery_http import RunnerInputDeliveryClient, input_delivery_router, ready_input_router
from runner.input_payload import canonical, encode_input_payload, MAX_INPUT_BYTES
from runner.input_receiver import InputCapsuleBlobs, RunnerInputReceiver
from runner.kubernetes_inspect import Inspection
from runner.kubernetes_prerequisites import RuntimeClassExpectation, scheduling_sha256
from runner.kubernetes_protocol import ClusterConnection, ClusterTransportError
from runner.models import OwnedResource, RunnerMachineProfiles
from runner.provisioning import PostgresClusterProvisioner
from runner.readiness import InstallationAcceptance, connection_sha256, receiver_key_sha256, sign_installation
from runner.starting import PostgresClusterStarter
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_input_dispatch import destination_resolver, readiness_input_resolver
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_ready import RunnerReadyTrust


def digest(value):
    return hashlib.sha256(value).hexdigest()


def create(document):
    return json.loads(kubectl('create', '-f', '-', '-o', 'json', document=document))


def temporary_credential(namespace):
    account = 'kata-journal-fixture'
    create({'apiVersion': 'v1', 'kind': 'ServiceAccount',
            'metadata': {'name': account, 'namespace': 'default'}, 'automountServiceAccountToken': False})
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole', 'metadata': {'name': account},
            'rules': [
                {'apiGroups': [''], 'resources': ['namespaces'], 'verbs': ['create']},
                {'apiGroups': [''], 'resources': ['namespaces'], 'resourceNames': [namespace], 'verbs': ['get']},
                {'apiGroups': ['node.k8s.io'], 'resources': ['runtimeclasses'], 'resourceNames': [RUNTIME],
                 'verbs': ['get']},
            ]})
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
    account = 'kata-journal-fixture'
    create({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role',
            'metadata': {'name': account, 'namespace': namespace}, 'rules': [
                {'apiGroups': [''], 'resources': ['serviceaccounts', 'resourcequotas'], 'verbs': ['create', 'get']},
                {'apiGroups': ['networking.k8s.io'], 'resources': ['networkpolicies'],
                 'verbs': ['create', 'get', 'list']},
                {'apiGroups': ['batch'], 'resources': ['jobs'], 'verbs': ['create', 'get']},
                {'apiGroups': [''], 'resources': ['pods'], 'verbs': ['list']},
            ]})
    bind_role('Role', account, namespace)


@contextmanager
def private_receiver(tmp_path, assembler, signer):
    root = tmp_path / 'receiver'
    root.mkdir(mode=0o700)
    receiver = RunnerInputReceiver('receiver-a', InputCapsuleBlobs(root), os.urandom(64), signer,
        destination_resolver(assembler, lambda cursor, peer, row, binding: peer == 'kata-controller'))
    ready_resolver = readiness_input_resolver(
        assembler, lambda cursor, peer, row, binding: peer == 'kata-controller')
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda request: request.state.peer))
    app.include_router(ready_input_router(receiver, lambda request: request.state.peer, ready_resolver))
    ca_key, ca = authority_certificate()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    server_cert = certificate(tmp_path, ca_key, ca, 'kata-receiver', ExtendedKeyUsageOID.SERVER_AUTH)
    client_cert = certificate(tmp_path, ca_key, ca, 'kata-controller', ExtendedKeyUsageOID.CLIENT_AUTH)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            peer = dict(item[0] for item in self.connection.getpeercert()['subject'])['commonName']
            size = int(self.headers['Content-Length'])
            if not 0 <= size <= MAX_INPUT_BYTES:
                self.send_error(400)
                return
            body = self.rfile.read(size)

            async def forward():
                async def authenticated_app(scope, receive, send):
                    scope['state'] = {'peer': peer}
                    await app(scope, receive, send)

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authenticated_app),
                                             base_url='http://receiver.internal') as client:
                    return await client.post(self.path, content=body, headers=list(self.headers.items()))

            result = asyncio.run(forward())
            self.send_response(result.status_code)
            self.send_header('Content-Type', result.headers['content-type'])
            self.send_header('Content-Length', str(len(result.content)))
            self.end_headers()
            self.wfile.write(result.content)

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*server_cert)
    context.load_verify_locations(cadata=ca_pem)
    context.verify_mode = ssl.CERT_REQUIRED
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = ClusterConnection(server=f'https://127.0.0.1:{server.server_port}', ca_pem=ca_pem)
        yield RunnerInputDeliveryClient(connection, 'receiver-a', *client_cert, signer.public_key())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


def test_signed_ready_and_start_on_the_kata_cluster(secured, journal, tmp_path):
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
    profile = other.profile.model_copy(update={'runtime_class': RUNTIME, 'image': IMAGE})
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
    profiles = RunnerMachineProfiles(Standard=profile, Large=profile, **{'X-Large': profile})
    config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
    connection = ClusterConnection(server=config['server'],
                                   ca_pem=base64.b64decode(config['certificate-authority-data'], validate=True).decode())
    namespace = build_sandbox_bundle(profile, definition.attempt)[0]['metadata']['name']
    admission = Path(__file__).resolve().parents[1] / 'governance' / 'sandbox-network-admission.yaml'
    kubectl('apply', '-f', str(admission))
    credential = temporary_credential(namespace)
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

    gate = PostgresClusterCreateAuthority(journal, definition, owner['claim_token'], owner['owner_epoch'],
                                         operation['operation_token'], policy)
    provisioner = PostgresClusterProvisioner(gate, connection, lambda: credential)
    assembler = PostgresArtifactInputAssembler(secured)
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
                return provisioner.verify_prerequisites(profiles, 'Standard', runtime)
            except ClusterTransportError as error:
                if error.code != 'QUOTA_NOT_OBSERVED':
                    raise
                return None

        wait_for(prerequisites_observed, 'Kubernetes did not report the provisioned quota.')
        sender = Ed25519PrivateKey.generate()
        installer = Ed25519PrivateKey.generate()
        trust = RunnerReadyTrust(installer.public_key(), sender.public_key(), assembler)
        with private_receiver(tmp_path, assembler, sender) as client:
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
                assert provisioner.mark_ready(prepared, client, profiles, 'Standard', approval, trust) == (
                    Inspection('READY', 'PREPARATION_VERIFIED'))
        row = journal.get(org, attempt)
        assert row['state'] == 'Ready' and row['operation_state'] == 'IDLE'
        starter = PostgresClusterStarter(journal, connection, lambda: credential, policy, trust)
        job = starter.start(*args(owner), row['revision'])
        persisted = journal.get(org, attempt)
        assert (persisted['state'], persisted['operation'], persisted['operation_state']) == ('Ready', 'Start', 'STARTED')
        assert OwnedResource.model_validate(json.loads(persisted['resources_json'])[-1]) == job
        live = json.loads(kubectl('-n', namespace, 'get', 'job', job.name, '-o', 'json'))
        assert live['metadata']['uid'] == job.uid and live['spec']['template']['spec']['runtimeClassName'] == RUNTIME
        print('Signed Ready and acknowledged Start settled against PostgreSQL and the real Kata cluster API.')
    finally:
        kubectl('delete', 'namespace', namespace, '--ignore-not-found', '--wait=true', '--timeout=60s', timeout=70)
