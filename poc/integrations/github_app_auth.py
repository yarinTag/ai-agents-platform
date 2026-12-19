"""Host-owned GitHub credentials scoped to a single governed repository."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import json
import os
import re
import time

from .provider_http import request_json
from .tool_definitions import ToolAccessError, resource_values, valid_repository

_PAT_KEYS = ('token', 'personal_access_token', 'api_key', 'GITHUB_PERSONAL_ACCESS_TOKEN')
_APP_PROFILES = 'PLATFORM_GITHUB_APP_PRIVATE_PROFILES'
CLONE_ACCESS = {'contents': 'read'}
PR_ACCESS = {'pull_requests': 'read'}
EVIDENCE_ACCESS = {**PR_ACCESS, 'contents': 'read', 'administration': 'read',
                   'statuses': 'read', 'checks': 'read'}
_READ_PERMISSIONS = {*EVIDENCE_ACCESS, 'issues'}
_WRITE_PERMISSIONS = {'contents', 'pull_requests'}


def headers(token):
    return {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2026-03-10'}


def _id(value):
    return type(value) is int and 0 < value < 2**63


def _app_profile(connector):
    try:
        profiles = json.loads(os.getenv(_APP_PROFILES, '{}'))
        profile = profiles[connector.organization_id][connector.id]
        if not isinstance(profile, dict) or set(profile) != {'app_id', 'installation_id', 'private_key', 'repositories'}:
            raise ValueError()
        if not _id(profile['app_id']) or not _id(profile['installation_id']):
            raise ValueError()
        pem, repositories = profile['private_key'], profile['repositories']
        if (not isinstance(pem, str) or not 100 <= len(pem) <= 16_384
                or not isinstance(repositories, dict) or not repositories
                or any(not valid_repository(name) or not _id(identifier) for name, identifier in repositories.items())
                or len(set(repositories.values())) != len(repositories)):
            raise ValueError()
        return profile
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ToolAccessError('The GitHub App profile is missing or invalid for this connector.') from None


def require_github_credentials(connector):
    configuration = connector.configuration or {}
    mode = configuration.get('github_auth_mode', 'pat')
    if mode == 'app':
        return _app_profile(connector)
    if mode != 'pat':
        raise ToolAccessError('GitHub credential mode must be app or pat.')
    token = next((configuration[key].strip() for key in _PAT_KEYS
                  if isinstance(configuration.get(key), str) and configuration[key].strip()), None)
    if not token:
        raise ToolAccessError('The GitHub connector has no configured access token.')
    return token


def _signing_key(pem):
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError()
        return key
    except (TypeError, ValueError, UnsupportedAlgorithm):
        raise ToolAccessError('The GitHub App private key must be an unencrypted RSA signing key.') from None


def check_app_configuration(connector):
    profile = _app_profile(connector)
    approved = set(resource_values(connector.configuration, 'repositories'))
    if not approved or not approved <= profile['repositories'].keys():
        raise ToolAccessError('Every approved repository must be bound in this GitHub App profile.')
    _signing_key(profile['private_key'])


def _jwt(app_id, pem, now):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    def encoded(value):
        return base64.urlsafe_b64encode(value).rstrip(b'=')

    claims = json.dumps({'iss': str(app_id), 'iat': now - 60, 'exp': now + 300}).encode()
    signing = encoded(b'{"alg":"RS256","typ":"JWT"}') + b'.' + encoded(claims)
    signature = _signing_key(pem).sign(signing, padding.PKCS1v15(), hashes.SHA256())
    return (signing + b'.' + encoded(signature)).decode()


@dataclass(frozen=True)
class RepositoryCredential:
    organization_id: str
    connector_id: str
    repository: str
    secret: str = field(repr=False)
    app_id: int | None = None
    installation_id: int | None = None
    repository_id: int | None = None

    def require_current(self, connector):
        if credential_for(connector, self.repository) != self:
            raise ToolAccessError('GitHub credentials changed during this action. Start a fresh authorized request.')

    def issue(self, permissions, authorize):
        authorize()
        if self.app_id is None:
            return self.secret, None
        if not permissions or any(
            (permission not in _READ_PERMISSIONS or level != 'read')
            and (permission not in _WRITE_PERMISSIONS or level != 'write')
            for permission, level in permissions.items()
        ):
            raise ToolAccessError('A GitHub App token requires explicit supported repository permissions.')
        started = int(time.time())
        value = request_json('api.github.com', f'/app/installations/{self.installation_id}/access_tokens',
            headers(_jwt(self.app_id, self.secret, started)),
            payload={'repository_ids': [self.repository_id], 'permissions': permissions}, accepted=(201,))
        authorize()
        return self._verify(value, permissions)

    def _verify(self, value, permissions):
        try:
            expiration = datetime.fromisoformat(value['expires_at'].replace('Z', '+00:00'))
            if expiration.tzinfo is None or expiration.utcoffset() != timezone.utc.utcoffset(None):
                raise ValueError()
            deadline = expiration.timestamp()
            token, repositories, granted = value['token'], value['repositories'], value['permissions']
            now = time.time()
            if (not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~-]{16,8192}', token)
                    or not now + 30 < deadline <= now + 3600
                    or value.get('repository_selection') not in (None, 'selected')
                    or not isinstance(repositories, list) or len(repositories) != 1
                    or repositories[0].get('id') != self.repository_id
                    or not _id(repositories[0].get('id'))
                    or repositories[0].get('full_name') != self.repository
                    or granted not in (permissions, {**permissions, 'metadata': 'read'})):
                raise ValueError()
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            raise ToolAccessError('GitHub did not confirm the requested repository, permissions and token lifetime.') from None
        return token, deadline


def credential_for(connector, repository):
    if (not connector or connector.provider.lower() != 'github' or connector.status != 'CONNECTED'
            or not valid_repository(repository)):
        raise ToolAccessError('Repository must use an available GitHub connector and exact owner/name identifier.')
    auth = require_github_credentials(connector)
    if isinstance(auth, str):
        return RepositoryCredential(connector.organization_id, connector.id, repository, auth)
    repository_id = auth['repositories'].get(repository)
    if not repository_id or repository not in resource_values(connector.configuration, 'repositories'):
        raise ToolAccessError('The repository is not bound to this GitHub App connector.')
    return RepositoryCredential(connector.organization_id, connector.id, repository, auth['private_key'],
                                auth['app_id'], auth['installation_id'], repository_id)
