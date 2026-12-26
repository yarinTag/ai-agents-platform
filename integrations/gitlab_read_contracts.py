"""Inactive fixed-origin GitLab read contracts; no connector registration."""
import json
import re
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from governance.sandbox_profile import FrozenContract
from runner.models import Identifier

MAX_JSON_BYTES = 1024 * 1024


class GitLabReadError(RuntimeError):
    """Categorical diagnostics only, never provider URLs/bodies or credentials."""


class GitLabConnection(FrozenContract):
    server: str = Field(min_length=9, max_length=300)
    ca_pem: str = Field(min_length=1, max_length=65536, repr=False)
    io_timeout_seconds: int = Field(default=5, ge=1, le=10)
    response_budget_seconds: int = Field(default=15, ge=1, le=30)

    @field_validator('server')
    @classmethod
    def explicit_https_root(cls, value):
        if not re.fullmatch(r'https://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?', value):
            raise ValueError('Explicit root HTTPS GitLab authority required.')
        try:
            parsed = urlsplit(value)
            if not parsed.hostname or parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError()
        except ValueError:
            raise ValueError('Valid GitLab HTTPS authority required.') from None
        return value.rstrip('/')


class GitLabReadScope(FrozenContract):
    organization_id: Identifier
    attempt_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    connector_id: Identifier
    project_id: int = Field(ge=1, le=9223372036854775807)
    plan_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    origin: str
    ca_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')

    @field_validator('origin')
    @classmethod
    def fixed_origin(cls, value):
        return GitLabConnection.explicit_https_root(value)


def validate_ref(value):
    # Closed first profile, intentionally narrower than all Git ref spellings.
    if (not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', value)
            or '..' in value or '//' in value or value.endswith(('/', '.'))
            or any(part.startswith('.') or part.endswith('.lock') for part in value.split('/'))):
        raise GitLabReadError('INVALID_GITLAB_REF')
    return value


def decode_json(body, *, allow_list=False):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    def constant(_):
        raise ValueError()
    try:
        if len(body) > MAX_JSON_BYTES:
            raise ValueError()
        result = json.loads(body.decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
        if not isinstance(result, dict) and not (allow_list and isinstance(result, list)):
            raise ValueError()
        return result
    except (ValueError, UnicodeError, RecursionError):
        raise GitLabReadError('INVALID_GITLAB_JSON') from None


def project_projection(body, project_id):
    path = body.get('path_with_namespace')
    if (type(body.get('id')) is not int or body['id'] != project_id or not isinstance(path, str)
            or len(path) > 512 or not re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', path)
            or any(part in {'.', '..'} for part in path.split('/'))):
        raise GitLabReadError('GITLAB_PROJECT_IDENTITY_MISMATCH')
    branch = body.get('default_branch')
    if branch is not None:
        validate_ref(branch)
    return dict(project_id=project_id, path_with_namespace=path, default_branch=branch)


def commit_projection(body, requested_ref):
    commit = body.get('id')
    if (not isinstance(commit, str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit)
            or re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', requested_ref) and commit != requested_ref):
        raise GitLabReadError('GITLAB_COMMIT_IDENTITY_MISMATCH')
    return dict(requested_ref=requested_ref, commit_sha=commit)
