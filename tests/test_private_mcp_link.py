"""Exercise real mTLS with memory BIOs and disposable keys. No network service."""
import hashlib
from pathlib import Path
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as pem
from cryptography.x509.oid import ExtendedKeyUsageOID

from integrations.mcp_profiles import MCPProfile
from tests.kubernetes_https_support import authority_certificate
from tests.test_runner_monitor import certificate


@pytest.fixture
def link(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_INSTALLATION_ID', 'pilot')
    monkeypatch.setenv('PLATFORM_CONNECTIVITY', 'air_gapped')
    key, ca = authority_certificate()
    server = certificate(tmp_path, key, ca, 'server', ExtendedKeyUsageOID.SERVER_AUTH)
    client, private = certificate(tmp_path, key, ca, 'client', ExtendedKeyUsageOID.CLIENT_AUTH)
    leaf = x509.load_pem_x509_certificate(Path(client).read_bytes())
    identity = 'urn:agents:mcp:pilot:' + hashlib.sha256(b'org-a\0inventory').hexdigest()
    signed = (x509.CertificateBuilder().subject_name(leaf.subject).issuer_name(ca.subject)
              .public_key(leaf.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(leaf.not_valid_before_utc).not_valid_after(leaf.not_valid_after_utc)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
              .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(identity)]), critical=False)
              .sign(key, hashes.SHA256()))
    Path(client).write_bytes(signed.public_bytes(pem.Encoding.PEM))
    profile = MCPProfile(organization_id='org-a', connector_id='inventory', transport='http',
        url='https://127.0.0.1:9443/mcp', allow_private_endpoint=True,
        resources={'notes': {'tool': 'read', 'arguments': {}}},
        private_link=dict(installation_id='pilot', address='127.0.0.1', port=9443,
            placement='customer_hosted', approved_result_egress=False, enabled=True,
            peer_pem=Path(server[0]).read_text(), client_cert_file=client, client_key_file=private,
            client_sha256=hashlib.sha256(Path(client).read_bytes()).hexdigest()))
    return profile, server, key, ca


def handshake(profile, server, ca):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*server)
    context.load_verify_locations(cadata=ca.public_bytes(pem.Encoding.PEM).decode())
    context.verify_mode = ssl.CERT_REQUIRED
    client_in, client_out, server_in, server_out = (ssl.MemoryBIO() for _ in range(4))
    client = profile.tls_verification().wrap_bio(client_in, client_out, server_hostname='127.0.0.1')
    peer = context.wrap_bio(server_in, server_out, server_side=True)
    for _ in range(10):
        done = 0
        for side, outgoing, incoming in ((client, client_out, server_in), (peer, server_out, client_in)):
            try:
                side.do_handshake()
                done += 1
            except ssl.SSLWantReadError:
                pass
            incoming.write(outgoing.read())
        if done == 2:
            return peer.getpeercert()
    pytest.fail('Mutual TLS handshake did not complete')


def test_private_identity_and_server_leaf_pin(link, tmp_path):
    profile, server, key, ca = link
    profile.verify()
    assert handshake(profile, server, ca)['subjectAltName'][0][1].startswith('urn:agents:mcp:pilot:')
    replacement = certificate(tmp_path, key, ca, 'replacement', ExtendedKeyUsageOID.SERVER_AUTH)
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(profile, replacement, ca)


def test_private_link_scope_and_revocation(link, monkeypatch):
    profile, *_ = link
    route = profile.private_link
    for changes in ({'organization_id': 'org-b'}, {'connector_id': 'different'},
                    {'url': 'https://127.0.0.1:9000/mcp'}, {'private_link': None},
                    {'private_link': route.model_copy(update={'enabled': False})},
                    {'private_link': route.model_copy(update={'placement': 'vendor_hosted_dedicated',
                                                              'approved_result_egress': True})}):
        with pytest.raises(ValueError):
            profile.model_copy(update=changes).verify()
    monkeypatch.setenv('PLATFORM_INSTALLATION_ID', 'different')
    with pytest.raises(ValueError):
        profile.verify()
    monkeypatch.setenv('PLATFORM_INSTALLATION_ID', 'pilot')
    Path(route.client_cert_file).write_bytes(b'replaced')
    with pytest.raises(ValueError, match='identity changed'):
        profile.verify()
