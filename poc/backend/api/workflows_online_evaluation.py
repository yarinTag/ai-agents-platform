"""Scoped model evaluation and comparable revision cohorts for the Workflow hub."""
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from storage.workflow_online_evaluations import candidates
from workflows.evaluator import compare_workflow, evaluate_one, evidence, judge_selection
from ..dependencies import get_db_manager, get_optional_runtime_adapter
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter()


class EvaluationSample(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revisions: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=2)
    sample_size: int = Field(default=1, ge=1, le=3)

    @field_validator('revisions')
    @classmethod
    def distinct(cls, values):
        if len(set(values)) != len(values):
            raise ValueError('Choose distinct workflow revisions.')
        return values


@router.get('/{workflow_id}/online-evaluations')
def get_workflow_online_evaluations(workflow_id: str, request: Request, response: Response,
                                    db=Depends(get_db_manager)):
    actor = request.state.access_actor
    resources = Resources(actor)
    resources.require('workflow', workflow_id)
    response.headers['Cache-Control'] = 'private, no-store'
    return compare_workflow(db, actor.organization_id, workflow_id, lambda run: resources.allows('execution', run))


@router.post('/{workflow_id}/online-evaluations')
def sample_workflow_online_evaluations(workflow_id: str, body: EvaluationSample, request: Request,
                                       response: Response, db=Depends(get_db_manager),
                                       runtime=Depends(get_optional_runtime_adapter)):
    actor = load_actor(request, db)
    if not actor.user_id:
        raise HTTPException(403, 'A personal workflow manager is required for evaluation.')
    resources = Resources(actor)
    resources.require('workflow', workflow_id, 3)
    if runtime is None:
        raise HTTPException(503, 'The evaluation runtime is unavailable.')
    try:
        selected, price = judge_selection(runtime, actor.organization_id)
    except (KeyError, TypeError, AttributeError, ValueError):
        raise HTTPException(409, 'Configure a priced Direct API judge for this organization.') from None

    def authorized(run):
        try:
            current = load_actor(request, db)
            expiry = (getattr(request.state, 'user', None) or {}).get('exp')
            scope = Resources(current)
            return (current.user_id == actor.user_id and current.organization_id == actor.organization_id
                    and isinstance(expiry, (int, float)) and time.time() < expiry
                    and scope.allows('workflow', workflow_id, 3) and scope.allows('execution', run, 3))
        except HTTPException:
            return False

    outcomes = {'scored': 0, 'existing': 0, 'failed': 0, 'ineligible': 0}
    for revision in body.revisions:
        attempted = 0
        for pinned in candidates(db, actor.organization_id, workflow_id, revision, judge=selected):
            if not resources.allows('execution', pinned['execution_id'], 3):
                continue
            if pinned['already_recorded']:
                outcomes['existing'] += 1
                continue
            try:
                prepared = evidence(db, pinned)
            except (ValueError, TypeError, KeyError):
                outcomes['ineligible'] += 1
                continue

            def authorized_run(run=pinned['execution_id']):
                return authorized(run)

            state = evaluate_one(db, runtime, pinned, prepared, selected, price, actor.user_id, authorized_run)
            outcomes[state] += 1
            if state in ('existing', 'ineligible'):
                continue
            attempted += 1
            if attempted == body.sample_size:
                break
    response.headers['Cache-Control'] = 'private, no-store'
    return outcomes
