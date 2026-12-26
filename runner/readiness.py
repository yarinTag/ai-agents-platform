"""Independent installation approval and fresh pre-Job input observations."""
import hashlib
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from .input_delivery import CompletedInputDelivery, Digest, InputDeliveryError
from .input_payload import canonical
from .kubernetes_prerequisites import RuntimeClassExpectation
from .models import Identifier, OwnedResource

READY_INPUT_PATH = '/internal/runner/input/v1/observe'
READY_CHALLENGE_HEADER = 'X-Runner-Input-Challenge'


class InstallationAcceptance(FrozenContract):
    """A signed inventory of independently accepted deployment evidence."""

    organization_id: str = Field(min_length=1, max_length=200)
    installation_id: Identifier
    profile_sha256: Digest
    cluster_connection_sha256: Digest
    receiver_connection_sha256: Digest
    receiver_id: Identifier
    receiver_key_sha256: Digest
    runtime_class: RuntimeClassExpectation
    vm_isolation_sha256: Digest
    admission_fencing_sha256: Digest
    network_enforcement_sha256: Digest
    bootstrap_input_sha256: Digest
    accepted_at: int = Field(ge=1, lt=2**63)
    expires_at: int = Field(ge=1, lt=2**63)
    observation_max_age_seconds: int = Field(ge=1, le=300)


class SignedInstallationAcceptance(FrozenContract):
    claims: InstallationAcceptance
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')


class ReadyInputObservation(FrozenContract):
    kind: Literal['runner-ready-input-observation'] = 'runner-ready-input-observation'
    delivery_sha256: Digest
    capsule_sha256: Digest
    challenge: Digest
    observed_at: int = Field(ge=1, lt=2**63)
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')


class ReadyEvidence(FrozenContract):
    plan_sha256: Digest
    owner_epoch: int = Field(ge=1, lt=2**63)
    recovery_epoch: int = Field(ge=1, lt=2**63)
    resources: tuple[OwnedResource, ...]
    installation: SignedInstallationAcceptance
    input_observation: ReadyInputObservation
    prepared_revision: int = Field(ge=1, lt=2**63)
    preparation_started_at: int = Field(ge=1, lt=2**63)
    expires_at: int = Field(ge=1, lt=2**63)


def connection_sha256(connection):
    identity = {'server': connection.server, 'ca_sha256': hashlib.sha256(connection.ca_pem.encode()).hexdigest()}
    return hashlib.sha256(canonical(identity)).hexdigest()


def _sign(key, tag, payload):
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError('Explicit Ed25519 signer required.')
    return key.sign(tag + b'\x00' + canonical(payload)).hex()


def _verify(key, tag, payload, signature):
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError('Explicit pinned Ed25519 verification key required.')
    try:
        key.verify(bytes.fromhex(signature), tag + b'\x00' + canonical(payload))
    except InvalidSignature:
        raise InputDeliveryError('READY_EVIDENCE_SIGNATURE_DENIED') from None


def sign_installation(claims, key):
    claims = InstallationAcceptance.model_validate(claims.model_dump())
    return SignedInstallationAcceptance(claims=claims, signature=_sign(
        key, b'platform-runner-installation/v1', claims.model_dump()))


def receiver_key_sha256(key):
    return hashlib.sha256(key.public_bytes_raw()).hexdigest()


def verify_installation(approval, key, receiver_key, plan, installation_id, *, now):
    approval = SignedInstallationAcceptance.model_validate(approval.model_dump())
    claims = approval.claims
    if (not isinstance(receiver_key, Ed25519PublicKey) or not isinstance(key, Ed25519PublicKey)
            or key.public_bytes_raw() == receiver_key.public_bytes_raw()
            or not claims.accepted_at <= now < claims.expires_at
            or (claims.organization_id, claims.installation_id, claims.profile_sha256, claims.receiver_key_sha256) != (
                plan.attempt.organization_id, installation_id, plan.attempt.profile_sha256, receiver_key_sha256(receiver_key))):
        raise InputDeliveryError('READY_INSTALLATION_OUTSIDE_SCOPE')
    _verify(key, b'platform-runner-installation/v1', claims.model_dump(), approval.signature)
    return claims


def sign_input_observation(delivery, challenge, observed_at, key):
    draft = ReadyInputObservation(delivery_sha256=delivery.binding.fingerprint(),
        capsule_sha256=delivery.readback.capsule_sha256, challenge=challenge, observed_at=observed_at,
        signature='0' * 128)
    return draft.model_copy(update={'signature': _sign(key, b'platform-runner-ready-input/v1',
                                                       draft.model_dump(exclude={'signature'}))})


def verify_input_observation(delivery, observation, key, *, challenge, started_at, now):
    delivery = CompletedInputDelivery.model_validate(delivery.model_dump())
    observation = ReadyInputObservation.model_validate(observation.model_dump())
    if ((observation.delivery_sha256, observation.capsule_sha256, observation.challenge) != (
            delivery.binding.fingerprint(), delivery.readback.capsule_sha256, challenge)
            or not max(delivery.readback.verified_at, started_at) <= observation.observed_at <= now < delivery.binding.deadline_at):
        raise InputDeliveryError('READY_INPUT_OBSERVATION_MISMATCH')
    _verify(key, b'platform-runner-ready-input/v1', observation.model_dump(exclude={'signature'}), observation.signature)
    return observation
