"""Challenge-bound queries for observations created by an independent monitor."""
import hashlib
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field, model_validator

from governance.sandbox_profile import FrozenContract
from .cleanup_evidence import ReleaseObservation, SignedCleanupObservation, TerminationObservation
from .engine_start_evidence import SignedEngineStart
from .input_delivery import Digest
from .input_payload import canonical
from .models import Identifier

MONITOR_PATH = '/internal/runner/monitor/v1/observation'
MAX_MONITOR_BODY = 8192


class MonitorScope(FrozenContract):
    phase: Literal['engine-start', 'termination', 'release']
    organization_id: str = Field(min_length=1, max_length=200)
    installation_id: Identifier
    attempt_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    revision: int = Field(ge=1, lt=2**63)
    recovery_epoch: int = Field(ge=1, lt=2**63)
    plan_sha256: Digest
    cluster_connection_sha256: Digest
    release_receipts_sha256: Digest | None = None

    @model_validator(mode='after')
    def bind_release_receipts(self):
        if (self.phase == 'release') != (self.release_receipts_sha256 is not None):
            raise ValueError('Only release queries require a cleanup receipt digest.')
        return self


class MonitorQuery(FrozenContract):
    scope: MonitorScope
    challenge: Digest


class SignedMonitorReply(FrozenContract):
    query_sha256: Digest
    proof: SignedEngineStart | SignedCleanupObservation
    signature: str = Field(pattern=r'^[a-f0-9]{128}$')


def monitor_scope(phase, row, installation, cluster_digest, *, receipts_sha256=None):
    return MonitorScope(phase=phase, organization_id=row['organization_id'], installation_id=row['installation_id'],
        attempt_id=row['attempt_id'], revision=row['revision'], recovery_epoch=installation['recovery_epoch'],
        plan_sha256=row['plan_sha256'], cluster_connection_sha256=cluster_digest,
        release_receipts_sha256=receipts_sha256)


def _check_scope(query, proof):
    scope = query.scope
    if isinstance(proof, SignedEngineStart) and scope.phase == 'engine-start':
        binding = proof.observation.workload
    elif isinstance(proof, SignedCleanupObservation):
        binding = proof.observation
        phase_matches = (
            scope.phase == 'termination' and isinstance(binding, TerminationObservation)
            or scope.phase == 'release' and isinstance(binding, ReleaseObservation)
            and (binding.attempt_revision, binding.receipts_sha256) == (scope.revision, scope.release_receipts_sha256))
        if not phase_matches or binding.cluster_connection_sha256 != scope.cluster_connection_sha256:
            raise PermissionError('MONITOR_OBSERVATION_OUTSIDE_SCOPE')
    else:
        raise PermissionError('MONITOR_OBSERVATION_OUTSIDE_SCOPE')
    if ((binding.organization_id, binding.installation_id, binding.attempt_id, binding.plan_sha256,
            binding.recovery_epoch) != (scope.organization_id, scope.installation_id, scope.attempt_id,
            scope.plan_sha256, scope.recovery_epoch)):
        raise PermissionError('MONITOR_OBSERVATION_OUTSIDE_SCOPE')


def _digest(query):
    return hashlib.sha256(canonical(query.model_dump())).hexdigest()


def _message(reply):
    return b'platform-runner-monitor-reply/v1\x00' + canonical(reply.model_dump(exclude={'signature'}))


def sign_monitor_reply(query, proof, key):
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError('Explicit monitor transport signer required.')
    query = MonitorQuery.model_validate(query.model_dump())
    draft = SignedMonitorReply(query_sha256=_digest(query), proof=proof, signature='0' * 128)
    _check_scope(query, draft.proof)
    return draft.model_copy(update={'signature': key.sign(_message(draft)).hex()})


def verify_monitor_reply(query, reply, key):
    reply = SignedMonitorReply.model_validate(reply.model_dump())
    if not isinstance(key, Ed25519PublicKey) or reply.query_sha256 != _digest(query):
        raise PermissionError('MONITOR_REPLY_CHALLENGE_MISMATCH')
    try:
        key.verify(bytes.fromhex(reply.signature), _message(reply))
    except InvalidSignature:
        raise PermissionError('MONITOR_REPLY_SIGNATURE_DENIED') from None
    _check_scope(query, reply.proof)
    return reply.proof
