"""Reconcile a stopped run's durable Docker resources and lease."""
from storage.shared_workspace_docker import WorkspaceDockerJournal
from storage.shared_workflow_runs import mark_run_recovered, shared_run_owner
from workflows.shared_run_admission import shared_run_lock

from .repo_cache import _lock
from .shared_docker_cleanup import recover_attempt_resources
from .shared_workspace_verification import abort_verifications


def recover_stopped_workspace(controller, execution_id, organization_id, *, authorize_operator):
    """Fence a stopped owner and recover its current attempt resources."""
    with shared_run_lock(controller, execution_id, organization_id, timeout=0):
        authorize_operator()
        execution = controller.db.get_workflow_execution(execution_id)
        owner = shared_run_owner(controller.db, execution_id)
        if (not execution or not owner or owner['organization_id'] != organization_id
                or owner['department_id'] != execution.department_id or owner['workflow_id'] != execution.workflow_id
                or owner['host_id'] != controller.host_id or owner['root'] != str(controller.root)):
            raise ValueError('The shared execution does not belong to this recovery host.')
        if execution.status == 'RUNNING':
            _fail_interrupted_run(controller, execution, organization_id)
        elif execution.status not in ('FAILED', 'CANCELLED'):
            raise ValueError('This shared execution is not eligible for recovery.')
        if owner['recovered_at'] is not None:
            return
        _release_stopped_workspace(controller, execution_id, organization_id, authorize_operator)
        mark_run_recovered(controller.db, owner)


def _fail_interrupted_run(controller, execution, organization_id):
    with controller.db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        updated = conn.execute("""
            UPDATE workflow_executions
            SET status='FAILED', completed_at=CURRENT_TIMESTAMP, error_message='Shared worker interrupted.'
            WHERE id=? AND status='RUNNING'
        """, (execution.id,))
        if updated.rowcount != 1:
            raise ValueError('Shared execution changed before recovery.')
        conn.execute("""
            UPDATE task_runs SET status='failed', ended_at=CURRENT_TIMESTAMP, error='Shared worker interrupted.'
            WHERE organization_id=? AND LOWER(status) IN ('running', 'queued') AND run_id IN (
                SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND status='RUNNING'
            )
        """, (organization_id, execution.id))
        conn.execute("""
            UPDATE workflow_step_runs
            SET status='FAILED', completed_at=CURRENT_TIMESTAMP, error_message='Shared worker interrupted.'
            WHERE execution_id=? AND status='RUNNING'
        """, (execution.id,))


def _release_stopped_workspace(controller, execution_id, organization_id, authorize_operator):
    path, lock = controller._paths(execution_id, organization_id)
    with _lock(lock):
        authorize_operator()
        if controller.store.get(execution_id, organization_id) is None:
            return
        row = controller._record(execution_id, organization_id, path)
        if row['state'] == 'RELEASED':
            return
        controller.store.fence(row)

    def stopped(claim):
        authorize_operator()
        journal = WorkspaceDockerJournal(controller.db, claim)
        recover_attempt_resources(journal)
        return True

    abort_verifications(controller, execution_id, organization_id, stopped=stopped)
    authorize_operator()
    controller.release(execution_id, organization_id, stopped=stopped)
