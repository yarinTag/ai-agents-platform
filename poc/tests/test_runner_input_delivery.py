"""Signed delivery contracts and private endpoint behavior without cluster activation."""
import hashlib
import os
import time
from contextlib import contextmanager

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from poc.tests.test_runner_prepared_input import payload, INSTALLATION
from runner.input_delivery import (BINDING_HEADER, DELIVERY_PATH, CompletedInputDelivery, InputDeliveryBinding,
    InputDeliveryError, InputDeliveryReceipt, decode_binding, encode_binding, sign_readback, verify_readback)
from runner.input_delivery_http import input_delivery_router
from runner.input_receiver import InputCapsuleBlobs, RunnerInputReceiver


@pytest.fixture
def delivery(payload):
    plan, body = payload
    binding = InputDeliveryBinding(organization_id=plan.attempt.organization_id, installation_id=INSTALLATION,
        receiver_id='isolated-receiver', attempt_id=plan.attempt.attempt_id, namespace_uid='namespace-uid',
        owner_epoch=1, recovery_epoch=1, operation_sha256='a' * 64, plan_sha256=plan.fingerprint(),
        input_sha256=plan.input_sha256, size=len(body), deadline_at=plan.deadline_at)
    return plan, body, binding


def test_receipt_rejects_modified_storage_pointer_receiver_and_epoch(delivery):
    _, _, binding = delivery
    signing = Ed25519PrivateKey.generate()
    now = int(time.time())
    receipt = sign_readback(binding, 'b' * 64, now, signing)
    assert decode_binding(encode_binding(binding)) == binding
    assert verify_readback(binding, receipt, signing.public_key(), now=now, not_before=now) == receipt
    for change in ({'receiver_id': 'other'}, {'owner_epoch': 2}, {'recovery_epoch': 2}, {'namespace_uid': 'replaced'},
                   {'plan_sha256': 'c' * 64}, {'operation_sha256': 'd' * 64}):
        with pytest.raises(InputDeliveryError, match='RECEIPT_MISMATCH'):
            verify_readback(binding.model_copy(update=change), receipt, signing.public_key(), now=now, not_before=now)
    with pytest.raises(InputDeliveryError, match='SIGNATURE_DENIED'):
        verify_readback(binding, receipt.model_copy(update={'capsule_sha256': 'e' * 64}), signing.public_key(),
                        now=now, not_before=now)
    with pytest.raises(InputDeliveryError, match='SIGNATURE_DENIED'):
        verify_readback(binding, receipt, Ed25519PrivateKey.generate().public_key(), now=now, not_before=now)
    with pytest.raises(InputDeliveryError, match='RECEIPT_MISMATCH'):
        verify_readback(binding, receipt, signing.public_key(), now=now + 1, not_before=now + 1)


def make_receiver(tmp_path, delivery):
    plan, body, binding = delivery
    signing = Ed25519PrivateKey.generate()
    root = tmp_path / 'capsules'
    root.mkdir(mode=0o700)
    seen = []

    def resolve(peer, observed, inventory):
        if peer != 'approved-mtls-peer' or observed != binding:
            raise PermissionError('fixture internals must remain private')
        seen.append(inventory)
        return plan

    receiver = RunnerInputReceiver(binding.receiver_id, InputCapsuleBlobs(root), bytes(64), signing, resolve)
    return receiver, signing.public_key(), seen, root


def headers(binding):
    return {BINDING_HEADER: encode_binding(binding), 'Content-Type': 'application/octet-stream'}


def test_private_router_rejects_spoofed_peer_and_bad_payload_before_storage(tmp_path, delivery):
    _, body, binding = delivery
    receiver, _, seen, root = make_receiver(tmp_path, delivery)
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda _: None))
    with TestClient(app) as client:
        response = client.post(DELIVERY_PATH, content=body,
                               headers={**headers(binding), 'X-Verified-Peer': 'approved-mtls-peer'})
    assert response.status_code == 403 and not seen and not list(root.iterdir())
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda _: 'approved-mtls-peer'))
    with TestClient(app) as client:
        assert client.post(DELIVERY_PATH, content=body[:-1], headers=headers(binding)).status_code == 400
        changed = body[:-1] + b'x'
        response = client.post(DELIVERY_PATH, content=changed, headers=headers(binding))
        assert response.status_code == 409 and changed not in response.content
        wrong = binding.model_copy(update={'owner_epoch': 2})
        assert client.post(DELIVERY_PATH, content=body, headers=headers(wrong)).status_code == 403
    assert not list(root.iterdir())


