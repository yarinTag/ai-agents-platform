"""Private Runner monitor protocol using signed observations and loopback mutual TLS."""
import ipaddress
import os
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import FastAPI
from fastapi.testclient import TestClient

from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.test_runner_cleanup_evidence import release_evidence, termination
from runner.cleanup_evidence import sign_cleanup_observation
from runner.engine_start_evidence import EngineStartObservation, sign_engine_start
from runner.input_payload import canonical
from runner.kubernetes_protocol import ClusterConnection
from runner.monitor_evidence import MONITOR_PATH, MonitorQuery, MonitorScope, verify_monitor_reply
from runner.monitor_http import EvidenceMonitorService, MonitorChannelError, RunnerMonitorClient, monitor_evidence_router
from runner.monitor_spool import MonitorEvidenceSpool, observation_filename
from runner.workload_input_identity import WorkloadInputClaim


@pytest.fixture
def signed_observation():
    observed = termination()
    scope = MonitorScope(phase='termination', organization_id=observed.organization_id,
        installation_id=observed.installation_id, attempt_id=observed.attempt_id,
        revision=9, recovery_epoch=observed.recovery_epoch, plan_sha256=observed.plan_sha256,
        cluster_connection_sha256=observed.cluster_connection_sha256)
    signer, evidence_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    proof = sign_cleanup_observation(observed, evidence_key)
    service = EvidenceMonitorService(lambda peer, requested: peer == 'controller' and requested == scope,
                                     lambda _: proof, signer)
    return scope, proof, signer, service


def test_monitor_scope_challenge_and_phase_are_bound(signed_observation):
    scope, proof, signer, service = signed_observation
    query = MonitorQuery(scope=scope, challenge='1' * 64)
    response = service.observe('controller', query)
    assert verify_monitor_reply(query, response, signer.public_key()) == proof
    with pytest.raises(PermissionError, match='CHALLENGE_MISMATCH'):
        verify_monitor_reply(query.model_copy(update={'challenge': '2' * 64}), response, signer.public_key())
    wrong = EvidenceMonitorService(lambda *_: True, lambda _: sign_cleanup_observation(release_evidence(), signer),
                                   signer)
    with pytest.raises(PermissionError, match='OUTSIDE_SCOPE'):
        wrong.observe('controller', query)


@pytest.mark.parametrize('phase', ['engine-start', 'release'])
def test_monitor_exchanges_engine_start_and_exact_release_receipts(phase):
    signer, evidence_key = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    released = release_evidence()
    scope = MonitorScope(phase=phase, organization_id=released.organization_id,
        installation_id=released.installation_id, attempt_id=released.attempt_id,
        revision=released.attempt_revision, recovery_epoch=released.recovery_epoch, plan_sha256=released.plan_sha256,
        cluster_connection_sha256=released.cluster_connection_sha256,
        release_receipts_sha256=released.receipts_sha256 if phase == 'release' else None)
    if phase == 'release':
        proof = sign_cleanup_observation(released, evidence_key)
    else:
        workload = WorkloadInputClaim(organization_id=scope.organization_id, installation_id=scope.installation_id,
            receiver_id='receiver', attempt_id=scope.attempt_id, plan_sha256=scope.plan_sha256,
            namespace_uid='namespace', job_uid='job', pod_name='agent', pod_uid='pod', node_name='host',
            peer_sha256='2' * 64, owner_epoch=1, recovery_epoch=scope.recovery_epoch,
            start_operation_sha256='3' * 64, issued_at=99, expires_at=110)
        proof = sign_engine_start(EngineStartObservation(workload=workload, consumed_input_sha256='4' * 64,
            container_id='containerd://agent', started_at=100, observed_at=100), evidence_key)
    query = MonitorQuery(scope=scope, challenge='1' * 64)
    service = EvidenceMonitorService(lambda *_: True, lambda _: proof, signer)
    assert verify_monitor_reply(query, service.observe('controller', query), signer.public_key()) == proof
    if phase == 'release':
        changed = query.model_copy(update={'scope': scope.model_copy(update={'release_receipts_sha256': '9' * 64})})
        with pytest.raises(PermissionError, match='OUTSIDE_SCOPE'):
            service.observe('controller', changed)


