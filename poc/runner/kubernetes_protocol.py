"""Bounded Kubernetes wire contracts; receipts never assert readiness/termination."""
import json
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from governance.sandbox_profile import FrozenContract
from .models import OwnedResource

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_REQUEST_BYTES = 65536


def bind_manifest(manifest, plan, namespace_uid=None):
    """Annotate a fresh plan manifest with the exact dispatch identity."""
    bindings = {'platform.ai/plan-sha256': plan.fingerprint(),
                'platform.ai/profile-sha256': plan.attempt.profile_sha256,
                'platform.ai/deadline-at': str(plan.deadline_at)}
    if namespace_uid is not None:
        bindings['platform.ai/namespace-uid'] = namespace_uid
    manifest['metadata'].setdefault('annotations', {}).update(bindings)
    if manifest['kind'] == 'Job':
        manifest['spec']['template']['metadata'].setdefault('annotations', {}).update(bindings)
    return manifest


class ClusterTransportError(RuntimeError):
    """Sanitized category only; resource is private late-create cleanup evidence."""
    def __init__(self, code, outcome, *, resource=None):
        super().__init__(code + ':' + outcome)
        self.code, self.outcome, self.resource = code, outcome, resource


class ClusterConnection(FrozenContract):
    server: str = Field(min_length=9, max_length=300)
    ca_pem: str = Field(min_length=1, max_length=65536, repr=False)
    io_timeout_seconds: int = Field(default=5, ge=1, le=10)
    response_budget_seconds: int = Field(default=15, ge=1, le=30)

    @field_validator('server')
    @classmethod
    def fixed_https_authority(cls, value):
        if not re.fullmatch(r'https://(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?', value):
            raise ValueError('Explicit root HTTPS cluster authority required.')
        try:
            parsed = urlsplit(value)
            if not parsed.hostname or parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError()
        except ValueError:
            raise ValueError('Valid explicit cluster authority required.') from None
        return value.rstrip('/')


class DeleteAcknowledgement(FrozenContract):
    resource: OwnedResource
    status: Literal['ACKNOWLEDGED', 'ABSENT']
    termination_verified: Literal[False] = False


def decode_object(body):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    def reject_constant(_):
        raise ValueError()
    try:
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError()
        value = json.loads(body.decode('utf-8'), object_pairs_hook=pairs, parse_constant=reject_constant)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise ClusterTransportError('INVALID_CLUSTER_JSON', 'UNKNOWN') from None


def failure_status(body, status):
    return (body.get('apiVersion') == 'v1' and body.get('kind') == 'Status' and
            body.get('status') == 'Failure' and type(body.get('code')) is int and body['code'] == status)


def not_found(body, status):
    return status == 404 and failure_status(body, status) and body.get('reason') == 'NotFound'


def mutation_failure_outcome(body, status):
    """Only explicit, recognized pre-effect API rejections are definite failures.

    Timeouts/throttling and unrecognized client errors retain ambiguity. This
    classifier never authorizes retry or resets an operation's prior effects.
    """
    reasons = {
        400: {'BadRequest'}, 401: {'Unauthorized'}, 403: {'Forbidden'},
        404: {'NotFound'}, 405: {'MethodNotAllowed'}, 406: {'NotAcceptable'},
        409: {'AlreadyExists', 'Conflict'}, 410: {'Gone', 'Expired'},
        413: {'RequestEntityTooLarge'}, 415: {'UnsupportedMediaType'},
        422: {'Invalid'},
    }
    reason = body.get('reason')
    if (failure_status(body, status) and isinstance(reason, str)
            and reason in reasons.get(status, set())):
        return 'REJECTED'
    return 'UNKNOWN'


def resource_receipt(body, manifest):
    """Validate response identity, retaining UIDs even when admission metadata drifted."""
    try:
        metadata, expected = body['metadata'], manifest['metadata']
        if (body.get('kind') != manifest['kind'] or body.get('apiVersion') != manifest['apiVersion'] or
                metadata.get('name') != expected['name'] or
                metadata.get('namespace') != expected.get('namespace')):
            raise ValueError()
        resource = OwnedResource(kind=manifest['kind'], name=expected['name'], uid=metadata['uid'])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ClusterTransportError('CREATE_IDENTITY_MISMATCH', 'UNKNOWN') from None
    for field in ('labels', 'annotations'):
        actual = metadata.get(field, {})
        if actual is None and not expected.get(field):
            actual = {}
        if not isinstance(actual, dict) or any(actual.get(key) != value for key, value in expected.get(field, {}).items()):
            raise ClusterTransportError('CREATE_METADATA_MISMATCH', 'UNKNOWN', resource=resource)
    return resource


def delete_acknowledgement(body, resource, manifest):
    if body.get('kind') == 'Status':
        metadata = body.get('details', {})
        valid = body.get('apiVersion') == 'v1' and body.get('status') == 'Success'
    else:
        metadata = body.get('metadata', {})
        valid = (body.get('kind') == resource.kind and body.get('apiVersion') == manifest['apiVersion'] and
                 isinstance(metadata, dict) and metadata.get('name') == resource.name and
                 metadata.get('namespace') == manifest['metadata'].get('namespace'))
    if (not valid or not isinstance(metadata, dict) or metadata.get('uid') != resource.uid or
            metadata.get('name', resource.name) != resource.name):
        raise ClusterTransportError('DELETE_UID_NOT_ACKNOWLEDGED', 'UNKNOWN')
    return DeleteAcknowledgement(resource=resource, status='ACKNOWLEDGED')
