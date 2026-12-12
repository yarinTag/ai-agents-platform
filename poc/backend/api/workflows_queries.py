from fastapi import APIRouter, HTTPException, Depends, status, Request, Query

from typing import List, Optional

import uuid

import logging
from subprocess import TimeoutExpired

from ..dependencies import get_db_manager, get_workflow_engine, DatabaseManager

from ..security import get_authorized_scope

from workflows.parser import validate_workflow_definition
from runtime.tool_activity import project_tool_activity

from .workflows_models import WorkflowExecutionResponse, EvaluationRequest, SharedPublicationReconciliation
from .workflows_mapping import _check_workflow_scope, _execution_to_response
from .workflows_tool_activity import RECENT_STEP_EVENTS, project_step_event
from .workflows_controls import RERUN_SOURCE_STATUSES, permits_active_cancellation

logger = logging.getLogger(__name__)
router = APIRouter()
_validated_definition = validate_workflow_definition
_RECONCILABLE_STATUSES = {'FAILED', 'CANCELLED'}


def _with_notification_status(db, record, **overrides):
    from integrations.tool_scopes import execution_context
    from .workflow_costs import execution_costs
    context = execution_context(db, record.id) or {}
    summary, steps = execution_costs(db, record.id)
    for step in overrides.get('step_runs', []):
        step.update(steps.get(step['id'], {}))
    response = _execution_to_response(record, notification_error=context.get('notification_error'), **overrides)
    response.cost_summary = summary
    return response

