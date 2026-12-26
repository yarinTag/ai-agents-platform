"""Explicit TLS Kubernetes cleanup transport with bounded, secret-free failures."""
import json
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .models import OwnedResource
from .kubernetes_protocol import ClusterConnection
from .readiness import connection_sha256

_NAMESPACE = r'sbx-[a-f0-9]{24}-[a-f0-9]{32}'
_PATH = re.compile(rf'(?:/api/v1/namespaces/{_NAMESPACE}'
    rf'(?:/(?:serviceaccounts/sandbox|resourcequotas/attempt))?'
    rf'|/apis/networking\.k8s\.io/v1/namespaces/{_NAMESPACE}/networkpolicies/deny-all'
    rf'|/apis/batch/v1/namespaces/{_NAMESPACE}/jobs/agent)')


class KubernetesApiError(ValueError):
    """Only a fixed categorical reason may cross the transport boundary."""


class KubernetesCleanupApi:
    def __init__(self, *, server, ca_file, installation_id, token_provider):
        try:
            parsed = urlsplit(server)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.path not in ('', '/')
                    or parsed.query or parsed.fragment or server != server.strip()
                    or any(ord(char) < 33 for char in server)):
                raise ValueError
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}', installation_id):
                raise ValueError
            if not callable(token_provider):
                raise ValueError
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            connection = ClusterConnection(server=server, ca_pem=Path(ca_file).read_text(encoding='ascii'))
            context.load_verify_locations(cadata=connection.ca_pem)
        except (TypeError, ValueError, OSError, ssl.SSLError):
            raise KubernetesApiError('INVALID_EXPLICIT_CLUSTER_CONFIGURATION') from None
        self.installation_id = installation_id
        self._server = connection.server
        self.connection_sha256 = connection_sha256(connection)
        self._token_provider = token_provider
        self._client = httpx.Client(verify=context, trust_env=False, follow_redirects=False,
                                    timeout=httpx.Timeout(5.0), limits=httpx.Limits(max_connections=2))

    def close(self):
        self._client.close()

    def _request(self, method, path, body=None):
        if method not in {'GET', 'DELETE'} or not _PATH.fullmatch(path):
            raise KubernetesApiError('UNSUPPORTED_CLEANUP_ENDPOINT')
        try:
            token = self._token_provider()
            if (not isinstance(token, str) or len(token) > 16384
                    or not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token)):
                raise ValueError
        except Exception:
            raise KubernetesApiError('CLUSTER_CREDENTIAL_UNAVAILABLE') from None
        try:
            deadline = time.monotonic() + 10
            with self._client.stream(method, self._server + path, json=body,
                    headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}) as response:
                if response.status_code not in {200, 202, 404}:
                    raise KubernetesApiError('CLUSTER_REQUEST_REJECTED')
                if response.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                    raise KubernetesApiError('INVALID_CLUSTER_RESPONSE')
                content = bytearray()
                for chunk in response.iter_bytes():
                    if len(content) + len(chunk) > 1024 * 1024 or time.monotonic() > deadline:
                        raise KubernetesApiError('CLUSTER_RESPONSE_LIMIT')
                    content.extend(chunk)
                data = json.loads(content)
                if not isinstance(data, dict):
                    raise KubernetesApiError('INVALID_CLUSTER_RESPONSE')
                if response.status_code == 404:
                    if (method == 'GET' and data.get('apiVersion') == 'v1' and data.get('kind') == 'Status'
                            and data.get('status') == 'Failure'
                            and data.get('reason') == 'NotFound' and data.get('code') == 404):
                        return None
                    raise KubernetesApiError('DELETE_OUTCOME_UNCONFIRMED')
                return data
        except KubernetesApiError:
            raise
        except (httpx.HTTPError, ValueError, UnicodeError, OSError):
            raise KubernetesApiError('CLUSTER_REQUEST_FAILED') from None

    def get(self, path):
        return self._request('GET', path)

    def delete(self, path, resource):
        resource = OwnedResource.model_validate(resource.model_dump())
        data = self._request('DELETE', path, {
            'apiVersion': 'v1', 'kind': 'DeleteOptions',
            'preconditions': {'uid': resource.uid}, 'propagationPolicy': 'Foreground',
        })
        metadata = data.get('metadata')
        details = data.get('details')
        if (data.get('kind') == resource.kind and isinstance(metadata, dict)
                and metadata.get('name') == resource.name and metadata.get('uid') == resource.uid):
            return resource.uid
        if (data.get('kind') == 'Status' and data.get('status') == 'Success'
                and isinstance(details, dict) and details.get('name') == resource.name
                and details.get('uid') == resource.uid):
            return resource.uid
        raise KubernetesApiError('DELETE_ACKNOWLEDGEMENT_IDENTITY_MISMATCH')
