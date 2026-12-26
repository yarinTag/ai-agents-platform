"""Proof-bound cleanup gates on the Runner journal's locked attempt cursor."""
import hashlib
import json
from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from runner.cleanup_evidence import SignedCleanupObservation, TerminationObservation, verify_cleanup_observation
from runner.input_payload import canonical
from runner.models import OwnedResource
from .runner_cluster_dispatch import PostgresClusterCreateAuthority
from .runner_postgres import RunnerConflict
from .runner_postgres_effects import PostgresRunnerEffects


@dataclass(frozen=True)
class CleanupTrust:
    cluster_connection_sha256: str
    monitor_key: Ed25519PublicKey


def cleanup_binding(row, installation, trust):
    if not isinstance(trust, CleanupTrust):
        raise RunnerConflict('Independent cleanup evidence requires configured trust.')
    return (row['organization_id'], row['installation_id'], row['attempt_id'], row['plan_sha256'],
            installation['recovery_epoch'], trust.cluster_connection_sha256)


def verify_binding(now, row, installation, trust, observation, *, not_before):
    actual = (observation.organization_id, observation.installation_id, observation.attempt_id,
              observation.plan_sha256, observation.recovery_epoch, observation.cluster_connection_sha256)
    if (actual != cleanup_binding(row, installation, trust) or not row['revoked']
            or row['state'] not in {'Stopping', 'CleanupFailed'}
            or not not_before <= observation.observed_at <= now):
        raise RunnerConflict('Cleanup evidence is outside the current revoked attempt.')


def _termination_binding(cursor, row):
    attempt = row['attempt_id']
    owned = [OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])]
    parents = [item for item in owned if item.kind == 'Namespace']
    jobs = [item for item in owned if item.kind == 'Job']
    if len(parents) != 1 or len(jobs) != 1:
        raise RunnerConflict('Termination requires the exact acknowledged Namespace and Job.')
    job = jobs[0]
    effect = PostgresRunnerEffects.effect(cursor, row['organization_id'], row['execution_id'],
                                          PostgresClusterCreateAuthority.effect_id(attempt, 'Job'))
    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch'],
            json.loads(effect['receipt_json'] or 'null')) != (
            'SUCCEEDED', attempt, row['owner_epoch'], row['recovery_epoch'],
            {'kind': 'kubernetes-create', 'resource': job.model_dump()}):
        raise RunnerConflict('Termination requires the durable acknowledged Job dispatch.')
    return parents[0].uid, job.uid, effect['request_sha256']


def _termination_id(row, installation):
    return f"runner-termination:{row['attempt_id']}:{installation['recovery_epoch']}"


def insert_evidence(journal, cursor, row, installation, identifier, proof):
    encoded = canonical(proof.model_dump())
    cursor.execute('INSERT INTO sandbox_runner_effects '
        '(organization_id,execution_id,effect_id,attempt_id,request_sha256,owner_epoch,recovery_epoch,state,receipt_json,updated_at) '
        "VALUES (%s,%s,%s,%s,%s,%s,%s,'SUCCEEDED',%s,%s) ON CONFLICT DO NOTHING",
        (row['organization_id'], row['execution_id'], identifier, row['attempt_id'], hashlib.sha256(encoded).hexdigest(),
         row['owner_epoch'], installation['recovery_epoch'], encoded.decode(), journal.now(cursor)))
    if cursor.rowcount != 1:
        raise RunnerConflict('Cleanup evidence is already recorded for this scope.')


def record_termination(journal, cursor, row, installation, trust, proof):
    cleanup_binding(row, installation, trust)
    now = journal.now(cursor)
    observation = verify_cleanup_observation(proof, trust.monitor_key, TerminationObservation, now=now, fresh=True)
    verify_binding(now, row, installation, trust, observation, not_before=row['updated_at'])
    if (observation.namespace_uid, observation.job_uid, observation.job_request_sha256) != _termination_binding(cursor, row):
        raise RunnerConflict('Termination evidence refers to another Job dispatch.')
    identifier = _termination_id(row, installation)
    insert_evidence(journal, cursor, row, installation, identifier, proof)
    cursor.execute("UPDATE sandbox_runner_attempts SET reason='TERMINATION_VERIFIED',revision=revision+1,"
        'updated_at=%s WHERE organization_id=%s AND attempt_id=%s RETURNING *',
        (now, row['organization_id'], row['attempt_id']))
    changed = dict(cursor.fetchone())
    journal.history(cursor, changed, 'TERMINATION_VERIFIED', identifier)
    return changed


def require_guard_cleanup(journal, cursor, row, installation, trust):
    cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s AND attempt_id=%s '
                   "AND state IN ('IN_FLIGHT','UNKNOWN') AND effect_id LIKE 'cluster-create:%%' LIMIT 1",
                   (row['organization_id'], row['attempt_id']))
    if cursor.fetchone():
        raise RunnerConflict('Unresolved cluster creation prohibits guard cleanup.')
    resources = json.loads(row['resources_json'])
    if row['operation'] != 'Start' and row['state'] != 'Running' and not any(item['kind'] == 'Job' for item in resources):
        return
    if not isinstance(trust, CleanupTrust):
        raise RunnerConflict('Guard cleanup requires independent termination evidence.')
    effect = PostgresRunnerEffects.effect(cursor, row['organization_id'], row['execution_id'],
                                         _termination_id(row, installation))
    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch']) != (
            'SUCCEEDED', row['attempt_id'], row['owner_epoch'], installation['recovery_epoch']):
        raise RunnerConflict('Guard cleanup lacks current termination evidence.')
    proof = SignedCleanupObservation.model_validate_json(effect['receipt_json'])
    if hashlib.sha256(canonical(proof.model_dump())).hexdigest() != effect['request_sha256']:
        raise RunnerConflict('Termination evidence receipt changed.')
    now = journal.now(cursor)
    observation = verify_cleanup_observation(proof, trust.monitor_key, TerminationObservation, now=now, fresh=False)
    verify_binding(now, row, installation, trust, observation, not_before=0)
    if (observation.namespace_uid, observation.job_uid, observation.job_request_sha256) != _termination_binding(cursor, row):
        raise RunnerConflict('Termination evidence no longer matches Job ownership.')
