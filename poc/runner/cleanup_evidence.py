"""Independent evidence for a fenced workload and removal of attempt infrastructure."""
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from .input_delivery import Digest
from .input_payload import canonical
from .models import Identifier

OBSERVATION_MAX_AGE = 60


class CleanupBinding(FrozenContract):
    organization_id: str = Field(min_length=1, max_length=200)
    installation_id: Identifier
    attempt_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    plan_sha256: Digest
    cluster_connection_sha256: Digest
    recovery_epoch: int = Field(ge=1, lt=2**63)
    observed_at: int = Field(ge=1, lt=2**63)


class TerminationObservation(CleanupBinding):
    kind: Literal['runner-termination'] = 'runner-termination'
    namespace_uid: Identifier
    job_uid: Identifier
    job_request_sha256: Digest
    execution_fence_sha256: Digest
    all_workloads_terminated_sha256: Digest


class ReleaseObservation(CleanupBinding):
    kind: Literal['runner-release'] = 'runner-release'
    attempt_revision: int = Field(ge=1, lt=2**63)
    receipts_sha256: Digest
    runtime_and_storage_removed_sha256: Digest
    network_removed_sha256: Digest
    broker_credentials_revoked_sha256: Digest


class SignedCleanupObservation(FrozenContract):
    observation: TerminationObservation | ReleaseObservation = Field(discriminator='kind')
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')


def _message(observation):
    return b'platform-runner-cleanup-observation/v1\x00' + canonical(observation.model_dump())


def sign_cleanup_observation(observation, monitor_key):
    """Called by an independent monitor only after verifying the referenced evidence."""
    if not isinstance(monitor_key, Ed25519PrivateKey):
        raise TypeError('Explicit cleanup evidence signer required.')
    if not isinstance(observation, (TerminationObservation, ReleaseObservation)):
        raise TypeError('Exact cleanup observation required.')
    observation = type(observation).model_validate(observation.model_dump())
    return SignedCleanupObservation(observation=observation, signature=monitor_key.sign(_message(observation)).hex())


def verify_cleanup_observation(proof, monitor_key, expected_type, *, now, fresh):
    proof = SignedCleanupObservation.model_validate(proof.model_dump())
    observation = proof.observation
    if (not isinstance(monitor_key, Ed25519PublicKey) or not isinstance(observation, expected_type)
            or type(now) is not int or observation.observed_at > now
            or (fresh and now - observation.observed_at >= OBSERVATION_MAX_AGE)):
        raise PermissionError('CLEANUP_OBSERVATION_OUTSIDE_SCOPE')
    try:
        monitor_key.verify(bytes.fromhex(proof.signature), _message(observation))
    except InvalidSignature:
        raise PermissionError('CLEANUP_OBSERVATION_SIGNATURE_DENIED') from None
    return observation
