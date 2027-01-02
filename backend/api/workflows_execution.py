"""Production workflow dispatch, deduplication and webhook entry points."""
import asyncio
import json
import uuid
from datetime import datetime
from typing import Optional, Dict, Any
from fastapi import APIRouter, BackgroundTasks, HTTPException, Depends, Request, Query, status
from ..dependencies import get_db_manager, get_workflow_engine, get_task_queue_publisher, DatabaseManager
from ..security import get_authorized_scope
from workflows.engine import (
    WorkflowEngine, BudgetExceededError, MCPGovernanceViolationError,
    UnauthorizedUserDepartmentError, compute_execution_hash,
)
from workflows.shared_run_admission import declares_shared_workspace
from workflows.resource_locks import ResourceBusy, policy_for
from .workflows_models import WorkflowExecutionResponse
from .workflows_mapping import _check_workflow_scope, _execution_to_response
from .workflows_local_dispatch import dispatch_local

router = APIRouter()


def _require_new_shared_dispatch(engine, workflow):
    if declares_shared_workspace(workflow):
        controller = engine.shared_workspace_controller
        if controller is None or not controller.admit_new:
            raise HTTPException(409, 'This server is not admitting new shared workspace runs.')


def require_resource_input(workflow, payload):
    try:
        policy = policy_for(workflow)
        if policy:
            if not workflow.department_id or not workflow.organization_id:
                raise ValueError('Resource locks require a department-scoped workflow.')
            policy.resource_key(payload)
    except (ValueError, RecursionError) as error:
        raise HTTPException(422, str(error)) from error

async def _queue_execution(database, workflow, payload, trigger_type, payload_hash, user_context=None):
    from workflows.backend_policy import reject_legacy_runner_dispatch
    try:
        reject_legacy_runner_dispatch(workflow)
    except ValueError as exc:
        raise HTTPException(409, 'This workflow cannot use the legacy dispatch queue.') from exc
    publisher = get_task_queue_publisher()
    execution_id = f"wf_exec_{uuid.uuid4().hex[:12]}"
    record = database.create_workflow_execution(
        execution_id=execution_id, workflow_id=workflow.id, trigger_type=trigger_type,
        trigger_payload=json.dumps(payload) if payload is not None else None,
        department_id=workflow.department_id, payload_hash=payload_hash, status="QUEUED",
    )
    try:
        await publisher.publish_workflow_execution(
            workflow_id=workflow.id, execution_id=execution_id,
            trigger_type=trigger_type, trigger_payload=payload,
            department_id=workflow.department_id, org_id=workflow.organization_id,
            user_context=user_context, priority=5,
        )
    except Exception as error:
        database.update_workflow_execution(
            execution_id, expected_statuses=("QUEUED", "PENDING"),
            status="FAILED", error_message="Queue dispatch unavailable",
            completed_at=datetime.now().isoformat(),
        )
        raise HTTPException(status_code=503, detail="Queue dispatch unavailable") from error
    return _execution_to_response(record, message="Workflow execution queued for processing.")


@router.post("/{workflow_id}/execute", response_model=WorkflowExecutionResponse)
async def execute_workflow(
    workflow_id: str, request: Request, background_tasks: BackgroundTasks,
    payload: Optional[Dict[str, Any]] = None,
    use_queue: bool = Query(True), force_rerun: bool = Query(False),
    background: bool = Query(False),
    engine: WorkflowEngine = Depends(get_workflow_engine),
):
    """Execute the saved revision, optionally reusing a matching active/completed run."""
    workflow = engine.db.get_workflow(workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    _check_workflow_scope(workflow, get_authorized_scope(request, engine.db))
    require_resource_input(workflow, payload)
    payload_hash = compute_execution_hash(workflow_id, payload, revision=workflow.revision)
    if not force_rerun:
        match = engine.db.find_matching_workflow_execution(workflow_id, payload_hash)
        if match and match.status in {"QUEUED", "RUNNING", "WAITING_APPROVAL", "COMPLETED", "CANCELLING"}:
            return _execution_to_response(match, is_deduplicated=True,
                message="Identical saved workflow execution reused.")
    user_context = getattr(request.state, "user", None)
    _require_new_shared_dispatch(engine, workflow)
    if use_queue:
        return await _queue_execution(engine.db, workflow, payload, "MANUAL", payload_hash, user_context)
    if background:
        return dispatch_local(engine, background_tasks, workflow, payload, payload_hash, user_context)
    try:
        execution = await asyncio.to_thread(
            engine.execute_workflow, workflow_id=workflow_id, trigger_type="MANUAL",
            trigger_payload=payload, user_context=user_context, payload_hash=payload_hash,
        )
        return _execution_to_response(execution, message="Workflow execution finished synchronously.")
    except (UnauthorizedUserDepartmentError, MCPGovernanceViolationError) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except BudgetExceededError as error:
        raise HTTPException(status_code=402, detail=str(error)) from error
    except ResourceBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/webhook/{webhook_token}", response_model=WorkflowExecutionResponse,
             status_code=status.HTTP_202_ACCEPTED)
async def trigger_webhook(
    webhook_token: str, request: Request,
    db: DatabaseManager = Depends(get_db_manager),
    engine: WorkflowEngine = Depends(get_workflow_engine),
):
    workflow = db.get_workflow_by_webhook_token(webhook_token)
    if not workflow:
        raise HTTPException(status_code=404, detail="Invalid or inactive webhook token")
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    policy = policy_for(workflow)
    if policy:
        from storage.workflow_resource_locks import enqueue_webhook
        if not isinstance(payload, dict):
            raise HTTPException(422, 'Resource-scoped webhooks require a JSON object.')
        try:
            key = policy.resource_key(payload)
            json.dumps(payload, allow_nan=False)
        except (ValueError, RecursionError) as error:
            raise HTTPException(422, 'Webhook input is invalid for the configured resource lock.') from error
        try:
            record, coalesced = enqueue_webhook(db, workflow, payload,
                compute_execution_hash(workflow.id, payload, revision=workflow.revision), key, policy.debounce_seconds)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return _execution_to_response(record, is_deduplicated=coalesced,
            message='Webhook payload coalesced into the queued run.' if coalesced else 'Webhook durably queued.')
    payload_hash = compute_execution_hash(workflow.id, payload, revision=workflow.revision)
    match = db.find_matching_workflow_execution(workflow.id, payload_hash)
    if match and match.status in {"QUEUED", "RUNNING", "WAITING_APPROVAL", "COMPLETED", "CANCELLING"}:
        return _execution_to_response(match, is_deduplicated=True,
            message="Duplicate webhook trigger reused an active/completed execution.")
    _require_new_shared_dispatch(engine, workflow)
    return await _queue_execution(db, workflow, payload, "WEBHOOK", payload_hash)
