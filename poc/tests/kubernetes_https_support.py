"""Disposable loopback TLS certificates and Kubernetes error responses."""
import ipaddress
import json
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def authority_certificate():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Isolated transport test CA')])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256()))
    return key, certificate


def loopback_tls(tmp_path):
    ca_key, ca = authority_certificate()
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    leaf = (x509.CertificateBuilder().subject_name(name).issuer_name(ca.subject)
        .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),
            x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
        .sign(ca_key, hashes.SHA256()))
    certificate_path, key_path = tmp_path / 'leaf.pem', tmp_path / 'leaf-key.pem'
    certificate_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    key_path.chmod(0o600)
    return ca.public_bytes(serialization.Encoding.PEM).decode(), certificate_path, key_path


@pytest.fixture
def tls_error_server(tmp_path):
    ca_pem, certificate_path, key_path = loopback_tls(tmp_path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.observed.append((self.path, self.headers.get('Authorization')))
            document = dict(apiVersion='v1', kind='Status', status='Failure',
                code=self.server.response_status, reason=self.server.response_reason,
                message='private-provider-body')
            status = self.server.response_status
            if self.command == 'GET':
                recorded = self.server.read_documents.get(urlsplit(self.path).path, self.server.read_document)
                if recorded is not None:
                    status, document = 200, recorded
            body = json.dumps(document).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Location', self.server.endpoint + '/redirected')
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.server.mutations.append(self.command)
            self.server.mutation_bodies.append(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
            self.do_GET()

        def do_DELETE(self):
            self.do_POST()

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    server.endpoint = f'https://127.0.0.1:{server.server_port}'
    server.observed, server.response_status = [], 503
    server.mutations, server.response_reason = [], 'TransportProbe'
    server.mutation_bodies, server.read_document = [], None
    server.read_documents = {}
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate_path, key_path)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, ca_pem
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        assert not thread.is_alive()
