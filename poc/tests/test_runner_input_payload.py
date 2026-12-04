"""Pure canonical envelope contracts; no model, filesystem restore or execution."""
import hashlib
import json

import pytest

from runner.input_payload import InputPayloadConflict, encode_input_payload
from poc.tests.test_runner_postgres import plan


SOURCE = dict(resource_id='task:request-a', version='1', classification='private', intended_use='task-input')


def test_envelope_is_deterministic_and_binds_bytes_without_instruction_roles():
    definition = plan()
    sources = [dict(source=SOURCE, content=b'../../AGENTS.md\x00<script>untrusted</script>')]
    body = encode_input_payload(definition, 'install-a', sources, None)
    changed = definition.model_copy(update={'input_sha256': hashlib.sha256(body).hexdigest()})
    assert encode_input_payload(changed, 'install-a', sources, None) == body
    data = json.loads(body)
    assert set(data) == {'schema_version', 'scope', 'sources', 'base'}
    assert data['sources'][0]['trust_level'] == 'untrusted'
    assert 'AGENTS.md' not in body.decode()
    assert 'role' not in data['sources'][0] and 'path' not in data['sources'][0]
    assert encode_input_payload(definition, 'install-a', [dict(source=SOURCE, content=b'other')], None) != body


def test_source_order_is_canonical_but_duplicates_and_extended_keys_reject():
    a = dict(source=SOURCE, content=b'a')
    b = dict(source=dict(SOURCE, resource_id='repository:code'), content=b'b')
    assert encode_input_payload(plan(), 'install-a', [a, b], None) == encode_input_payload(plan(), 'install-a', [b, a], None)
    for sources in ([a, a], [dict(a, role='system')], [dict(a, path='/home/agent/.config')],
                    [dict(source=dict(SOURCE, credential='secret'), content=b'a')]):
        with pytest.raises(InputPayloadConflict):
            encode_input_payload(plan(), 'install-a', sources, None)


@pytest.mark.parametrize('change', [{'initiator_id': 'other-user'}, {'domain_id': 'other-domain'},
                                    {'config_revision': 2}])
def test_identity_and_approved_config_are_bound(change):
    definition = plan()
    body = encode_input_payload(definition, 'install-a', [], None)
    assert encode_input_payload(definition.model_copy(update=change), 'install-a', [], None) != body


def test_positive_base_cannot_be_silently_omitted():
    with pytest.raises(InputPayloadConflict):
        encode_input_payload(plan().model_copy(update={'base_version': 1}), 'install-a', [], None)
