"""Take durable execution ownership before allocating a sandbox."""
import json
from datetime import datetime

from storage.workflow_resource_locks import acquire_running
from storage.workflow_schedule import claim_dispatch as claim_scheduled_dispatch
from .resource_locks import ResourceBusy, policy_for


def claim_run(db, workflow, execution_id, trigger_type, payload, payload_hash, computed_hash, *, checkpoint, playground):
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
        claimed = claim_scheduled_dispatch(db, workflow, execution_id, payload_hash) if (
            trigger_type == 'CRON' and not checkpoint) else db.update_workflow_execution(
            execution_id, expected_statuses=statuses, status='RUNNING',
            started_at=datetime.now().isoformat(), payload_hash=payload_hash)
        if not claimed:
            return existing, False
    elif trigger_type == 'CRON':
        raise ValueError('Scheduled execution no longer exists.')
    elif key:
        existing = db.create_workflow_execution(execution_id, workflow.id, trigger_type,
            trigger_payload=json.dumps(payload) if payload is not None else None,
            department_id=workflow.department_id, payload_hash=payload_hash, status='RUNNING')
    if key and not acquire_running(db, workflow, execution_id, key):
        db.update_workflow_execution(execution_id, expected_statuses=('RUNNING',), status='FAILED',
            completed_at=datetime.now().isoformat(), error_message='Workflow resource is busy or admission changed.')
        raise ResourceBusy('Workflow resource is busy or admission changed.')
    return existing, True
