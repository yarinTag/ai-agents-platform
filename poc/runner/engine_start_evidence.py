"""Signed observations from a deployment-owned engine monitor."""
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from .input_delivery import Digest
from .input_payload import canonical
from .workload_input_identity import WorkloadInputClaim, WorkloadInputDenied

ContainerIdentity = Annotated[str, Field(max_length=160, pattern=r'^[a-z0-9-]+://[A-Za-z0-9_.-]+$')]
ENGINE_OBSERVATION_MAX_AGE = 30


class EngineStartObservation(FrozenContract):
    kind: Literal['runner-engine-started'] = 'runner-engine-started'
    workload: WorkloadInputClaim
    consumed_input_sha256: Digest
    container_id: ContainerIdentity
    started_at: int = Field(ge=1, lt=2**63)
    observed_at: int = Field(ge=1, lt=2**63)

    def message(self):
        return b'platform-runner-engine-start/v1\x00' + canonical(self.model_dump())


class SignedEngineStart(FrozenContract):
    observation: EngineStartObservation
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')


def sign_engine_start(observation, monitor_key):
    """The monitor signs only after observing verified input consumption and engine startup."""
    if not isinstance(monitor_key, Ed25519PrivateKey):
        raise TypeError('Explicit engine monitor signer required.')
    observation = EngineStartObservation.model_validate(observation.model_dump())
    return SignedEngineStart(observation=observation, signature=monitor_key.sign(observation.message()).hex())


def verify_engine_start(proof, monitor_key, *, now):
    proof = SignedEngineStart.model_validate(proof.model_dump())
    observed = proof.observation
    claim = observed.workload
    if (not isinstance(monitor_key, Ed25519PublicKey) or type(now) is not int
            or not claim.issued_at <= observed.started_at <= observed.observed_at <= now < claim.expires_at
            or now - observed.observed_at >= ENGINE_OBSERVATION_MAX_AGE):
        raise WorkloadInputDenied('ENGINE_START_OBSERVATION_OUTSIDE_SCOPE')
    try:
        monitor_key.verify(bytes.fromhex(proof.signature), observed.message())
    except InvalidSignature:
        raise WorkloadInputDenied('ENGINE_START_SIGNATURE_DENIED') from None
    return observed
