"""Canonical opaque input envelope; no paths, extraction or executable restore."""
import base64
import hashlib
import json

from .models import validate_plan

MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_SOURCE_BYTES = 8 * 1024 * 1024
SOURCE_KEYS = frozenset({'resource_id', 'version', 'classification', 'intended_use'})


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


def encode_input_payload(plan, installation_id, sources, base):
    """Admission computes this digest before persisting the complete RunnerPlan.

    input_sha256 is intentionally excluded from the envelope to avoid a circular
    hash. The plan hash then binds this checksum, image, lifetime and policy scope.
    Each prompt/task/repository part needs an explicitly tracked source descriptor.
    All parts are opaque untrusted data; no filename or instruction role accepted.
    """
    plan = validate_plan(plan)
    if (not isinstance(installation_id, str) or not installation_id or len(installation_id) > 200
            or installation_id != installation_id.strip() or
            any(ord(c) < 32 for c in installation_id)):
        raise InputPayloadConflict('Exact input installation required.')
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
    scope = dict(organization_id=plan.attempt.organization_id, attempt_id=plan.attempt.attempt_id,
        installation_id=installation_id, initiator_id=plan.initiator_id, agent_id=plan.agent_id,
        environment_id=plan.environment_id, domain_id=plan.domain_id,
        base_version=plan.base_version, config_revision=plan.config_revision)
    body = canonical(dict(schema_version=1, scope=scope, sources=parts, base=encoded_base))
    if len(body) > MAX_INPUT_BYTES:
        raise InputPayloadConflict('Encoded input payload limit exceeded.')
    return body
