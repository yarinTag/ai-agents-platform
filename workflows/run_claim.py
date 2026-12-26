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


def claim_dag_continuation(db, controller, workflow, approval_id):
    from storage.dag_approvals import claim_resume
    from .shared_workspace_approval import require_resume_host
    from .shared_run_admission import declares_shared_workspace, require_shared_admission

    require_resume_host(db, controller, approval_id)
    if declares_shared_workspace(workflow) and controller is not None:
        with db._get_connection() as conn:
            approval = conn.execute("SELECT execution_id FROM workflow_dag_approvals WHERE id=?",
                                    (approval_id,)).fetchone()
        if approval is None:
            return None
        require_shared_admission(controller, workflow, approval["execution_id"],
                                 resume=True, playground=False, channel_claimed=False, payload_hash=None)
    return claim_resume(db, approval_id, workflow.id, workflow.revision)


def settle_sandbox_start_failure(db, runtime, existing, execution_id, error):
    from .sandbox import SandboxStartupError
    from .cancellation import finish_execution

    if not existing:
        return
    if isinstance(error, SandboxStartupError) and error.cleanup_confirmed:
        finish_execution(db, runtime, execution_id, True, status="FAILED",
                         completed_at=datetime.now().isoformat(), error_message=str(error))
    else:
        # Preserve active ownership for independent reconciliation.
        db.update_workflow_execution(execution_id, expected_statuses=("RUNNING", "CANCELLING"),
            error_message="Workflow sandbox startup outcome requires reconciliation.")
