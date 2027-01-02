"""Resolve deployment-owned MCP targets and exact read recipes."""
import hashlib
import json
import os
import re
import ssl
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from .tool_definitions import ToolAccessError
from .mcp_private_link import PrivateLink
from runtime.engine_boundary import connectivity

PROVIDER = 'mcp'
OPERATION = 'read_resource'
ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'


class ReadRecipe(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    tool: str = Field(pattern=r'^[A-Za-z0-9_.:-]{1,128}$')
    arguments: dict


class MCPProfile(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    organization_id: str = Field(min_length=1)
    connector_id: str = Field(min_length=1)
    transport: Literal['stdio', 'http', 'sse']
    command: str | None = None
    args: list[str] = Field(default_factory=list, max_length=32)
    url: str | None = None
    allow_private_endpoint: bool = False
    private_link: PrivateLink | None = None
    sse_post_path: str | None = None
    bearer_token_file: str | None = None
    ca_pem: str | None = Field(default=None, min_length=1, max_length=65536)
    resources: dict[str, ReadRecipe] = Field(min_length=1, max_length=64)

    def verify(self):
        if any(not re.fullmatch(ID_PATTERN, key) for key in self.resources):
            raise ValueError('Invalid resource identity.')
        if self.transport == 'stdio':
            if (not self.command or not Path(self.command).is_absolute() or self.url or self.sse_post_path
                    or self.bearer_token_file or self.ca_pem is not None or self.allow_private_endpoint or self.private_link
                    or Path(self.command).suffix.lower() in ('.bat', '.cmd', '.ps1')):
                raise ValueError('Stdio requires an absolute deployment-managed executable.')
            return
        endpoint = urlsplit(self.url or '')
        if (self.command or self.args or endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username
                or endpoint.password or endpoint.fragment or endpoint.query or not endpoint.path.startswith('/')
                or self.transport == 'http' and self.sse_post_path):
            raise ValueError('HTTP requires an exact HTTPS endpoint.')
        if self.transport == 'sse' and not re.fullmatch(r'/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+/?', self.sse_post_path or ''):
            raise ValueError('SSE requires an exact message POST path.')
        if self.bearer_token_file is not None and not Path(self.bearer_token_file).is_absolute():
            raise ValueError('HTTP credential file must use an absolute deployment-owned path.')
        self.tls_verification()

    def tls_verification(self) -> ssl.SSLContext | Literal[True]:
        if self.private_link is not None:
            return self.private_link.context(self)
        if connectivity() == 'air_gapped':
            raise ValueError('Air-gapped remote MCP requires a customer-local authenticated route.')
        if self.ca_pem is None:
            return True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            context.load_verify_locations(cadata=self.ca_pem)
        except (ssl.SSLError, ValueError):
            raise ValueError('MCP ca_pem must contain valid PEM certificates.') from None
        return context

    def fingerprint(self):
        # A new optional trust bundle must not invalidate previously frozen default-trust profiles.
        fields = self.model_dump(exclude={'ca_pem'} if self.ca_pem is None else None)
        if not self.allow_private_endpoint:
            fields.pop('allow_private_endpoint')
        if self.private_link is None:
            fields.pop('private_link')
        return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False).encode()).hexdigest()


def load_profile(connector):
    path = Path(os.environ.get('PLATFORM_MCP_PROFILES_FILE', ''))
    reference = (connector.configuration or {}).get('profile_id')
    if not path.is_absolute() or not isinstance(reference, str) or not re.fullmatch(ID_PATTERN, reference):
        raise ToolAccessError('Deployment MCP profile is unavailable.')
    try:
        with path.open('rb') as file:
            raw = file.read(128_001)
        if len(raw) > 128_000:
            raise ValueError('Profile file exceeds its bounds.')
        profile = MCPProfile.model_validate(json.loads(raw)[reference])
        profile.verify()
        profile.fingerprint()
        if (profile.organization_id, profile.connector_id) != (connector.organization_id, connector.id):
            raise ValueError('Connector identity differs from the deployment profile.')
        return profile
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        raise ToolAccessError('Deployment MCP profile is invalid or outside this connector scope.') from None
