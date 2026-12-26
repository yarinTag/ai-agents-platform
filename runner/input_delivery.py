"""Exact opaque input-delivery identities and signed destination read-back."""
import hashlib
import base64
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from .input_payload import MAX_INPUT_BYTES, canonical, verify_input_payload
from .models import Identifier, validate_plan

Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
DELIVERY_PATH = '/internal/runner/input/v1'
BINDING_HEADER = 'X-Runner-Input-Binding'
MAX_BINDING_HEADER = 8192
MAX_RECEIPT_BYTES = 2048


class InputDeliveryError(ValueError):
    """Public-safe category with no payload, key, URL or filesystem details."""


class InputDeliveryBinding(FrozenContract):
    schema_version: Literal[1] = 1
    organization_id: str = Field(min_length=1, max_length=200)
    installation_id: Identifier
    receiver_id: Identifier
    attempt_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    namespace_uid: Identifier
    owner_epoch: int = Field(ge=1, lt=2**63)
    recovery_epoch: int = Field(ge=1, lt=2**63)
    operation_sha256: Digest
    plan_sha256: Digest
    input_sha256: Digest
    size: int = Field(ge=1, le=MAX_INPUT_BYTES)
    deadline_at: int = Field(ge=1, lt=2**63)

    def fingerprint(self):
        return hashlib.sha256(canonical(self.model_dump())).hexdigest()


class InputDeliveryReceipt(FrozenContract):
    schema_version: Literal[1] = 1
    kind: Literal['runner-input-readback'] = 'runner-input-readback'
    delivery_sha256: Digest
    capsule_sha256: Digest
    verified_at: int = Field(ge=1, lt=2**63)
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')

    def message(self):
        return b'platform-runner-input-readback/v1\x00' + canonical(self.model_dump(exclude={'signature'}))


class CompletedInputDelivery(FrozenContract):
    """Private persisted data needed to reopen the exact encrypted capsule."""

    binding: InputDeliveryBinding
    readback: InputDeliveryReceipt
    dispatched_at: int = Field(ge=1, lt=2**63)


class InputCapsuleRetirement(FrozenContract):
    kind: Literal['runner-input-retirement'] = 'runner-input-retirement'
    delivery_sha256: Digest
    capsule_sha256: Digest
    attempt_revision: int = Field(ge=1, lt=2**63)
    retired_at: int = Field(ge=1, lt=2**63)
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')

    def message(self):
        return b'platform-runner-input-retirement/v1\x00' + canonical(self.model_dump(exclude={'signature'}))

    def verify(self, public_key, delivery, revision, *, now):
        proof = InputCapsuleRetirement.model_validate(self.model_dump())
        if (not isinstance(public_key, Ed25519PublicKey) or type(revision) is not int or type(now) is not int
                or (proof.delivery_sha256, proof.capsule_sha256, proof.attempt_revision) != (
                    delivery.binding.fingerprint(), delivery.readback.capsule_sha256, revision)
                or not delivery.readback.verified_at <= proof.retired_at <= now):
            raise InputDeliveryError('INPUT_CAPSULE_RETIREMENT_SCOPE_DENIED')
        try:
            public_key.verify(bytes.fromhex(proof.signature), proof.message())
        except InvalidSignature:
            raise InputDeliveryError('INPUT_CAPSULE_RETIREMENT_SIGNATURE_DENIED') from None
        return proof


def check_delivery(binding, plan, payload):
    plan = validate_plan(plan)
    if (binding.organization_id, binding.attempt_id, binding.plan_sha256, binding.input_sha256, binding.deadline_at) != (
            plan.attempt.organization_id, plan.attempt.attempt_id, plan.fingerprint(), plan.input_sha256,
            plan.deadline_at):
        raise InputDeliveryError('INPUT_DELIVERY_PLAN_MISMATCH')
    if type(payload) is not bytes or len(payload) != binding.size:
        raise InputDeliveryError('INPUT_DELIVERY_BYTE_COUNT_MISMATCH')
    return verify_input_payload(plan, binding.installation_id, payload)


def encode_binding(binding):
    binding = InputDeliveryBinding.model_validate(binding.model_dump())
    return base64.b64encode(canonical(binding.model_dump())).decode('ascii')


def decode_binding(header):
    if not isinstance(header, str) or not 0 < len(header) <= MAX_BINDING_HEADER:
        raise InputDeliveryError('INPUT_DELIVERY_BINDING_INVALID')
    try:
        raw = base64.b64decode(header, validate=True)
        binding = InputDeliveryBinding.model_validate_json(raw)
        if encode_binding(binding) != header:
            raise ValueError()
        return binding
    except ValueError:
        raise InputDeliveryError('INPUT_DELIVERY_BINDING_INVALID') from None


def sign_readback(binding, capsule_sha256, verified_at, signing_key):
    if not isinstance(signing_key, Ed25519PrivateKey):
        raise TypeError('Destination signing key must be an Ed25519 private key.')
    binding = InputDeliveryBinding.model_validate(binding.model_dump())
    draft = InputDeliveryReceipt(delivery_sha256=binding.fingerprint(), capsule_sha256=capsule_sha256,
                                 verified_at=verified_at, signature='0' * 128)
    return draft.model_copy(update={'signature': signing_key.sign(draft.message()).hex()})


def verify_readback(binding, receipt, public_key, *, now, not_before):
    binding = InputDeliveryBinding.model_validate(binding.model_dump())
    receipt = InputDeliveryReceipt.model_validate(receipt.model_dump())
    if (not isinstance(public_key, Ed25519PublicKey) or type(now) is not int or type(not_before) is not int
            or not 0 < not_before <= receipt.verified_at <= now < binding.deadline_at
            or receipt.delivery_sha256 != binding.fingerprint()):
        raise InputDeliveryError('INPUT_DELIVERY_RECEIPT_MISMATCH')
    try:
        public_key.verify(bytes.fromhex(receipt.signature), receipt.message())
    except InvalidSignature:
        raise InputDeliveryError('INPUT_DELIVERY_SIGNATURE_DENIED') from None
    return receipt
