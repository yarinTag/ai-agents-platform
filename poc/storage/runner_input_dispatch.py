"""Shared durable input dispatch authority for the host and private receiver."""
import hashlib
import json

from runner.input_delivery import CompletedInputDelivery, InputDeliveryBinding
from runner.models import RunnerPlan
from .artifact_input_assembly import PostgresArtifactInputAssembler
from .runner_postgres import RunnerConflict
from .runner_postgres_effects import PostgresRunnerEffects


def effect_id(attempt_id):
    return 'runner-input:' + attempt_id


def current_binding(row, plan, receiver_id, size):
    if row['state'] != 'Preparing' or row['operation'] != 'Provision' or row['operation_state'] != 'STARTED':
        raise RunnerConflict('A current Preparing operation is required for input delivery.')
    resources = json.loads(row['resources_json'])
    if tuple(item['kind'] for item in resources) != ('Namespace', 'ServiceAccount', 'NetworkPolicy', 'ResourceQuota'):
        raise RunnerConflict('Input delivery requires four durable prerequisite UIDs.')
    token = row['operation_token']
    if not isinstance(token, str) or not token:
        raise RunnerConflict('Input delivery requires the exact operation owner.')
    return InputDeliveryBinding(
        organization_id=row['organization_id'], installation_id=row['installation_id'], receiver_id=receiver_id,
        attempt_id=row['attempt_id'], namespace_uid=resources[0]['uid'],
        owner_epoch=row['owner_epoch'], recovery_epoch=row['recovery_epoch'],
        operation_sha256=hashlib.sha256(token.encode()).hexdigest(), plan_sha256=plan.fingerprint(),
        input_sha256=plan.input_sha256, size=size, deadline_at=plan.deadline_at,
    )


def commit_dispatch(journal, cursor, row, binding):
    """Caller holds the Preparing operation, policy and input authority locks."""
    now = journal.now(cursor)
    cursor.execute('INSERT INTO sandbox_runner_effects '
        '(organization_id,execution_id,effect_id,attempt_id,request_sha256,owner_epoch,recovery_epoch,state,updated_at) '
        "VALUES (%s,%s,%s,%s,%s,%s,%s,'IN_FLIGHT',%s) ON CONFLICT DO NOTHING",
        (binding.organization_id, row['execution_id'], effect_id(binding.attempt_id), binding.attempt_id,
         binding.fingerprint(), binding.owner_epoch, binding.recovery_epoch, now))
    if cursor.rowcount != 1:
        raise RunnerConflict('Input delivery already has a dispatch claim; no replay.')
    journal.history(cursor, row, 'INPUT_DELIVERY_DISPATCH_STARTED', effect_id(binding.attempt_id))
    return now


def locked_delivery(cursor, row, plan):
    org, attempt = row['organization_id'], row['attempt_id']
    effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'], effect_id(attempt))
    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch']) != (
            'SUCCEEDED', attempt, row['owner_epoch'], row['recovery_epoch']):
        raise RunnerConflict('Current input delivery receipt is required.')
    delivery = CompletedInputDelivery.model_validate_json(effect['receipt_json'])
    binding = delivery.binding
    if (effect['request_sha256'] != binding.fingerprint()
            or (binding.organization_id, binding.installation_id, binding.attempt_id, binding.plan_sha256,
                binding.input_sha256, binding.owner_epoch, binding.recovery_epoch, binding.deadline_at) != (
                org, row['installation_id'], attempt, plan.fingerprint(), plan.input_sha256,
                row['owner_epoch'], row['recovery_epoch'], plan.deadline_at)):
        raise RunnerConflict('Input delivery receipt is outside the current plan.')
    return delivery


def destination_resolver(assembler, authorize_peer):
    """Produce a receiver callback with current PostgreSQL/peer validation on one cursor."""
    if not isinstance(assembler, PostgresArtifactInputAssembler) or not callable(authorize_peer):
        raise TypeError('Explicit assembler and current receiver peer policy required.')
    journal = assembler.artifacts.journal

    def resolve(peer, binding, inventory=None):
        org, attempt = binding.organization_id, binding.attempt_id
        with journal.transaction(org) as cursor:
            row, installation = journal.locked_attempt(cursor, org, attempt)
            token = row['claim_token']
            if not token:
                raise RunnerConflict('Input delivery lacks the current attempt owner.')
            journal.check_owner(cursor, row, installation, token, binding.owner_epoch)
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            if (row['plan_sha256'] != plan.fingerprint()
                    or current_binding(row, plan, binding.receiver_id, binding.size) != binding):
                raise RunnerConflict('Input delivery is outside the current attempt binding.')
            effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'], effect_id(attempt))
            if (effect['attempt_id'] != attempt or effect['request_sha256'] != binding.fingerprint()
                    or effect['state'] != 'IN_FLIGHT' or effect['owner_epoch'] != binding.owner_epoch
                    or effect['recovery_epoch'] != binding.recovery_epoch):
                raise RunnerConflict('Input delivery is outside the current dispatch claim.')
            if authorize_peer(cursor, peer, row, binding) is not True:
                raise PermissionError('Input delivery peer is not authorized.')
            if inventory is not None:
                assembler._verify_inventory(cursor, row, plan, inventory)
            journal.check_owner(cursor, row, installation, token, binding.owner_epoch)
            return plan

    return resolve


def readiness_input_resolver(assembler, authorize_peer):
    """Reopen settled input for a trusted Preparing observer on the same authority."""
    if not isinstance(assembler, PostgresArtifactInputAssembler) or not callable(authorize_peer):
        raise TypeError('Explicit assembler and current observer peer policy required.')
    journal = assembler.artifacts.journal

    def resolve(peer, binding, inventory=None):
        with journal.transaction(binding.organization_id) as cursor:
            row, installation = journal.locked_attempt(cursor, binding.organization_id, binding.attempt_id)
            token = row['claim_token']
            if not token:
                raise RunnerConflict('Input observation lacks the current attempt owner.')
            journal.check_owner(cursor, row, installation, token, binding.owner_epoch)
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            delivery = locked_delivery(cursor, row, plan)
            if (row['plan_sha256'] != plan.fingerprint()
                    or current_binding(row, plan, binding.receiver_id, binding.size) != binding
                    or delivery.binding != binding or authorize_peer(cursor, peer, row, binding) is not True):
                raise PermissionError('Input observation is outside the current Preparing authority.')
            if inventory is not None:
                assembler._verify_inventory(cursor, row, plan, inventory)
            journal.check_owner(cursor, row, installation, token, binding.owner_epoch)
            return plan, delivery

    return resolve
