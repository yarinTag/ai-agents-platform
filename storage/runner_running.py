"""Atomic settlement of an observed engine start on the exact Start operation."""
import hashlib

from runner.input_delivery import verify_readback
from runner.input_payload import canonical
from runner.readiness import verify_installation
from .runner_postgres import RunnerConflict
from .runner_ready import persisted_ready
from .runner_workload_input import locked_start_workload


def check_running_candidate(journal, cursor, observation, ready_trust, current_policy, cluster_digest):
    claim = observation.workload
    row, plan, resources, delivery, job_effect = locked_start_workload(
        journal, cursor, ready_trust.assembler, current_policy, claim)
    ready = persisted_ready(journal, cursor, row, ready_trust)
    now = journal.now(cursor)
    installation = verify_installation(ready.installation, ready_trust.installation_key, ready_trust.receiver_key,
                                       plan, row['installation_id'], now=now)
    if (ready.plan_sha256 != plan.fingerprint() or ready.resources != resources[:-1]
            or installation.cluster_connection_sha256 != cluster_digest
            or installation.receiver_id != delivery.binding.receiver_id
            or delivery.binding.input_sha256 != observation.consumed_input_sha256
            or observation.started_at < job_effect['updated_at']):
        raise RunnerConflict('Engine start evidence does not match the accepted installation, Job and input.')
    verify_readback(delivery.binding, delivery.readback, ready_trust.receiver_key, now=now,
                    not_before=delivery.dispatched_at)
    ready_trust.assembler._bound_inputs(cursor, row, plan)
    return row, plan, resources


def record_running(journal, cursor, row, proof):
    """Caller holds current Start authority and has checked the verified live workload."""
    now = journal.now(cursor)
    org, attempt = row['organization_id'], row['attempt_id']
    encoded = canonical(proof.model_dump())
    identifier = 'runner-engine-start:' + attempt
    cursor.execute('INSERT INTO sandbox_runner_effects '
        '(organization_id,execution_id,effect_id,attempt_id,request_sha256,owner_epoch,recovery_epoch,state,receipt_json,updated_at) '
        "VALUES (%s,%s,%s,%s,%s,%s,%s,'SUCCEEDED',%s,%s) ON CONFLICT DO NOTHING",
        (org, row['execution_id'], identifier, attempt, hashlib.sha256(encoded).hexdigest(),
         row['owner_epoch'], row['recovery_epoch'], encoded.decode(), now))
    if cursor.rowcount != 1:
        raise RunnerConflict('Engine start evidence already exists.')
    cursor.execute("UPDATE sandbox_runner_attempts SET state='Running',operation_state='IDLE',"
        "operation=NULL,operation_token=NULL,reason='ENGINE_START_VERIFIED',revision=revision+1,updated_at=%s "
        "WHERE organization_id=%s AND attempt_id=%s AND revision=%s AND revoked=FALSE "
        "AND state='Ready' AND operation='Start' AND operation_state='STARTED' RETURNING *",
        (now, org, attempt, row['revision']))
    changed = cursor.fetchone()
    if changed is None:
        raise RunnerConflict('Start authority changed during engine settlement.')
    journal.history(cursor, changed, 'ENGINE_START_VERIFIED', identifier)
    if changed.get('submission_task_id'):
        from .runner_results import record_started
        record_started(cursor, changed)
