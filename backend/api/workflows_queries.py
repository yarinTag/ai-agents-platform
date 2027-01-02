from fastapi import APIRouter, HTTPException, Depends, status, Request, Query

from typing import List, Optional

import uuid

import logging
from subprocess import TimeoutExpired

from ..dependencies import get_db_manager, get_workflow_engine, DatabaseManager

from ..security import get_authorized_scope
from ..security.identity import load_actor
from ..security.resource_access import Resources

from workflows.parser import validate_workflow_definition
from runtime.tool_activity import project_tool_activity

from .workflows_models import WorkflowExecutionResponse, EvaluationRequest, SharedPublicationReconciliation
from .workflows_mapping import _check_workflow_scope, _execution_to_response
from .workflows_tool_activity import RECENT_STEP_EVENTS, project_step_event, step_history_anchor
from .workflows_controls import execution_controls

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


def _request_resources(request, db):
    return getattr(request.state, 'access_resources', None) or Resources(load_actor(request, db))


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
        visible.append((record, wf))
    from storage.shared_workflow_runs import shared_execution_ids
    shared_ids = shared_execution_ids(db, [record.id for record, _ in visible])
    resources = _request_resources(request, db)
    responses = []
    for record, workflow in visible:
        response = _with_notification_status(db, record)
        response.can_cancel, response.can_rerun = execution_controls(resources, record, workflow)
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
        from storage.workspace_effects import evidence
        for step in step_runs:
            effect = evidence(conn, execution_id, step.get('task_run_id'), step['step_key'])
            if effect:
                step['publication'] = {key: effect[key] for key in ('operation_id', 'push', 'draft', 'branch_creation')}
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_domain_attempts'").fetchone():
            bindings = {row['step_run_id']: dict(row) for row in conn.execute("""
                SELECT b.step_run_id, b.domain_id, b.epoch, b.base_version, b.promoted_version, b.state
                FROM workflow_domain_attempts b JOIN agent_domains d ON d.domain_id=b.domain_id
                JOIN workflow_step_runs s ON s.id=b.step_run_id AND s.execution_id=b.execution_id
                    AND s.task_run_id=b.task_id AND s.agent_id=d.agent_id
                WHERE b.execution_id=? AND d.organization_id=? AND d.department_id=?
            """, (execution_id, wf.organization_id, exec_record.department_id))}
            for step in step_runs:
                if step['id'] in bindings:
                    step['agent_domain'] = bindings[step['id']]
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
        step["earlier_event_anchor"] = step_history_anchor(execution_id, step['id'], task, older_count + 1) if older_count else None
        step["has_earlier_tool_activity"] = bool(older_count and any(map(project_tool_activity, events[:older_count])))
        step["error"] = step.get("error_message") or (task.error if task else None)
        step["task_status"] = task.status.value if task else None
    resources = _request_resources(request, db)
    actor = resources.actor
    resources.require("execution", execution_id)
    from integrations.tool_scopes import execution_context
    from .workflow_run_audit import execution_audit
    from .workflow_run_graph import execution_graph
    from .workflow_shared_workspace_evidence import shared_workspace_evidence
    from storage.shared_workflow_runs import shared_run_recovery_status
    response = _with_notification_status(db, exec_record, step_runs=step_runs)
    response.can_cancel, response.can_rerun = execution_controls(resources, exec_record, wf)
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


@router.get('/executions/{execution_id}/steps/{step_id}/publication/patch')
def download_workspace_patch(execution_id: str, step_id: str, request: Request,
                             db: DatabaseManager = Depends(get_db_manager)):
    from fastapi import Response
    from integrations.workspace_reconciliation import retained_patch
    from integrations.tool_definitions import ToolAccessError
    actor = load_actor(request,db)
    execution = _get_scoped_execution(execution_id,request,db)

    def authorize():
        current = load_actor(request,db)
        run = Resources(current).require('execution',execution_id,3)
        if (not current.user_id or current.service or current.user_id!=actor.user_id
                or current.organization_id!=actor.organization_id or not run.department_id
                or run.department_id!=execution.department_id
                or run.status not in _RECONCILABLE_STATUSES | {'COMPLETED'}):
            raise HTTPException(403,'Personal manager access to a stopped run required.')
        current.require(run.department_id,3)

    try:
        patch,digest = retained_patch(db,execution_id,step_id,actor,authorize)
    except (ValueError,ToolAccessError,OSError,PermissionError):
        raise HTTPException(404,'Retained patch unavailable in this scope.') from None
    db.log_audit(action='workflow.publication.patch',actor=actor.user_id,
                 entity_type='workflow_execution',entity_id=execution_id,
                 details={'step_id':step_id,'sha256':digest,'bytes':len(patch)},
                 ip_address=request.client.host if request.client else None)
    return Response(content=patch,media_type='application/octet-stream',headers={
        'Content-Disposition':f'attachment; filename="{digest}.patch"',
        'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','X-Patch-SHA256':digest})


@router.post('/executions/{execution_id}/steps/{step_id}/publication/reconcile')
def reconcile_workspace_publication(execution_id: str, step_id: str, request: Request,
                                    db: DatabaseManager = Depends(get_db_manager)):
    from integrations.workspace_reconciliation import reconcile
    from integrations.tool_definitions import ToolAccessError
    actor = load_actor(request, db)
    execution = _get_scoped_execution(execution_id, request, db)

    def authorize():
        current = load_actor(request, db)
        run = Resources(current).require('execution', execution_id, 3)
        if (not current.user_id or current.user_id != actor.user_id or current.organization_id != actor.organization_id
                or not run.department_id or run.department_id != execution.department_id):
            raise HTTPException(403, 'Reconciliation requires a personal manager.')
        current.require(run.department_id, 3)
        if run.status not in _RECONCILABLE_STATUSES | {'COMPLETED'}:
            raise HTTPException(409, 'Reconcile only after the execution has stopped.')

    def audit(outcome):
        db.log_audit(action='workflow.publication.reconcile', actor=actor.user_id,
                     entity_type='workflow_execution', entity_id=execution_id,
                     details={'step_id': step_id, 'outcome': outcome},
                     ip_address=request.client.host if request.client else None)

    authorize()
    audit('STARTED')
    try:
        state = reconcile(db, execution_id, step_id, actor, authorize)
    except HTTPException:
        audit('DENIED')
        raise
    except (ValueError, ToolAccessError, OSError, PermissionError) as exc:
        audit('UNRESOLVED')
        raise HTTPException(409, 'Publication outcome could not be verified.') from exc
    audit(state)
    return {'state': state}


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

