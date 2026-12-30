"""Automated Retrospectives & Governed Proposal Review API (Phase O1)."""
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import get_db_manager
from persistence import DatabaseManager
from storage import retrospectives as store
from workflows.retrospective_engine import (
    ForbiddenRetrospectiveTargetError,
    run_retrospective_analysis,
)

router = APIRouter()


def _actor_id(actor) -> str:
    return actor.user_id or f"service:{getattr(actor, 'service', None) or 'unknown'}"


class TriggerRetrospectiveRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_kind: Literal['PR_REVERT', 'PR_REVIEW', 'REGRESSION_FAILURE', 'WORKFLOW_FAILURE']
    source_id: str = Field(..., min_length=1, max_length=200)
    evidence_payload: dict[str, Any]
    target_kind: Literal['MEMORY', 'SKILL'] = 'MEMORY'
    target_ref: Optional[str] = Field(default=None, max_length=256)
    max_budget_usd: float = Field(default=0.05, ge=0.0, le=1.0)


class ReviewProposalRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    review_note: Optional[str] = Field(default=None, max_length=500)


@router.get('/proposals')
def list_retrospective_proposals(
    request: Request,
    department_id: str = Query(..., min_length=1),
    status: Optional[Literal['PROPOSED', 'APPROVED', 'REJECTED', 'EXPIRED']] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    try:
        with db._get_connection() as conn:
            return store.list_proposals(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                status=status,
                limit=limit,
            )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/proposals/{proposal_id}')
def get_retrospective_proposal(
    proposal_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    try:
        with db._get_connection() as conn:
            return store.get_proposal(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                proposal_id=proposal_id,
            )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/trigger', status_code=201)
def trigger_retrospective(
    body: TriggerRetrospectiveRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 2)
    if body.target_kind == 'MEMORY' and body.target_ref and body.target_ref.strip():
        resources = getattr(request.state, 'access_resources', None)
        if resources is not None:
            resources.require('project', body.target_ref.strip(), 1)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            res = run_retrospective_analysis(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                actor_id=_actor_id(actor),
                source_kind=body.source_kind,
                source_id=body.source_id,
                evidence_payload=body.evidence_payload,
                target_kind=body.target_kind,
                target_ref=body.target_ref,
                max_budget_usd=body.max_budget_usd,
            )
            conn.commit()
            return res
    except ForbiddenRetrospectiveTargetError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post('/proposals/{proposal_id}/approve')
def approve_retrospective_proposal(
    proposal_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    body: ReviewProposalRequest = Body(default_factory=ReviewProposalRequest),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            proposal = store.get_proposal(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                proposal_id=proposal_id,
            )
            if proposal['target_kind'] == 'MEMORY' and proposal.get('target_ref') and not actor.admin:
                conn.rollback()
                raise HTTPException(
                    403,
                    'Organization administrator access is required to promote proposals into project memories.',
                )
            res = store.approve_proposal(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                proposal_id=proposal_id,
                reviewer_id=_actor_id(actor),
                review_note=body.review_note,
            )
            conn.commit()
            return res
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/proposals/{proposal_id}/reject')
def reject_retrospective_proposal(
    proposal_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    body: ReviewProposalRequest = Body(default_factory=ReviewProposalRequest),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            res = store.reject_proposal(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                proposal_id=proposal_id,
                reviewer_id=_actor_id(actor),
                review_note=body.review_note,
            )
            conn.commit()
            return res
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
