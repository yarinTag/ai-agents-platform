"""Operator-owned private OIDC installation settings."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Installation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    installation_id: str = Field(min_length=1, max_length=128)
    organization_id: str = Field(min_length=1, max_length=200)
    issuer: str
    client_id: str = Field(min_length=1, max_length=256)
    authorization_endpoint: str
    token_endpoint: str
    address: str
    redirect_uri: str
    ca_pem: str
    jwks: dict
    revision: int = Field(ge=1)
    subjects: dict[str, str]
    required_group: str = Field(min_length=1, max_length=256)

    @model_validator(mode='after')
    def validate_profile(self):
        for url in (self.issuer, self.authorization_endpoint, self.token_endpoint, self.redirect_uri):
            parsed = urlsplit(url)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.fragment or parsed.query or parsed.port == 0
                    or not url.isascii() or '\\' in url or any(ord(c) <= 32 for c in url)):
                raise ValueError('Expected a fixed HTTPS URL.')
        if (urlsplit(self.redirect_uri).path != '/' or 'PRIVATE KEY' in self.ca_pem.upper()
                or len(self.ca_pem) > 196608 or not x509.load_pem_x509_certificates(self.ca_pem.encode())
                or any(urlsplit(url).netloc != urlsplit(self.issuer).netloc
                       for url in (self.authorization_endpoint, self.token_endpoint))):
            raise ValueError('Unexpected IdP origin, callback or trust root.')
        addr = ipaddress.ip_address(self.address)
        if not any(addr in ipaddress.ip_network(net) for net in
                   ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')):
            raise ValueError('Private IdP address required.')
        if (not self.subjects or len(set(self.subjects.values())) != len(self.subjects)
                or any(not k.strip() or not v.strip() for k, v in self.subjects.items())
                or not isinstance(self.jwks.get('keys'), list) or not self.jwks['keys']
                or any(not isinstance(key, dict) or 'd' in key or 'k' in key for key in self.jwks['keys'])):
            raise ValueError('Invalid identity or public key inventory.')
        return self

    def digest(self):
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def configured():
    return 'PLATFORM_OIDC_PROFILE' in os.environ


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate field.')
    return obj


def profile():
    path = Path(os.environ.get('PLATFORM_OIDC_PROFILE', ''))
    if not path.is_absolute() or not path.is_file() or path.stat().st_size > 1048576:
        raise ValueError('Invalid installation profile.')
    raw = path.read_bytes()
    cfg = Installation.model_validate(json.loads(raw, object_pairs_hook=_unique))
    target = f'{cfg.address}:{urlsplit(cfg.token_endpoint).port or 443}'
    if (os.getenv('PLATFORM_OIDC_SHA256', hashlib.sha256(raw).hexdigest()) != hashlib.sha256(raw).hexdigest()
            or os.getenv('PLATFORM_OIDC_TARGET', target) != target):
        raise ValueError('Installation inventory mismatch.')
    if cfg.installation_id != os.getenv('PLATFORM_INSTALLATION_ID'):
        raise ValueError('Installation mismatch.')
    return cfg
