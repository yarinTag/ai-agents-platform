"""Deployment-managed, tenant-specific MCP peering over mutually authenticated TLS."""
import hashlib
import ipaddress
import os
from pathlib import Path
import ssl
import stat
from urllib.parse import urlsplit
from typing import Literal

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID
from pydantic import BaseModel, ConfigDict, Field

from runtime.engine_boundary import connectivity


def _required_extension(cert, kind):
    try:
        return cert.extensions.get_extension_for_class(kind).value
    except x509.ExtensionNotFound:
        raise ValueError('Missing mandatory private MCP certificate extension.') from None


class PrivateLink(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    installation_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')
    address: str = Field(max_length=45)
    port: int = Field(ge=1, le=65535)
    placement: Literal['customer_hosted', 'vendor_hosted_dedicated']
    approved_result_egress: bool
    peer_pem: str = Field(max_length=16384)
    client_cert_file: str = Field(max_length=4096)
    client_key_file: str = Field(max_length=4096)
    client_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    enabled: bool

    def check(self, profile):
        if not self.enabled or self.installation_id != os.environ.get('PLATFORM_INSTALLATION_ID'):
            raise ValueError('Private MCP route disabled or outside this installation.')
        vendor = self.placement == 'vendor_hosted_dedicated'
        if self.approved_result_egress != vendor or (vendor and connectivity() == 'air_gapped'):
            raise ValueError('Private MCP data boundary is not approved.')
        endpoint = urlsplit(profile.url or '')
        if (profile.transport not in ('http', 'sse') or not profile.allow_private_endpoint
                or profile.ca_pem is not None or endpoint.scheme != 'https'
                or (endpoint.port or 443) != self.port):
            raise ValueError('Private MCP requires one exact HTTPS route with pinned peer trust.')
        address = ipaddress.ip_address(self.address)
        if not any(address in ipaddress.ip_network(network) for network in
                   ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7', '127.0.0.1/32', '::1/128')):
            raise ValueError('MCP route requires a fixed internal address.')
        identity = hashlib.sha256(profile.organization_id.encode() + b'\0' + profile.connector_id.encode()).hexdigest()
        expected = f'urn:agents:mcp:{self.installation_id}:{identity}'
        cert = self._file(self.client_cert_file)
        key = self._file(self.client_key_file)
        if os.name != 'nt' and stat.S_IMODE(key.stat().st_mode) & 0o007:
            raise ValueError('Private MCP key is world accessible.')
        raw = cert.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.client_sha256:
            raise ValueError('Private MCP identity changed.')
        leaf = x509.load_pem_x509_certificate(raw)
        identities = _required_extension(leaf, x509.SubjectAlternativeName)
        if identities.get_values_for_type(x509.UniformResourceIdentifier) != [expected]:
            raise ValueError('MCP client certificate is outside the installation or connector scope.')
        if ExtendedKeyUsageOID.CLIENT_AUTH not in _required_extension(leaf, x509.ExtendedKeyUsage):
            raise ValueError('MCP client authentication certificate required.')

    @staticmethod
    def _file(raw):
        path = Path(raw)
        if (not path.is_absolute() or path.is_symlink() or not path.is_file()
                or not 0 < path.stat().st_size <= 65536):
            raise ValueError('Invalid private MCP credential file.')
        return path

    def context(self, profile):
        self.check(profile)
        peers = x509.load_pem_x509_certificates(self.peer_pem.encode('ascii'))
        if (len(peers) != 1 or 'PRIVATE KEY' in self.peer_pem or
                ExtendedKeyUsageOID.SERVER_AUTH not in _required_extension(peers[0], x509.ExtendedKeyUsage)):
            raise ValueError('Pin a single private MCP server leaf certificate.')
        try:
            if peers[0].extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
                raise ValueError('Private MCP peer must be an end-entity certificate.')
        except x509.ExtensionNotFound:
            pass
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cadata=self.peer_pem)
        context.load_cert_chain(self.client_cert_file, self.client_key_file, password=lambda: b'')
        self.check(profile)
        return context
