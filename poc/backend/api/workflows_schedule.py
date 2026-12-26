"""Bind a saved workflow's UTC schedule to an authenticated manager."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from storage.records import WorkflowRevisionConflict
from storage.workflow_schedule import configure, read_schedule
from workflows.shared_run_admission import declares_shared_workspace
from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter(prefix='/{workflow_id}/schedule')


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    enabled: bool
    expected_revision: int = Field(ge=1)


def _eligible(workflow):
    return bool(workflow.is_active and workflow.department_id and not declares_shared_workspace(workflow))


def _status(db, workflow):
    schedule = read_schedule(db, workflow.id)
    enabled = bool(schedule and schedule['workflow_revision'] == workflow.revision and workflow.is_active)
    return {'revision': workflow.revision, 'cron_expression': workflow.cron_expression, 'enabled': enabled,
            'eligible': _eligible(workflow),
            'next_run_at': schedule['next_run_at'] if enabled else None,
            'last_status': schedule['last_status'] if enabled else None,
            'last_slot': schedule['last_slot'] if enabled else None}


@router.get('')
def get_workflow_schedule(workflow_id: str, request: Request, db=Depends(get_db_manager)):
    workflow = Resources(load_actor(request, db)).require('workflow', workflow_id, 1)
    return _status(db, workflow)


@router.put('')
def set_workflow_schedule(workflow_id: str, payload: ScheduleUpdate, request: Request, db=Depends(get_db_manager)):
    actor = load_actor(request, db)
    workflow = Resources(actor).require('workflow', workflow_id, 3)
    if not actor.user_id:
        raise HTTPException(403, 'Workflow schedule changes require a signed-in user.')
    next_run_at = None
    if payload.enabled:
        from ..scheduler.expressions import calculate_next_run, validate_cron_expression
        expression = workflow.cron_expression
        if not _eligible(workflow):
            raise HTTPException(409, 'Scheduling requires an active department workflow with an isolated workspace.')
        if not expression or len(expression.split()) != 5 or not validate_cron_expression(expression):
            raise HTTPException(422, 'Save a valid five-field UTC cron expression on the workflow first.')
        try:
            next_run_at = calculate_next_run(expression, datetime.now(timezone.utc))
        except ValueError as error:
            raise HTTPException(422, 'The cron expression has no valid next occurrence.') from error
    try:
        configure(db, workflow, actor.user_id, payload.expected_revision, next_run_at)
    except WorkflowRevisionConflict as error:
        raise HTTPException(409, str(error)) from error
    except PermissionError as error:
        raise HTTPException(403, str(error)) from error
    return _status(db, db.get_workflow(workflow.id) or workflow)
