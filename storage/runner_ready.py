"""Atomic Ready evidence settlement and the final pre-Job policy fence."""
from dataclasses import dataclass
import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from runner.input_delivery import verify_readback
from runner.input_payload import canonical
from runner.readiness import ReadyEvidence, verify_input_observation, verify_installation
from .artifact_input_assembly import PostgresArtifactInputAssembler
from .runner_input_dispatch import current_binding, locked_delivery
from .runner_postgres import RunnerConflict
from .runner_postgres_effects import PostgresRunnerEffects


@dataclass(frozen=True)
class RunnerReadyTrust:
    installation_key: Ed25519PublicKey
    receiver_key: Ed25519PublicKey
    assembler: PostgresArtifactInputAssembler


def ready_effect_id(attempt_id):
    return 'runner-ready:' + attempt_id


def _check(evidence, delivery, row, plan, resources, trust, *, now):
    if not isinstance(trust, RunnerReadyTrust):
        raise RunnerConflict('Explicit Ready verification keys are required.')
    if ((evidence.plan_sha256, evidence.owner_epoch, evidence.recovery_epoch, evidence.resources) != (
            plan.fingerprint(), row['owner_epoch'], row['recovery_epoch'], resources)
            or len(resources) != 4 or resources[0].uid != delivery.binding.namespace_uid):
        raise RunnerConflict('Ready evidence is outside the exact attempt and resource binding.')
    claims = verify_installation(evidence.installation, trust.installation_key, trust.receiver_key,
                                 plan, row['installation_id'], now=now)
    if claims.receiver_id != delivery.binding.receiver_id:
        raise RunnerConflict('Ready evidence refers to another input recipient.')
    verify_readback(delivery.binding, delivery.readback, trust.receiver_key, now=now, not_before=delivery.dispatched_at)
    observation = evidence.input_observation
    verify_input_observation(delivery, observation, trust.receiver_key,
        challenge=observation.challenge, started_at=evidence.preparation_started_at, now=now)
    if (evidence.preparation_started_at < claims.accepted_at
            or not now < evidence.expires_at <= min(row['deadline_at'], row['lease_until'], claims.expires_at,
                evidence.preparation_started_at + claims.observation_max_age_seconds)):
        raise RunnerConflict('Ready evidence is no longer fresh.')


def record_verified_ready(journal, cursor, row, plan, resources, evidence, trust):
    """Private settlement, after concrete cluster and input observation by the coordinator."""
    if row['state'] != 'Preparing' or row['operation'] != 'Provision' or row['operation_state'] != 'STARTED':
        raise RunnerConflict('Ready requires the current Preparing operation.')
    if evidence.prepared_revision != row['revision']:
        raise RunnerConflict('Preparing revision changed before Ready settlement.')
    delivery = locked_delivery(cursor, row, plan)
    if current_binding(row, plan, delivery.binding.receiver_id, delivery.binding.size) != delivery.binding:
        raise RunnerConflict('Ready input belongs to another Provision operation.')
    now = journal.now(cursor)
    _check(evidence, delivery, row, plan, resources, trust, now=now)
    org, attempt = row['organization_id'], row['attempt_id']
    encoded = canonical(evidence.model_dump())
    identifier = ready_effect_id(attempt)
    cursor.execute('INSERT INTO sandbox_runner_effects '
        '(organization_id,execution_id,effect_id,attempt_id,request_sha256,owner_epoch,recovery_epoch,state,receipt_json,updated_at) '
        "VALUES (%s,%s,%s,%s,%s,%s,%s,'SUCCEEDED',%s,%s) ON CONFLICT DO NOTHING",
        (org, row['execution_id'], identifier, attempt, hashlib.sha256(encoded).hexdigest(),
         row['owner_epoch'], row['recovery_epoch'], encoded.decode(), now))
    if cursor.rowcount != 1:
        raise RunnerConflict('Ready evidence already exists for this attempt.')
    cursor.execute("UPDATE sandbox_runner_attempts SET state='Ready',operation_state='IDLE',"
        "operation=NULL,operation_token=NULL,reason='PREPARATION_VERIFIED',revision=revision+1,updated_at=%s "
        "WHERE organization_id=%s AND attempt_id=%s AND revision=%s AND revoked=FALSE RETURNING *",
        (now, org, attempt, row['revision']))
    changed = cursor.fetchone()
    if not changed:
        raise RunnerConflict('Preparing authority changed during Ready settlement.')
    journal.history(cursor, changed, 'READY_VERIFIED', identifier)


def persisted_ready(journal, cursor, row, trust):
    if (not isinstance(trust, RunnerReadyTrust) or not isinstance(trust.assembler, PostgresArtifactInputAssembler)
            or trust.assembler.artifacts.journal is not journal):
        raise RunnerConflict('Start requires explicit Ready and source authority.')
    effect = PostgresRunnerEffects.effect(cursor, row['organization_id'], row['execution_id'],
                                          ready_effect_id(row['attempt_id']))
    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch']) != (
            'SUCCEEDED', row['attempt_id'], row['owner_epoch'], row['recovery_epoch']):
        raise RunnerConflict('Start lacks current Ready evidence.')
    evidence = ReadyEvidence.model_validate_json(effect['receipt_json'])
    if (effect['request_sha256'] != hashlib.sha256(canonical(evidence.model_dump())).hexdigest()
            or evidence.prepared_revision >= row['revision']):
        raise RunnerConflict('Persisted Ready evidence changed.')
    return evidence


def require_current_ready(journal, cursor, row, plan, resources, trust):
    evidence = persisted_ready(journal, cursor, row, trust)
    _check(evidence, locked_delivery(cursor, row, plan), row, plan, tuple(resources), trust, now=journal.now(cursor))
    trust.assembler._bound_inputs(cursor, row, plan)
    if journal.now(cursor) >= evidence.expires_at:
        raise RunnerConflict('Ready evidence expired during authorization.')
    return evidence
