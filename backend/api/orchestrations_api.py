"""Cross-workflow orchestration definitions and SDLC pipeline runs API (Phase O2)."""
from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import get_db_manager
from persistence import DatabaseManager
from storage import orchestrations as store
from workflows import orchestration_coordinator as coordinator

router = APIRouter()
OrchestrationStatus = Literal[
    'REPORTED', 'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED',
    'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED',
]
StageOutcome = Literal['SUCCEEDED', 'FAILED', 'BUDGET_EXCEEDED']


def _actor_id(actor) -> str:
    return actor.user_id or f"service:{getattr(actor, 'service', None) or 'unknown'}"


class StageSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(..., min_length=1, max_length=120)
    workflow_id: Optional[str] = Field(default=None, max_length=128)
    workflow_revision: Optional[int] = Field(default=None, ge=1)
    run_status: Optional[str] = Field(default=None, max_length=40)
    requires_approval: bool = False
    ticket_state_id: Optional[str] = Field(default=None, max_length=128)


class CreateDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default='', max_length=500)
    stages: list[StageSpec] = Field(..., min_length=1, max_length=20)


class ReviseDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(..., ge=1)
    stages: list[StageSpec] = Field(..., min_length=1, max_length=20)
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=500)


class CreateRunRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    definition_id: str = Field(..., min_length=1, max_length=128)
    idempotency_key: str = Field(..., min_length=1, max_length=256)
    source_provider: str = Field(default='manual', max_length=40)
    external_ticket_id: Optional[str] = Field(default=None, max_length=128)
    ticket_title: str = Field(default='', max_length=512)
    context: Optional[dict[str, Any]] = None
    definition_revision: Optional[int] = Field(default=None, ge=1)


class AdvanceRunRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    stage_index: int = Field(..., ge=0)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    outcome: StageOutcome
    artifact_manifest: Optional[list[dict[str, Any]]] = None
    output_summary: Optional[dict[str, Any]] = None


class CancelRunRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reason: str = Field(default='', max_length=500)


@router.get('/definitions')
def list_orchestration_definitions(
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    with db._get_connection() as conn:
        return store.list_definitions(conn, org_id=actor.organization_id, dept_id=department_id)


@router.post('/definitions', status_code=201)
def create_orchestration_definition(
    body: CreateDefinitionRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = store.create_definition(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                name=body.name,
                description=body.description,
                stages=[s.model_dump() for s in body.stages],
                actor_id=_actor_id(actor),
            )
            conn.commit()
            return result
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/definitions/{definition_id}/revisions')
def revise_orchestration_definition(
    definition_id: str,
    body: ReviseDefinitionRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = store.revise_definition(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                definition_id=definition_id,
                expected_revision=body.expected_revision,
                stages=[s.model_dump() for s in body.stages],
                actor_id=_actor_id(actor),
                name=body.name,
                description=body.description,
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get('/runs')
def list_orchestration_runs(
    request: Request,
    department_id: str = Query(..., min_length=1),
    status: Optional[OrchestrationStatus] = Query(default=None),
    definition_id: Optional[str] = Query(default=None, max_length=128),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    with db._get_connection() as conn:
        return store.list_runs(
            conn,
            org_id=actor.organization_id,
            dept_id=department_id,
            status=status,
            definition_id=definition_id,
        )


@router.post('/runs', status_code=201)
def create_orchestration_run(
    body: CreateRunRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 2)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = coordinator.start_orchestration_run(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                definition_id=body.definition_id,
                idempotency_key=body.idempotency_key,
                actor_id=_actor_id(actor),
                source_provider=body.source_provider,
                external_ticket_id=body.external_ticket_id,
                ticket_title=body.ticket_title,
                context=body.context,
                definition_revision=body.definition_revision,
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get('/runs/{orchestration_run_id}')
def get_orchestration_run(
    orchestration_run_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    try:
        with db._get_connection() as conn:
            return store.get_run(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                run_id=orchestration_run_id,
            )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/runs/{orchestration_run_id}/advance')
def advance_orchestration_run(
    orchestration_run_id: str,
    body: AdvanceRunRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 2)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = coordinator.handle_stage_completion(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                run_id=orchestration_run_id,
                stage_index=body.stage_index,
                workflow_execution_id=body.workflow_execution_id,
                outcome=body.outcome,
                artifact_manifest=body.artifact_manifest,
                output_summary=body.output_summary,
                actor_id=_actor_id(actor),
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/runs/{orchestration_run_id}/approve')
def approve_orchestration_run(
    orchestration_run_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = coordinator.approve_and_resume(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                run_id=orchestration_run_id,
                actor_id=_actor_id(actor),
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/runs/{orchestration_run_id}/cancel')
def cancel_orchestration_run(
    orchestration_run_id: str,
    body: CancelRunRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 2)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = store.cancel_run(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                run_id=orchestration_run_id,
                reason=body.reason,
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