def _get_scoped_execution(execution_id: str, request: Request, db: DatabaseManager):
    """Authorize both the current workflow owner and execution department."""
    execution = db.get_workflow_execution(execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")
    workflow = db.get_workflow(execution.workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Execution not found")
    scope = get_authorized_scope(request, db)
    org_id = scope.get("org_id")
    if org_id:
        if getattr(workflow, "organization_id", None) != org_id:
            raise HTTPException(status_code=404, detail="Execution not found")
        if not scope["is_org_admin"]:
            allowed_departments = scope.get("department_ids") or []
            required_departments = {
                department_id for department_id in
                (workflow.department_id, execution.department_id) if department_id
            }
            if not required_departments.issubset(set(allowed_departments)):
                raise HTTPException(status_code=403, detail="Not authorized to access execution in this department")
    _check_workflow_scope(workflow, scope)
    return execution

@router.get("/executions", response_model=List[WorkflowExecutionResponse])
def list_executions(
    request: Request,
    workflow_id: Optional[str] = Query(None),
    department_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: DatabaseManager = Depends(get_db_manager)
):
    """List recent workflow executions with filtering."""
    records = db.list_workflow_executions(
        workflow_id=workflow_id,
        department_id=department_id,
        status=status,
        limit=limit
    )
    visible = []
    for record in records:
        wf = db.get_workflow(record.workflow_id)
        if not wf:
            continue
        try:
            _get_scoped_execution(record.id, request, db)
        except HTTPException:
            continue
        visible.append(record)
    from storage.shared_workflow_runs import shared_execution_ids
    shared_ids = shared_execution_ids(db, [record.id for record in visible])
    responses = []
    for record in visible:
        response = _with_notification_status(db, record)
        if record.id in shared_ids:
            response.sandbox_path = None
        responses.append(response)
    return responses

@router.get("/executions/{execution_id}", response_model=WorkflowExecutionResponse)
def get_execution_status(
    execution_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager)
):
    """Get full status and token/cost metrics of a workflow execution."""
    exec_record = _get_scoped_execution(execution_id, request, db)
    if not exec_record:
        raise HTTPException(status_code=404, detail="Execution not found")

    wf = db.get_workflow(exec_record.workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    with db._get_connection() as conn:
        step_runs = [dict(row) for row in conn.execute(
            "SELECT * FROM workflow_step_runs WHERE execution_id = ? ORDER BY started_at, step_key, id",
            (execution_id,)
        ).fetchall()]
    attempts = {}
    for step in step_runs:
        task = db.get_task_run(step["task_run_id"]) if step.get("task_run_id") else None
        if task:
            key = step["step_key"]
            attempts[key] = attempts.get(key, 0) + 1
            step["attempt"] = attempts[key]
        from .workflow_pr_evidence import step_pr_evidence
        step["pr_evidence"] = step_pr_evidence(db, step, wf.organization_id)
        events = task.events if task else []
        step["events"] = [project_step_event(event) for event in events[-RECENT_STEP_EVENTS:]]
        older_count = max(0, len(events) - RECENT_STEP_EVENTS)
        step["earlier_event_cursor"] = older_count + 1 if older_count else None
        step["has_earlier_tool_activity"] = bool(older_count and any(map(project_tool_activity, events[:older_count])))
        step["error"] = task.error if task else None
        step["task_status"] = task.status.value if task else None
    from ..security.identity import load_actor
    from ..security.resource_access import Resources
    actor = getattr(request.state, "access_actor", None) or load_actor(request, db)
    resources = getattr(request.state, "access_resources", None) or Resources(actor)
    resources.require("execution", execution_id)
    from integrations.tool_scopes import execution_context
    from .workflow_run_audit import execution_audit
    from .workflow_run_graph import execution_graph
    from .workflow_shared_workspace_evidence import shared_workspace_evidence
    from storage.shared_workflow_runs import shared_run_recovery_status
    response = _with_notification_status(db, exec_record, step_runs=step_runs)
    can_operate = resources.allows("execution", execution_id, 2)
    can_cancel_session = False
    if can_operate and exec_record.status == 'WAITING_INPUT':
        from storage.workflow_agent_sessions import cancellable_session
        with db._get_connection() as conn:
            can_cancel_session = cancellable_session(conn, execution_id) is not None
    response.can_cancel = can_operate and (
        exec_record.status in ('PENDING', 'QUEUED')
        or (exec_record.status == 'RUNNING' and permits_active_cancellation(wf))
        or can_cancel_session
    )
    response.can_rerun = can_operate and exec_record.trigger_type == 'MANUAL' and exec_record.status in RERUN_SOURCE_STATUSES
    context = execution_context(db, execution_id) or {}
    response.run_audit = execution_audit(db, exec_record, actor.organization_id, context)
    response.run_graph = execution_graph(db, exec_record, actor.organization_id,
                                         response.run_audit['workflow_revision'], context)
    response.shared_workspace = shared_workspace_evidence(db, exec_record, actor.organization_id)
    manager = bool(actor.user_id and exec_record.department_id and wf.department_id == exec_record.department_id
                   and actor.allows(exec_record.department_id, 3))
    recovery = shared_run_recovery_status(db, exec_record, actor.organization_id)
    response.can_recover_shared_workspace = manager and recovery is True
    if recovery is not None or response.shared_workspace is not None:
        response.sandbox_path = None
    if response.shared_workspace is not None:
        publication = response.shared_workspace.publication
        response.can_reconcile_shared_publication = bool(
            manager and exec_record.status in _RECONCILABLE_STATUSES and publication
            and publication.state in ('PUSH_IN_FLIGHT', 'PR_IN_FLIGHT')
        )
    return response


@router.post('/executions/{execution_id}/shared-publication/reconcile',
             response_model=SharedPublicationReconciliation)
def reconcile_shared_workflow_publication(execution_id: str, request: Request,
                                          db: DatabaseManager = Depends(get_db_manager)):
    """Read remote GitHub evidence for an ended execution under a personal manager."""
    from ..security.identity import load_actor
    from ..security.resource_access import Resources
    from integrations.shared_workspace_publish import reconcile_shared_publication

    execution = _get_scoped_execution(execution_id, request, db)
    actor = load_actor(request, db)

    def authorize_operator():
        current = load_actor(request, db)
        run = Resources(current).require('execution', execution_id, 3)
        if current.user_id != actor.user_id or not current.user_id or current.organization_id != actor.organization_id:
            raise HTTPException(403, 'Shared publication reconciliation requires a personal manager.')
        if not run.department_id or run.department_id != execution.department_id:
            raise HTTPException(403, 'The shared execution has no current department scope.')
        current.require(run.department_id, 3)
        if run.status not in _RECONCILABLE_STATUSES:
            raise HTTPException(409, 'Reconcile only after the execution has stopped.')

    authorize_operator()
    controller = get_workflow_engine().shared_workspace_controller
    if controller is None or controller.db is not db:
        raise HTTPException(503, 'Shared publication reconciliation is unavailable on this server.')
    ip_address = request.client.host if request.client else None

    def audit(outcome):
        db.log_audit(action='workflow.shared-publication.reconcile', actor=actor.user_id,
                     entity_type='workflow_execution', entity_id=execution_id,
                     details={'outcome': outcome}, ip_address=ip_address)

    audit('STARTED')
    try:
        state = reconcile_shared_publication(controller, execution_id, actor.organization_id,
                                             authorize_operator=authorize_operator)
    except HTTPException:
        audit('DENIED')
        raise
    except (ValueError, OSError) as exc:
        audit('UNRESOLVED')
        raise HTTPException(409, 'GitHub did not confirm the saved publication outcome.') from exc
    audit(state)
    return SharedPublicationReconciliation(state=state)


@router.post('/executions/{execution_id}/shared-workspace/recover')
def recover_shared_workflow_workspace(execution_id: str, request: Request,
                                      db: DatabaseManager = Depends(get_db_manager)):
    """Recover an interrupted execution only after acquiring the owning run lock."""
    from ..security.identity import load_actor
    from ..security.resource_access import Resources
    from integrations.shared_workspace_recovery import recover_stopped_workspace

    execution = _get_scoped_execution(execution_id, request, db)
    actor = load_actor(request, db)

    def authorize_operator():
        current = load_actor(request, db)
        run = Resources(current).require('execution', execution_id, 3)
        if not current.user_id or current.user_id != actor.user_id or current.organization_id != actor.organization_id:
            raise HTTPException(403, 'Shared workspace recovery requires a personal manager.')
        if not run.department_id or run.department_id != execution.department_id:
            raise HTTPException(403, 'Shared workspace recovery requires its original department scope.')
        current.require(run.department_id, 3)

    authorize_operator()
    controller = get_workflow_engine().shared_workspace_controller
    if controller is None or controller.db is not db:
        raise HTTPException(503, 'Shared workspace recovery is unavailable on this server.')
    ip_address = request.client.host if request.client else None

    def audit(outcome):
        db.log_audit(action='workflow.shared-workspace.recover', actor=actor.user_id,
                     entity_type='workflow_execution', entity_id=execution_id,
                     details={'outcome': outcome}, ip_address=ip_address)

    audit('STARTED')
    try:
        recover_stopped_workspace(controller, execution_id, actor.organization_id,
                                  authorize_operator=authorize_operator)
    except HTTPException:
        audit('DENIED')
        raise
    except (ValueError, OSError, TimeoutExpired) as exc:
        audit('UNRESOLVED')
        raise HTTPException(409, 'The shared workspace is active or its cleanup remains unconfirmed.') from exc
    audit('RELEASED')
    return {'state': 'RELEASED'}

@router.post("/executions/{execution_id}/evaluate", status_code=status.HTTP_201_CREATED)
def evaluate_execution(
    execution_id: str,
    req: EvaluationRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager)
):
    """Submit human review, rating, and lessons learned for self-improvement."""
    exec_record = _get_scoped_execution(execution_id, request, db)
    if not exec_record:
        raise HTTPException(status_code=404, detail="Execution not found")

    eval_id = f"eval_{uuid.uuid4().hex[:10]}"
    db.save_run_evaluation(
        id=eval_id,
        execution_id=execution_id,
        workflow_id=exec_record.workflow_id,
        rating=req.rating,
        feedback_notes=req.feedback_notes,
        lessons_extracted=req.lessons_extracted
    )
    return {"status": "SUCCESS", "evaluation_id": eval_id}

