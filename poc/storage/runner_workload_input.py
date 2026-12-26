"""Current workload authorization and durable Start/input provenance."""
import hashlib
import json

from runner.input_delivery import CompletedInputDelivery
from runner.models import OwnedResource, RunnerPlan
from runner.workload_input_identity import WorkloadInputDenied
from .artifact_input_assembly import PostgresArtifactInputAssembler
from .runner_cluster_dispatch import PostgresClusterCreateAuthority
from .runner_input_dispatch import effect_id
from .runner_postgres_effects import PostgresRunnerEffects


def locked_start_workload(journal, cursor, assembler, current_policy, claim, inventory=None):
    """Resolve the current Start operation and exact successful input/Job provenance."""
    org, attempt = claim.organization_id, claim.attempt_id
    row, installation = journal.locked_attempt(cursor, org, attempt)
    if (not row['claim_token'] or not row['operation_token']
            or row['state'] != 'Ready' or row['operation'] != 'Start' or row['operation_state'] != 'STARTED'):
        raise WorkloadInputDenied('WORKLOAD_INPUT_START_NOT_CURRENT')
    journal.check_owner(cursor, row, installation, row['claim_token'], claim.owner_epoch)
    if (row['installation_id'] != claim.installation_id or row['plan_sha256'] != claim.plan_sha256
            or row['recovery_epoch'] != claim.recovery_epoch
            or hashlib.sha256(row['operation_token'].encode()).hexdigest() != claim.start_operation_sha256
            or not claim.issued_at <= journal.now(cursor) < claim.expires_at <= min(row['lease_until'], row['deadline_at'])):
        raise WorkloadInputDenied('WORKLOAD_INPUT_START_BINDING_MISMATCH')
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    if plan.fingerprint() != claim.plan_sha256:
        raise WorkloadInputDenied('WORKLOAD_INPUT_START_BINDING_MISMATCH')
    resources = tuple(OwnedResource.model_validate(item) for item in json.loads(row['resources_json']))
    if (tuple(item.kind for item in resources) != PostgresClusterCreateAuthority.ORDER
            or (resources[0].uid, resources[-1].uid) != (claim.namespace_uid, claim.job_uid)):
        raise WorkloadInputDenied('WORKLOAD_INPUT_OWNED_JOB_REQUIRED')
    job_effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'],
        PostgresClusterCreateAuthority.effect_id(attempt, 'Job'))
    if (job_effect['state'], job_effect['attempt_id'], job_effect['owner_epoch'], job_effect['recovery_epoch'],
            json.loads(job_effect['receipt_json'] or 'null')) != (
            'SUCCEEDED', attempt, claim.owner_epoch, claim.recovery_epoch,
            {'kind': 'kubernetes-create', 'resource': resources[-1].model_dump()}):
        raise WorkloadInputDenied('WORKLOAD_INPUT_JOB_RECEIPT_REQUIRED')
    effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'], effect_id(attempt))
    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch']) != (
            'SUCCEEDED', attempt, claim.owner_epoch, claim.recovery_epoch):
        raise WorkloadInputDenied('WORKLOAD_INPUT_DELIVERY_RECEIPT_REQUIRED')
    delivery = CompletedInputDelivery.model_validate_json(effect['receipt_json'])
    binding = delivery.binding
    if (binding.fingerprint() != effect['request_sha256']
            or (binding.organization_id, binding.installation_id, binding.attempt_id, binding.namespace_uid,
                binding.receiver_id, binding.plan_sha256, binding.input_sha256, binding.deadline_at,
                binding.owner_epoch, binding.recovery_epoch) !=
            (org, claim.installation_id, attempt, claim.namespace_uid, claim.receiver_id,
             claim.plan_sha256, plan.input_sha256, plan.deadline_at, claim.owner_epoch, claim.recovery_epoch)):
        raise WorkloadInputDenied('WORKLOAD_INPUT_DELIVERY_BINDING_MISMATCH')
    cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s AND attempt_id=%s '
                   "AND state IN ('IN_FLIGHT','UNKNOWN') LIMIT 1", (org, attempt))
    if cursor.fetchone() or current_policy(cursor, row, plan, claim) is not True:
        raise WorkloadInputDenied('WORKLOAD_INPUT_CURRENT_POLICY_DENIED')
    if inventory is not None:
        assembler._verify_inventory(cursor, row, plan, inventory)
    journal.check_owner(cursor, row, installation, row['claim_token'], claim.owner_epoch)
    return row, plan, resources, delivery, job_effect


def workload_input_resolver(assembler, current_policy):
    """One current DB check; the policy must hold its locks on the supplied cursor."""
    if not isinstance(assembler, PostgresArtifactInputAssembler) or not callable(current_policy):
        raise TypeError('Explicit workload input assembler and current policy required.')
    journal = assembler.artifacts.journal

    def resolve(claim, inventory=None):
        with journal.transaction(claim.organization_id) as cursor:
            _, plan, resources, delivery, _ = locked_start_workload(
                journal, cursor, assembler, current_policy, claim, inventory)
            return plan, resources, delivery

    return resolve
