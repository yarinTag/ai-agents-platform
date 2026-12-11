"""Independent installation signatures and fresh Ready input evidence."""
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from poc.tests.test_runner_input_delivery import delivery, make_receiver
from poc.tests.test_runner_prepared_input import payload
from runner.input_delivery import BINDING_HEADER, CompletedInputDelivery, InputDeliveryError, encode_binding, sign_readback
from runner.input_delivery_http import ready_input_router
from runner.kubernetes_prerequisites import RuntimeClassExpectation
from runner.readiness import (READY_CHALLENGE_HEADER, READY_INPUT_PATH, InstallationAcceptance, receiver_key_sha256,
    sign_input_observation, sign_installation, verify_input_observation, verify_installation)


def acceptance(plan, binding, signer, receiver_key, now, *, cluster_connection_sha256='a' * 64):
    return sign_installation(InstallationAcceptance(organization_id=binding.organization_id,
        installation_id=binding.installation_id, profile_sha256=plan.attempt.profile_sha256,
        cluster_connection_sha256=cluster_connection_sha256,
        receiver_connection_sha256='b' * 64, receiver_id=binding.receiver_id,
        receiver_key_sha256=receiver_key_sha256(receiver_key),
        runtime_class=RuntimeClassExpectation(uid='runtime-uid', handler='kata', scheduling_sha256='c' * 64),
        vm_isolation_sha256='d' * 64, admission_fencing_sha256='e' * 64,
        network_enforcement_sha256='f' * 64, bootstrap_input_sha256='0' * 64,
        accepted_at=now - 1, expires_at=now + 60, observation_max_age_seconds=20), signer)


def test_installation_signature_and_independent_keys_are_required(delivery):
    plan, _, binding = delivery
    installer, receiver = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    now = int(time.time())
    signed = acceptance(plan, binding, installer, receiver.public_key(), now)
    assert verify_installation(signed, installer.public_key(), receiver.public_key(), plan,
                               binding.installation_id, now=now) == signed.claims
    with pytest.raises(InputDeliveryError, match='INSTALLATION_OUTSIDE_SCOPE'):
        verify_installation(signed, installer.public_key(), receiver.public_key(), plan, 'another-installation', now=now)
    with pytest.raises(InputDeliveryError, match='INSTALLATION_OUTSIDE_SCOPE'):
        verify_installation(signed, installer.public_key(), receiver.public_key(), plan, binding.installation_id,
                            now=signed.claims.expires_at)
    with pytest.raises(InputDeliveryError, match='INSTALLATION_OUTSIDE_SCOPE'):
        same_key = acceptance(plan, binding, receiver, receiver.public_key(), now)
        verify_installation(same_key, receiver.public_key(), receiver.public_key(), plan, binding.installation_id, now=now)
    tampered = signed.model_copy(update={'claims': signed.claims.model_copy(update={'admission_fencing_sha256': '9' * 64})})
    with pytest.raises(InputDeliveryError, match='SIGNATURE_DENIED'):
        verify_installation(tampered, installer.public_key(), receiver.public_key(), plan, binding.installation_id, now=now)


def test_fresh_input_observation_cannot_be_replayed_to_a_new_challenge(delivery):
    _, _, binding = delivery
    key = Ed25519PrivateKey.generate()
    now = int(time.time())
    delivered = CompletedInputDelivery(binding=binding, readback=sign_readback(binding, 'b' * 64, now, key), dispatched_at=now)
    observed = sign_input_observation(delivered, 'c' * 64, now, key)
    assert verify_input_observation(delivered, observed, key.public_key(), challenge='c' * 64, started_at=now, now=now) == observed
    for challenge, start in (('d' * 64, now), ('c' * 64, now + 1)):
        with pytest.raises(InputDeliveryError, match='OBSERVATION_MISMATCH'):
            verify_input_observation(delivered, observed, key.public_key(), challenge=challenge, started_at=start, now=now + 1)
    with pytest.raises(InputDeliveryError, match='SIGNATURE_DENIED'):
        changed = observed.model_copy(update={'observed_at': now + 1})
        verify_input_observation(delivered, changed, key.public_key(), challenge='c' * 64, started_at=now, now=now + 1)


def test_observation_route_rejects_untrusted_peer_and_bad_challenge(tmp_path, delivery):
    receiver, _, seen, root = make_receiver(tmp_path, delivery)
    _, _, binding = delivery
    app = FastAPI()
    app.include_router(ready_input_router(receiver, lambda _: None, lambda *_: pytest.fail('unexpected capsule read')))
    with TestClient(app) as client:
        headers = {BINDING_HEADER: encode_binding(binding), 'X-Verified-Peer': 'runner'}
        assert client.post(READY_INPUT_PATH, headers={**headers, READY_CHALLENGE_HEADER: 'bad'}).status_code == 400
        assert client.post(READY_INPUT_PATH, headers={**headers, READY_CHALLENGE_HEADER: 'a' * 64}).status_code == 403
    assert not seen and not list(root.iterdir())
