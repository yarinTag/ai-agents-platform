"""Operator controls for persisted workflow executions."""
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from ..dependencies import get_db_manager, get_workflow_engine
from ..security.identity import load_actor
from ..security.resource_access import Resources
from ..security.request_policy import require_execution_agents
from workflows.engine import compute_execution_hash
from workflows.shared_run_admission import declares_shared_workspace
from .workflows_execution import _queue_execution, _require_new_shared_dispatch, require_resource_input
from .workflows_local_dispatch import dispatch_local
from .workflows_mapping import _execution_to_response
from .workflows_models import WorkflowExecutionResponse

router = APIRouter()
RERUN_SOURCE_STATUSES = {'COMPLETED', 'FAILED', 'CANCELLED'}


class WorkflowRerunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(gt=0, strict=True)
    use_queue: bool = False


def permits_active_cancellation(workflow):
    return not declares_shared_workspace(workflow)


def execution_controls(resources, execution, workflow):
    if not resources.allows('execution', execution.id, 2):
        return False, False
    can_rerun = execution.trigger_type == 'MANUAL' and execution.status in RERUN_SOURCE_STATUSES
    if execution.status == 'WAITING_INPUT':
        from storage.workflow_agent_sessions import cancellable_session
        with resources.db._get_connection() as conn:
            return cancellable_session(conn, execution.id) is not None, can_rerun
    can_cancel = execution.status in ('PENDING', 'QUEUED') or (
        execution.status == 'RUNNING' and permits_active_cancellation(workflow)
    )
    return can_cancel, can_rerun


@router.post("/executions/{execution_id}/cancel", response_model=WorkflowExecutionResponse)
def cancel_workflow_execution(execution_id: str, request: Request, response: Response, db=Depends(get_db_manager)):
    actor = load_actor(request, db)
    resources = Resources(actor)
    execution = resources.require("execution", execution_id, 2)
    workflow = resources.require("workflow", execution.workflow_id, 2)
    cancelled = db.request_workflow_cancellation(execution_id, actor.organization_id, actor.user_id or actor.service,
                                                allow_running=permits_active_cancellation(workflow))
    if cancelled is None:
        raise HTTPException(409, "This execution cannot be cancelled in its current state.")
    if cancelled.status == 'CANCELLING':
        response.status_code = 202
        return _execution_to_response(cancelled, message="Workflow cancellation requested.")
    return _execution_to_response(cancelled, message="Workflow execution cancelled.")


@router.post("/executions/{execution_id}/rerun", status_code=status.HTTP_202_ACCEPTED,
             response_model=WorkflowExecutionResponse)
async def rerun_workflow_execution(
    execution_id: str, options: WorkflowRerunRequest, request: Request, background_tasks: BackgroundTasks,
    engine=Depends(get_workflow_engine),
):
    actor = load_actor(request, engine.db)
    resources = Resources(actor)
    source = resources.require("execution", execution_id, 2)
    if source.trigger_type != 'MANUAL' or source.status not in RERUN_SOURCE_STATUSES:
        raise HTTPException(409, "A finished manual run is required for rerun.")
    workflow = resources.require("workflow", source.workflow_id, 2)
    if workflow.revision != options.expected_revision:
        raise HTTPException(409, "The workflow was edited. Review the current revision before rerunning.")
    try:
        payload = json.loads(source.trigger_payload) if source.trigger_payload is not None else None
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("Invalid stored input.")
    except (ValueError, TypeError, RecursionError) as error:
        raise HTTPException(409, "The original execution input cannot be reused.") from error
    require_execution_agents(resources, workflow)
    require_resource_input(workflow, payload)
    _require_new_shared_dispatch(engine, workflow)
    payload_hash = compute_execution_hash(workflow.id, payload, revision=workflow.revision)
    user_context = request.state.user
    if options.use_queue:
        return await _queue_execution(engine.db, workflow, payload, "MANUAL", payload_hash, user_context)
    return dispatch_local(engine, background_tasks, workflow, payload, payload_hash, user_context)
