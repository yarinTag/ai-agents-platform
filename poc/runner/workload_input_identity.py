"""Signed, short-lived workload claims bound to authenticated transport peers."""
import base64
import hashlib
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from governance.sandbox_profile import FrozenContract
from .input_delivery import Digest, MAX_BINDING_HEADER
from .input_payload import canonical
from .models import Identifier

WORKLOAD_INPUT_PATH = '/internal/runner/input/v1/consume'
WORKLOAD_PROOF_HEADER = 'X-Runner-Workload-Proof'
_DNS_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
PodName = Annotated[str, Field(max_length=253, pattern=rf'^{_DNS_LABEL}(?:\.{_DNS_LABEL})*$')]


class WorkloadInputDenied(PermissionError):
    """Categorical failure; never include provider or capsule contents."""


class WorkloadInputClaim(FrozenContract):
    schema_version: Literal[1] = 1
    organization_id: str = Field(min_length=1, max_length=200)
    installation_id: Identifier
    receiver_id: Identifier
    attempt_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    plan_sha256: Digest
    namespace_uid: Identifier
    job_uid: Identifier
    pod_name: PodName
    pod_uid: Identifier
    node_name: PodName
    peer_sha256: Digest
    owner_epoch: int = Field(ge=1, lt=2**63)
    recovery_epoch: int = Field(ge=1, lt=2**63)
    start_operation_sha256: Digest
    issued_at: int = Field(ge=1, lt=2**63)
    expires_at: int = Field(ge=1, lt=2**63)

    def message(self):
        return b'platform-runner-workload-input/v1\x00' + canonical(self.model_dump())


class WorkloadInputProof(FrozenContract):
    claim: WorkloadInputClaim
    signature: str = Field(pattern=r'^[0-9a-f]{128}$')


def sign_workload(claim, signing_key):
    """Called only by a trusted issuer after independent workload attestation."""
    if not isinstance(signing_key, Ed25519PrivateKey):
        raise TypeError('Explicit workload attester signing key required.')
    claim = WorkloadInputClaim.model_validate(claim.model_dump())
    return WorkloadInputProof(claim=claim, signature=signing_key.sign(claim.message()).hex())


def verify_workload(proof, key, peer, receiver_id, *, now):
    proof = WorkloadInputProof.model_validate(proof.model_dump())
    claim = proof.claim
    if (not isinstance(key, Ed25519PublicKey) or not isinstance(peer, str) or not 0 < len(peer) <= 1024
            or hashlib.sha256(peer.encode()).hexdigest() != claim.peer_sha256
            or claim.receiver_id != receiver_id or type(now) is not int
            or not claim.issued_at <= now < claim.expires_at):
        raise WorkloadInputDenied('WORKLOAD_INPUT_PROOF_OUTSIDE_SCOPE')
    try:
        key.verify(bytes.fromhex(proof.signature), claim.message())
    except InvalidSignature:
        raise WorkloadInputDenied('WORKLOAD_INPUT_PROOF_SIGNATURE_DENIED') from None
    return claim


def encode_workload_proof(proof):
    proof = WorkloadInputProof.model_validate(proof.model_dump())
    return base64.b64encode(canonical(proof.model_dump())).decode('ascii')


def decode_workload_proof(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_BINDING_HEADER:
        raise WorkloadInputDenied('WORKLOAD_INPUT_PROOF_INVALID')
    try:
        proof = WorkloadInputProof.model_validate_json(base64.b64decode(encoded, validate=True))
        if encode_workload_proof(proof) != encoded:
            raise ValueError()
        return proof
    except ValueError:
        raise WorkloadInputDenied('WORKLOAD_INPUT_PROOF_INVALID') from None
