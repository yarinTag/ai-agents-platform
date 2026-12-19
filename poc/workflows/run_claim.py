"""Take durable execution ownership before allocating a sandbox."""
from datetime import datetime

from storage.workflow_resource_locks import begin_resource_dispatch, claim_resource_run
from storage.workflow_schedule import claim_dispatch as claim_scheduled_dispatch
from .resource_locks import policy_for


def activate_resource_dispatch(db, workflow, execution_id, payload, *, checkpoint, playground):
    if checkpoint or playground:
        return True
    policy = policy_for(workflow)
    return not policy or begin_resource_dispatch(db, workflow, execution_id, policy.resource_key(payload))


def claim_run(db, workflow, execution_id, trigger_type, payload, payload_hash, computed_hash, *,
              checkpoint, playground, channel_lease=None, user_context=None):
    policy = policy_for(workflow) if not playground else None
    key = policy.resource_key(payload) if policy and not checkpoint else None
    if key and (not workflow.organization_id or not workflow.department_id):
        raise ValueError('Resource locks require a department-scoped workflow.')
    existing = db.get_workflow_execution(execution_id)
    if existing:
        if existing.workflow_id != workflow.id:
            raise ValueError('Execution belongs to another workflow.')
        if (not checkpoint and existing.trigger_type == 'MANUAL'
                and existing.payload_hash not in (None, computed_hash)):
            raise ValueError('Queued workflow revision or input changed before admission.')
        statuses = ('RUNNING',) if checkpoint or trigger_type == 'CHANNEL' else ('PENDING', 'QUEUED')
        if trigger_type == 'CRON' and not checkpoint:
            claimed = claim_scheduled_dispatch(db, workflow, execution_id, payload_hash, resource_key=key)
        elif key and trigger_type == 'CHANNEL':
            from .channel_trigger_dispatch import admit_dispatch
            claimed = admit_dispatch(db, execution_id, workflow, channel_lease,
                                     expected=(payload, user_context), payload_hash=payload_hash) is not None
            if not claimed:
                raise ValueError('Channel execution is no longer eligible or already claimed.')
        elif key:
            claimed = claim_resource_run(db, workflow, execution_id, trigger_type, payload, payload_hash,
                                         computed_hash, key=key, create_if_missing=False, statuses=statuses)
        else:
            claimed = db.update_workflow_execution(execution_id, expected_statuses=statuses, status='RUNNING',
                                                  started_at=datetime.now().isoformat(), payload_hash=payload_hash)
        return existing, bool(claimed)
    if trigger_type == 'CRON':
        raise ValueError('Scheduled execution no longer exists.')
    if trigger_type == 'CHANNEL':
        raise ValueError('Channel execution no longer exists.')
    if key:
        claimed = claim_resource_run(db, workflow, execution_id, trigger_type, payload, payload_hash, computed_hash,
                                     key=key, create_if_missing=True, statuses=('PENDING', 'QUEUED'))
        return db.get_workflow_execution(execution_id), claimed
    return existing, True
