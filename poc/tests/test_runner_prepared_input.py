"""Real temporary-file read-back and canonical sealed input contracts."""
import hashlib
import json

import pytest

from poc.tests.test_runner_input_payload import SOURCE
from poc.tests.test_runner_postgres import plan
from runner.input_payload import InputPayloadConflict, canonical, encode_input_payload, source_key, verify_input_payload
from runner.prepared_input import PreparedInputError, PreparedRunnerInput

INSTALLATION = 'install-a'


def bound(definition, body):
    return definition.model_copy(update={'input_sha256': hashlib.sha256(body).hexdigest()})


@pytest.fixture
def payload():
    definition = plan()
    body = encode_input_payload(definition, INSTALLATION, [dict(source=SOURCE, content=b'private input')], None)
    return bound(definition, body), body


def test_disposable_copy_reads_actual_encrypted_bytes_and_rechecks_current_authority(tmp_path, payload):
    definition, body = payload
    checks, allowed = [], True

    def current(inventory):
        checks.append(inventory.source_keys)
        return allowed

    with PreparedRunnerInput(definition, INSTALLATION, body, tmp_path, current) as copy:
        readback = copy.verify()
        assert readback.plan_sha256 == definition.fingerprint()
        assert readback.input_sha256 == definition.input_sha256
        assert readback.size == len(body)
        assert checks == [(source_key(SOURCE),)] * 4
        copy._file.seek(0)
        assert body not in copy._file.read()
        allowed = False
        with pytest.raises(PreparedInputError, match='CURRENT_STAGED_INPUT_AUTHORITY_DENIED'):
            copy.verify()
    assert not list(tmp_path.iterdir())
    with pytest.raises(PreparedInputError, match='INPUT_STAGE_CLOSED'):
        copy.verify()


def test_readback_detects_changes_even_when_ciphertext_size_is_unchanged(tmp_path, payload):
    definition, body = payload
    with PreparedRunnerInput(definition, INSTALLATION, body, tmp_path, lambda _: True) as copy:
        copy._file.seek(13)
        original = copy._file.read(1)
        copy._file.seek(13)
        copy._file.write(bytes([original[0] ^ 1]))
        copy._file.flush()
        with pytest.raises(PreparedInputError, match='INPUT_STAGE_READBACK_FAILED'):
            copy.verify()


def test_setup_revocation_after_file_creation_cleans_up(tmp_path, payload):
    definition, body = payload
    verdicts = iter((True, False))
    with pytest.raises(PreparedInputError, match='CURRENT_STAGED_INPUT_AUTHORITY_DENIED'):
        PreparedRunnerInput(definition, INSTALLATION, body, tmp_path, lambda _: next(verdicts))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('change', ['bad-bytes', 'wrong-role', 'duplicate-source', 'noncanonical', 'wrong-installation',
                                    'duplicate-field', 'boolean-revision', 'missing-base'])
def test_matching_outer_hash_cannot_override_the_envelope_contract(payload, change):
    definition, encoded = payload
    body = json.loads(encoded)
    if change == 'bad-bytes':
        body['sources'][0]['content_base64'] = 'YQ=='
    if change == 'wrong-role':
        body['sources'][0]['role'] = 'system'
    if change == 'duplicate-source':
        body['sources'].append(body['sources'][0].copy())
    if change == 'wrong-installation':
        body['scope']['installation_id'] = 'install-b'
    if change == 'boolean-revision':
        body['scope']['config_revision'] = True
    if change == 'missing-base':
        definition = definition.model_copy(update={'base_version': 1})
        body['scope']['base_version'] = 1
    raw = canonical(body)
    if change == 'noncanonical':
        raw += b'\n'
    if change == 'duplicate-field':
        raw = b'{"schema_version":1,' + raw[1:]
    with pytest.raises(InputPayloadConflict):
        verify_input_payload(bound(definition, raw), INSTALLATION, raw)
