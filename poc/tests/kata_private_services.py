"""Private mTLS fixture endpoints and explicit certificate revocation in Kata CI."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import socket
import ssl
from threading import Thread
from urllib.parse import urlsplit

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi import FastAPI

from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.test_runner_monitor import certificate
from runner.input_payload import MAX_INPUT_BYTES
from runner.kubernetes_protocol import ClusterConnection
from runner.monitor_http import EvidenceMonitorService, RunnerMonitorClient, monitor_evidence_router
from runner.monitor_lifecycle import RunnerLifecycleMonitor


@contextmanager
def private_https(app, ca_pem, server_cert, *, interrupt=None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            peer = dict(item[0] for item in self.connection.getpeercert()['subject'])['commonName']
            size = int(self.headers['Content-Length'])
            if not 0 <= size <= MAX_INPUT_BYTES:
                self.send_error(400)
                return
            body = self.rfile.read(size)
            if interrupt is not None and interrupt.is_set():
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return

            async def forward():
                async def authenticated_app(scope, receive, send):
                    scope['state'] = {'peer': peer}
                    await app(scope, receive, send)

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=authenticated_app),
                                             base_url='http://fixture.internal') as client:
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
        yield connection, context
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()


def revoke_certificate(tmp_path, context, connection, issuer_key, issuer, revoked_cert, control_cert):
    """Publish a signed CRL and observe actual peer-specific handshake rejection."""
    leaf = x509.load_pem_x509_certificate(Path(revoked_cert[0]).read_bytes())
    now = datetime.now(timezone.utc)
    revoked = (x509.RevokedCertificateBuilder().serial_number(leaf.serial_number)
               .revocation_date(now).build())
    crl = (x509.CertificateRevocationListBuilder().issuer_name(issuer.subject)
           .last_update(now - timedelta(seconds=2)).next_update(now + timedelta(minutes=5))
           .add_revoked_certificate(revoked).sign(issuer_key, hashes.SHA256()))
    encoded = crl.public_bytes(serialization.Encoding.PEM)
    path = tmp_path / 'workload-revocation.pem'
    path.write_bytes(encoded)
    context.load_verify_locations(cafile=str(path))
    context.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
    authority = urlsplit(connection.server)

    @contextmanager
    def connect(identity):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.maximum_version = ssl.TLSVersion.TLSv1_2
        tls.load_verify_locations(cadata=connection.ca_pem)
        tls.load_cert_chain(*identity)
        with socket.create_connection((authority.hostname, authority.port), timeout=10) as transport:
            with tls.wrap_socket(transport, server_hostname=authority.hostname) as authenticated:
                yield authenticated

    with connect(control_cert) as control:
        assert control.version() == 'TLSv1.2'
    with pytest.raises(ssl.SSLError, match='CERTIFICATE_REVOKED'):
        with connect(revoked_cert):
            pytest.fail('Revoked workload certificate completed an authenticated handshake.')
    return {'serial': str(leaf.serial_number), 'crl_sha256': hashlib.sha256(encoded).hexdigest(),
            'workload_tls': 'CERTIFICATE_REVOKED', 'controller_tls': 'TLSv1.2'}


@contextmanager
def private_monitor(tmp_path, observations, interrupt):
    """Serve exact current-scope fixture observations over a distinct private monitor channel."""
    tmp_path.mkdir(mode=0o700)
    ca_key, ca = authority_certificate()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode()
    server_cert = certificate(tmp_path, ca_key, ca, 'kata-monitor', ExtendedKeyUsageOID.SERVER_AUTH)
    controller_cert = certificate(tmp_path, ca_key, ca, 'kata-monitor-controller', ExtendedKeyUsageOID.CLIENT_AUTH)
    reply_signer = Ed25519PrivateKey.generate()
    service = EvidenceMonitorService(
        lambda peer, scope: peer == 'kata-monitor-controller' and scope in observations,
        lambda scope: observations[scope], reply_signer)
    app = FastAPI()
    app.include_router(monitor_evidence_router(service, lambda request: request.state.peer))
    with private_https(app, ca_pem, server_cert, interrupt=interrupt) as (connection, _):
        yield RunnerLifecycleMonitor(RunnerMonitorClient(connection, *controller_cert, reply_signer.public_key()))
