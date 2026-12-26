"""Canonical opaque input envelope; no paths, extraction or executable restore."""
import base64
import hashlib
import json
import re
from dataclasses import dataclass

from .models import validate_plan

MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_SOURCE_BYTES = 8 * 1024 * 1024
SOURCE_KEYS = frozenset({'resource_id', 'version', 'classification', 'intended_use'})
_SHA256 = re.compile(r'[0-9a-f]{64}')


class InputPayloadConflict(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def source_key(source):
    if (not isinstance(source, dict) or set(source) != SOURCE_KEYS or
            any(not isinstance(value, str) or not value or len(value) > 200 or
                value != value.strip() or any(ord(c) < 32 for c in value) for value in source.values())):
        raise InputPayloadConflict('Exact input source identity required.')
    return canonical(source)


def _scope(plan, installation_id):
    if (not isinstance(installation_id, str) or not installation_id or len(installation_id) > 200
            or installation_id != installation_id.strip() or
            any(ord(c) < 32 for c in installation_id)):
        raise InputPayloadConflict('Exact input installation required.')
    return dict(organization_id=plan.attempt.organization_id, attempt_id=plan.attempt.attempt_id,
        installation_id=installation_id, initiator_id=plan.initiator_id, agent_id=plan.agent_id,
        environment_id=plan.environment_id, domain_id=plan.domain_id,
        base_version=plan.base_version, config_revision=plan.config_revision)


def encode_input_payload(plan, installation_id, sources, base):
    """Admission computes this digest before persisting the complete RunnerPlan.

    input_sha256 is intentionally excluded from the envelope to avoid a circular
    hash. The plan hash then binds this checksum, image, lifetime and policy scope.
    Each prompt/task/repository part needs an explicitly tracked source descriptor.
    All parts are opaque untrusted data; no filename or instruction role accepted.
    """
    plan = validate_plan(plan)
    scope = _scope(plan, installation_id)
    if not isinstance(sources, list) or len(sources) > 64:
        raise InputPayloadConflict('Bounded source payloads required.')
    parts, seen, total = [], set(), 0
    for item in sources:
        if not isinstance(item, dict) or set(item) != {'source', 'content'}:
            raise InputPayloadConflict('Source and byte content only.')
        identity = source_key(item['source'])
        content = item['content']
        if identity in seen or type(content) is not bytes or len(content) > MAX_SOURCE_BYTES:
            raise InputPayloadConflict('Unique bounded source byte content required.')
        seen.add(identity)
        total += len(content)
        if total > MAX_INPUT_BYTES:
            raise InputPayloadConflict('Input payload limit exceeded.')
        parts.append(dict(source=json.loads(identity), state_type='opaque-data', trust_level='untrusted',
            size=len(content), sha256=hashlib.sha256(content).hexdigest(),
            content_base64=base64.b64encode(content).decode('ascii')))
    parts.sort(key=lambda item: source_key(item['source']))
    encoded_base = None
    if base is None:
        if plan.base_version != 0:
            raise InputPayloadConflict('Positive base version requires its exact artifact.')
    else:
        if not isinstance(base, dict) or set(base) != {'version', 'snapshot_id', 'manifest', 'content'}:
            raise InputPayloadConflict('Exact base read result required.')
        manifest, content = base['manifest'], base['content']
        if (type(base['version']) is not int or base['version'] != plan.base_version or plan.base_version == 0
                or not isinstance(manifest, dict) or type(content) is not bytes
                or len(content) > MAX_INPUT_BYTES or total + len(content) > MAX_INPUT_BYTES):
            raise InputPayloadConflict('Base input scope or byte limit mismatch.')
        if (hashlib.sha256(canonical(manifest)).hexdigest() != base['snapshot_id'] or
                manifest.get('sha256') != hashlib.sha256(content).hexdigest() or
                type(manifest.get('size')) is not int or manifest['size'] != len(content) or
                manifest.get('state_type') != 'opaque-data' or manifest.get('trust_level') != 'untrusted' or
                (manifest.get('organization_id'), manifest.get('installation_id'), manifest.get('agent_id'),
                 manifest.get('environment_id'), manifest.get('domain_id')) !=
                (plan.attempt.organization_id, installation_id, plan.agent_id, plan.environment_id, plan.domain_id)):
            raise InputPayloadConflict('Base input integrity or authority scope mismatch.')
        encoded_base = dict(version=base['version'], snapshot_id=base['snapshot_id'],
            state_type='opaque-data', trust_level='untrusted', size=len(content),
            sha256=manifest['sha256'], content_base64=base64.b64encode(content).decode('ascii'))
    body = canonical(dict(schema_version=1, scope=scope, sources=parts, base=encoded_base))
    if len(body) > MAX_INPUT_BYTES:
        raise InputPayloadConflict('Encoded input payload limit exceeded.')
    return body


@dataclass(frozen=True)
class InputInventory:
    source_keys: tuple[bytes, ...]
    base_snapshot_id: str | None
    base_sha256: str | None
    base_size: int


def _part_size(part, fields, maximum):
    expected = {'state_type', 'trust_level', 'size', 'sha256', 'content_base64'} | fields
    if (not isinstance(part, dict) or set(part) != expected or part['state_type'] != 'opaque-data'
            or part['trust_level'] != 'untrusted' or type(part['size']) is not int
            or not 0 <= part['size'] <= maximum or not isinstance(part['content_base64'], str)):
        raise InputPayloadConflict('Invalid opaque input part.')
    content = base64.b64decode(part['content_base64'], validate=True)
    if (len(content) != part['size'] or hashlib.sha256(content).hexdigest() != part['sha256']
            or base64.b64encode(content).decode('ascii') != part['content_base64']):
        raise InputPayloadConflict('Input part bytes do not match their canonical digest.')
    return len(content)


def verify_input_payload(plan, installation_id, body):
    """Read back and check the exact planned envelope without returning its contents."""
    plan = validate_plan(plan)
    if (type(body) is not bytes or not 0 < len(body) <= MAX_INPUT_BYTES
            or hashlib.sha256(body).hexdigest() != plan.input_sha256):
        raise InputPayloadConflict('Read-back input checksum does not match the immutable plan.')
    try:
        raw = json.loads(body.decode('utf-8'))
        if (not isinstance(raw, dict) or set(raw) != {'schema_version', 'scope', 'sources', 'base'}
                or type(raw['schema_version']) is not int or raw['schema_version'] != 1
                or canonical(raw['scope']) != canonical(_scope(plan, installation_id)) or canonical(raw) != body):
            raise InputPayloadConflict('Input envelope is outside the exact plan scope or is noncanonical.')
        if not isinstance(raw['sources'], list) or len(raw['sources']) > 64:
            raise InputPayloadConflict('Bounded source inventory required.')
        keys, total = [], 0
        for part in raw['sources']:
            total += _part_size(part, {'source'}, MAX_SOURCE_BYTES)
            keys.append(source_key(part['source']))
        if keys != sorted(set(keys)):
            raise InputPayloadConflict('Source inventory is duplicated or out of canonical order.')
        base = raw['base']
        if base is None:
            if plan.base_version != 0:
                raise InputPayloadConflict('Positive base version requires its exact artifact.')
            return InputInventory(tuple(keys), None, None, 0)
        size = _part_size(base, {'version', 'snapshot_id'}, MAX_INPUT_BYTES)
        if (type(base['version']) is not int or base['version'] != plan.base_version or plan.base_version == 0
                or not isinstance(base['snapshot_id'], str) or not _SHA256.fullmatch(base['snapshot_id'])
                or total + size > MAX_INPUT_BYTES):
            raise InputPayloadConflict('Base identity or payload size does not match the plan.')
        return InputInventory(tuple(keys), base['snapshot_id'], base['sha256'], size)
    except InputPayloadConflict:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise InputPayloadConflict('Invalid canonical input bytes.') from None
