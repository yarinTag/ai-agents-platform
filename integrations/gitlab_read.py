"""Exact-project GitLab transport and attempt-scoped reader."""
import hashlib
import re
import secrets
import ssl
import time
from urllib.parse import quote

import httpx

from runner.models import validate_plan
from .gitlab_read_contracts import (
    GitLabConnection, GitLabReadError, GitLabReadScope, MAX_JSON_BYTES,
    commit_projection, decode_json, project_projection, validate_ref,
)


class GitLabProjectTransport:
    """Read fixed project endpoints with an explicit host authorization hook."""
    def __init__(self, connection, project_id, token_provider):
        self.connection = GitLabConnection.model_validate(connection.model_dump())
        if not callable(token_provider) or type(project_id) is not int or not 0 < project_id < 2**63:
            raise TypeError('Explicit project ID and host credentials required.')
        self.token_provider, self.project_id = token_provider, project_id
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.verify_mode = ssl.CERT_REQUIRED
            context.check_hostname = True
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_verify_locations(cadata=self.connection.ca_pem)
        except (ssl.SSLError, ValueError):
            raise GitLabReadError('INVALID_GITLAB_CA') from None
        transport = httpx.HTTPTransport(verify=context, trust_env=False, retries=0,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=1))
        self.client = httpx.Client(base_url=self.connection.server, transport=transport,
            follow_redirects=False, trust_env=False, timeout=self.connection.io_timeout_seconds)

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _authorize(self, operation, subject):
        raise GitLabReadError('CURRENT_GITLAB_AUTHORITY_DENIED')

    def _tree_page(self, body, headers, page):
        from .gitlab_snapshot_contracts import decode_tree_page
        return decode_tree_page(body, headers, page)

    def _token(self):
        try:
            token = self.token_provider()
            if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~-]{1,4096}', token):
                raise ValueError()
            return token
        except Exception:
            raise GitLabReadError('GITLAB_CREDENTIAL_UNAVAILABLE') from None

    def _read(self, operation, subject):
        # Callers select semantic operations, never arbitrary HTTP URLs/paths.
        if operation == 'project_metadata' and subject == str(self.project_id):
            path = f'/api/v4/projects/{self.project_id}'
        elif operation == 'resolve_ref':
            path = f'/api/v4/projects/{self.project_id}/repository/commits/{quote(validate_ref(subject), safe="")}'
        elif operation == 'repository_tree' and isinstance(subject, str) and re.fullmatch(
                r'(?:[0-9a-f]{40}|[0-9a-f]{64}):(?:[1-9]|1[0-9]|20)', subject):
            commit, page = subject.split(':')
            path = (f'/api/v4/projects/{self.project_id}/repository/tree'
                    f'?ref={commit}&recursive=true&per_page=100&page={page}')
        elif operation == 'read_blob' and isinstance(subject, str) and re.fullmatch(
                r'(?:[0-9a-f]{40}|[0-9a-f]{64}):(?:[0-9a-f]{40}|[0-9a-f]{64})', subject):
            _, oid = subject.split(':')
            path = f'/api/v4/projects/{self.project_id}/repository/blobs/{oid}/raw'
        else:
            raise GitLabReadError('GITLAB_READ_OUTSIDE_SCOPE')
        self._authorize(operation, subject)
        token = self._token()
        self._authorize(operation, subject)
        deadline = time.monotonic() + self.connection.response_budget_seconds
        limit = MAX_JSON_BYTES
        if operation == 'read_blob':
            from .gitlab_snapshot_contracts import MAX_BLOB_BYTES
            limit = MAX_BLOB_BYTES
        try:
            with self.client.stream('GET', path, headers={'PRIVATE-TOKEN': token,
                    'Accept': 'application/octet-stream' if operation == 'read_blob' else 'application/json',
                    'Accept-Encoding': 'identity', 'Cookie': ''}) as response:
                if response.status_code != 200:
                    raise GitLabReadError('GITLAB_READ_UNAVAILABLE')
                if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise GitLabReadError('COMPRESSED_GITLAB_RESPONSE')
                length = response.headers.get('content-length')
                if length is not None and (not length.isdecimal() or int(length) > limit):
                    raise GitLabReadError('GITLAB_RESPONSE_LIMIT')
                chunks, size = [], 0
                for chunk in response.iter_raw():
                    size += len(chunk)
                    if size > limit or time.monotonic() >= deadline:
                        raise GitLabReadError('GITLAB_RESPONSE_LIMIT')
                    chunks.append(chunk)
                if time.monotonic() >= deadline:
                    raise GitLabReadError('GITLAB_RESPONSE_LIMIT')
                raw = b''.join(chunks)
                body = raw if operation == 'read_blob' else decode_json(raw, allow_list=operation == 'repository_tree')
                if operation == 'repository_tree':
                    body = self._tree_page(body, response.headers, int(page))
        except GitLabReadError:
            raise
        except Exception:
            raise GitLabReadError('GITLAB_READ_FAILED') from None
        self._authorize(operation, subject)
        if not secrets.compare_digest(token, self._token()):
            raise GitLabReadError('GITLAB_CREDENTIAL_CHANGED')
        self._authorize(operation, subject)
        return body

    def project(self):
        return project_projection(self._read('project_metadata', str(self.project_id)), self.project_id)

    def _resolve(self, ref):
        ref = validate_ref(ref)
        return commit_projection(self._read('resolve_ref', ref), ref)


class GitLabReadClient(GitLabProjectTransport):
    """Bind reads to an immutable runner plan and current attempt authority."""
    def __init__(self, plan, connection, connector_id, project_id, token_provider, current):
        self.plan = validate_plan(plan)
        if not callable(current):
            raise TypeError('Explicit current policy required.')
        self.current = current
        verified = GitLabConnection.model_validate(connection.model_dump())
        self.scope = GitLabReadScope(organization_id=self.plan.attempt.organization_id,
            attempt_id=self.plan.attempt.attempt_id, connector_id=connector_id, project_id=project_id,
            plan_sha256=self.plan.fingerprint(), origin=verified.server,
            ca_sha256=hashlib.sha256(verified.ca_pem.encode()).hexdigest())
        self._scope_json = self.scope.model_dump_json()
        super().__init__(verified, project_id, token_provider)

    def _authorize(self, operation, subject):
        try:
            scope = GitLabReadScope.model_validate(self.scope.model_dump())
            if (scope.model_dump_json() != self._scope_json or self.project_id != scope.project_id
                    or validate_plan(self.plan).fingerprint() != scope.plan_sha256
                    or not self.plan.requested_at <= int(time.time()) < self.plan.deadline_at
                    or self.current(scope, operation, subject) is not True
                    or not self.plan.requested_at <= int(time.time()) < self.plan.deadline_at):
                raise ValueError()
        except Exception:
            raise GitLabReadError('CURRENT_GITLAB_AUTHORITY_DENIED') from None

    def resolve_ref(self, ref):
        return dict(project_id=self.scope.project_id, connector_id=self.scope.connector_id,
                    origin=self.scope.origin, **self._resolve(ref))

    def snapshot(self, ref):
        from .gitlab_snapshot import read_snapshot
        return read_snapshot(self, ref)
