"""Run an optional maker-checker task within its owning step's remaining lifetime."""
import time
from datetime import datetime
from uuid import uuid4

from runtime.models import AgentRun, TaskStatus
from storage.workflow_resource_recovery import record_task_cleanup
from .cancellation import cancellation_requested, settle_step_runtime


_TERMINAL = (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED)


def execute_review(db, runtime, workflow, step, parent, execution_id, reviewer_id, deadline):
    reviewer = db.get_agent(reviewer_id)
    if (not reviewer or reviewer.organization_id != workflow.organization_id
            or reviewer.department_id not in (None, workflow.department_id)):
        return 'FAILED', None, 'Workflow reviewer is outside its current scope.'
    if time.monotonic() >= deadline:
        return 'FAILED', None, 'Workflow step has no remaining runtime for review.'
    review = AgentRun(run_id=f'review_{uuid4().hex[:10]}', agent_id=reviewer_id, project_id=None,
        prompt=(f"Review deliverable from {parent.agent_id} for step '{step.name}'.\n"
                f"Acceptance criteria: {step.acceptance_criteria or 'Ensure high quality'}\n"
                f"Deliverable:\n{parent.result or 'No output'}"),
        status=TaskStatus.QUEUED, created_at=datetime.now(), parent_task_id=parent.run_id,
        root_task_id=parent.run_id, organization_id=workflow.organization_id)
    try:
        db.save_task_run(review)
    except ValueError:
        return 'FAILED', None, 'Workflow reviewer admission changed.'
    accepted = False
    try:
        started = runtime.start_task(task_id=review.run_id, agent_id=review.agent_id, prompt=review.prompt)
        accepted = True
        if started != review.run_id:
            raise RuntimeError('Reviewer runtime did not preserve its task identity.')
        while time.monotonic() < deadline and not cancellation_requested(db, execution_id):
            review = db.get_task_run(review.run_id) or review
            if review.status in _TERMINAL:
                if not settle_step_runtime(runtime, review.run_id):
                    return 'CANCELLING', review, 'Reviewer process cleanup remains unresolved.'
                review = db.get_task_run(review.run_id) or review
                record_task_cleanup(db, review)
                return ('COMPLETED' if review.status == TaskStatus.COMPLETED else 'FAILED', review,
                        None if review.status == TaskStatus.COMPLETED else 'Workflow reviewer did not complete.')
            if review.status not in (TaskStatus.QUEUED, TaskStatus.PENDING, TaskStatus.RUNNING):
                break
            time.sleep(0.1)
    except (RuntimeError, ValueError, OSError):
        pass
    if not settle_step_runtime(runtime, review.run_id, stop=True, confirm_undispatched=not accepted):
        return 'CANCELLING', review, 'Reviewer process cleanup remains unresolved.'
    review = db.get_task_run(review.run_id) or review
    if accepted and review.status not in _TERMINAL:
        return 'CANCELLING', review, 'Reviewer task state changed during cleanup.'
    if review.status not in _TERMINAL:
        review.status, review.ended_at = TaskStatus.FAILED, datetime.now()
        review.error = 'Reviewer launch was not dispatched.'
        db.save_task_run(review)
    record_task_cleanup(db, review)
    cancelled = cancellation_requested(db, execution_id)
    return ('CANCELLED' if cancelled else 'FAILED', review,
            'Workflow reviewer was cancelled.' if cancelled else 'Workflow reviewer did not complete within the step lifetime.')