@pytest.mark.skipif(os.name != 'posix', reason='durable capsule storage uses POSIX descriptor-relative I/O')
def test_destination_real_storage_readback_and_same_binding_retransmission(tmp_path, delivery):
    _, body, binding = delivery
    receiver, public_key, seen, root = make_receiver(tmp_path, delivery)
    app = FastAPI()
    app.include_router(input_delivery_router(receiver, lambda _: 'approved-mtls-peer'))
    with TestClient(app) as client:
        first = client.post(DELIVERY_PATH, content=body, headers=headers(binding))
        second = client.post(DELIVERY_PATH, content=body, headers=headers(binding))
    assert first.status_code == second.status_code == 201
    proof = InputDeliveryReceipt.model_validate_json(first.content)
    assert proof.capsule_sha256 == second.json()['capsule_sha256']
    verify_readback(binding, proof, public_key, now=int(time.time()), not_before=proof.verified_at)
    stored, = root.rglob(proof.capsule_sha256)
    encrypted = stored.read_bytes()
    assert body not in encrypted and hashlib.sha256(encrypted).hexdigest() == proof.capsule_sha256
    assert sum(inventory is not None for inventory in seen) == 4


@pytest.mark.skipif(os.name != 'posix', reason='durable capsule storage uses POSIX descriptor-relative I/O')
def test_retirement_fences_retransmission_after_receiver_restarts(tmp_path, delivery):
    _, body, binding = delivery
    receiver, public_key, _, root = make_receiver(tmp_path, delivery)
    started = int(time.time())
    receipt = receiver.receive('approved-mtls-peer', binding, body)
    completed = CompletedInputDelivery(binding=binding, readback=receipt, dispatched_at=started)
    stored, = root.rglob(receipt.capsule_sha256)
    encrypted = stored.read_bytes()

    @contextmanager
    def resolve(peer, organization_id, attempt_id, revision):
        if (peer, organization_id, attempt_id, revision) != (
                'cleanup-monitor', binding.organization_id, binding.attempt_id, 8):
            raise PermissionError('Cleanup denied.')
        yield completed

    scope = (binding.organization_id, binding.attempt_id, 8)
    with pytest.raises(PermissionError, match='Cleanup denied'):
        receiver.retire('approved-mtls-peer', *scope, resolve=resolve)
    assert stored.read_bytes() == encrypted
    proof = receiver.retire('cleanup-monitor', *scope, resolve=resolve)
    assert proof.verify(public_key, completed, 8, now=int(time.time())) == proof
    with pytest.raises(InputDeliveryError, match='SCOPE_DENIED'):
        proof.verify(public_key, completed, 9, now=int(time.time()))
    tampered = proof.model_copy(update={'signature': '1' * 128})
    with pytest.raises(InputDeliveryError, match='SIGNATURE_DENIED'):
        tampered.verify(public_key, completed, 8, now=int(time.time()))
    assert not stored.exists()
    restarted = InputCapsuleBlobs(root)
    restarted.retire(binding, receipt.capsule_sha256)
    with pytest.raises(InputDeliveryError, match='CAPSULE_RETIRED'):
        restarted.put_capsule(binding, encrypted)
    with pytest.raises(InputDeliveryError, match='CAPSULE_RETIRED'):
        restarted.put_capsule(binding, b'different ciphertext for the same delivery')
    assert not stored.exists()
    other = binding.model_copy(update={'organization_id': 'other-tenant'})
    assert restarted.put_capsule(other, encrypted) == receipt.capsule_sha256