def test_private_route_uses_authenticated_peer_and_canonical_request(signed_observation):
    scope, _, _, service = signed_observation
    request = MonitorQuery(scope=scope, challenge='1' * 64)
    app = FastAPI()
    # Simulate the ingress identity contract without letting request headers supply it.
    app.include_router(monitor_evidence_router(service, lambda _: 'unauthorized-peer'))
    with TestClient(app) as client:
        denied = client.post(MONITOR_PATH, content=canonical(request.model_dump()),
            headers={'X-Verified-Peer': 'controller', 'Content-Type': 'application/json'})
    assert denied.status_code == 403
    app = FastAPI()
    app.include_router(monitor_evidence_router(service, lambda _: 'controller'))
    with TestClient(app) as client:
        body = canonical(request.model_dump())
        headers = {'Content-Type': 'application/json'}
        assert client.post(MONITOR_PATH, content=body + b' ', headers=headers).status_code == 400
        accepted = client.post(MONITOR_PATH, content=body, headers=headers)
    assert accepted.status_code == 200 and accepted.headers['cache-control'] == 'no-store'


def certificate(tmp_path, ca_key, authority, name, usage):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(authority.subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False))
    if usage == ExtendedKeyUsageOID.SERVER_AUTH:
        builder = builder.add_extension(x509.SubjectAlternativeName([
            x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
    cert_file, key_file = tmp_path / (name + '-cert.pem'), tmp_path / (name + '-key.pem')
    cert_file.write_bytes(builder.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    key_file.chmod(0o600)
    return str(cert_file), str(key_file)


def test_real_mutual_tls_requires_controller_certificate_and_rejects_replay(tmp_path, signed_observation):
    scope, proof, signer, service = signed_observation
    ca_key, ca = authority_certificate()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    monitor_cert = certificate(tmp_path, ca_key, ca, 'monitor', ExtendedKeyUsageOID.SERVER_AUTH)
    controller_cert = certificate(tmp_path, ca_key, ca, 'controller', ExtendedKeyUsageOID.CLIENT_AUTH)
    other_ca_key, other_ca = authority_certificate()
    wrong_cert = certificate(tmp_path, other_ca_key, other_ca, 'outsider', ExtendedKeyUsageOID.CLIENT_AUTH)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == MONITOR_PATH
            subject = dict(item[0] for item in self.connection.getpeercert()['subject'])
            query = MonitorQuery.model_validate_json(self.rfile.read(int(self.headers['Content-Length'])))
            if not seen:
                seen.append(canonical(service.observe(subject['commonName'], query).model_dump()))
            body = seen[0]
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=ca_pem)
    context.load_cert_chain(*monitor_cert)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = ClusterConnection(server=f'https://127.0.0.1:{server.server_port}', ca_pem=ca_pem)
        with pytest.raises(MonitorChannelError):
            RunnerMonitorClient(connection, *wrong_cert, signer.public_key()).observe(scope)
        assert seen == []
        client = RunnerMonitorClient(connection, *controller_cert, signer.public_key())
        assert client.observe(scope) == proof
        with pytest.raises(MonitorChannelError, match='UNVERIFIED'):
            client.observe(scope)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


def test_private_monitor_recovers_after_an_authenticated_transport_disconnect(tmp_path, signed_observation):
    from poc.tests.kata_private_services import private_monitor

    scope, proof, _, _ = signed_observation
    interrupt = threading.Event()
    with private_monitor(tmp_path / 'interruptible-monitor', {scope: proof}, interrupt) as lifecycle:
        interrupt.set()
        with pytest.raises(MonitorChannelError, match='MONITOR_OBSERVATION_UNVERIFIED'):
            lifecycle.client.observe(scope)
        interrupt.clear()
        assert lifecycle.client.observe(scope) == proof


@pytest.mark.skipif(os.name != 'posix', reason='Private spool requires POSIX descriptor-relative I/O')
def test_spool_rejects_link_and_observes_atomic_replacement(tmp_path, signed_observation):
    scope, proof, _, _ = signed_observation
    root = tmp_path / 'monitor'
    root.mkdir(mode=0o700)
    path = root / observation_filename(scope)
    candidate = tmp_path / 'candidate'
    candidate.write_bytes(canonical(proof.model_dump()))
    candidate.chmod(0o600)
    path.symlink_to(candidate)
    with MonitorEvidenceSpool(root) as spool:
        with pytest.raises(OSError):
            spool(scope)
        candidate.replace(path)
        assert spool(scope) == proof
