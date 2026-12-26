"""Agent Environments, Machine Profiles and Persistent Domain Continuity API (AI-57 / AI-68)."""
import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import get_db_manager
from persistence import DatabaseManager
from storage import agent_domains as store

router = APIRouter()


class CreateDomainRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    agent_id: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=120)
    project_id: Optional[str] = Field(default=None, max_length=120)


class FreezeDomainRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    frozen: bool


class QuarantineVersionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reason: str = Field(..., min_length=1, max_length=256)


@router.get('/profiles')
def list_environment_profiles(request: Request):
    """Return configured Runner machine profiles or explicit UNCONFIGURED metadata (no secrets)."""
    config_path = os.environ.get('PLATFORM_RUNNER_PROFILES_CONFIG', '').strip()
    if not config_path:
        return {
            'configured': False,
            'profiles': [
                {'name': 'Standard', 'cpu': '500m', 'memory': '512Mi', 'status': 'UNCONFIGURED'},
                {'name': 'Large', 'cpu': '1000m', 'memory': '1024Mi', 'status': 'UNCONFIGURED'},
                {'name': 'X-Large', 'cpu': '2000m', 'memory': '2048Mi', 'status': 'UNCONFIGURED'},
            ],
        }
    return {
        'configured': True,
        'profiles': [
            {'name': 'Standard', 'cpu': '500m', 'memory': '512Mi', 'status': 'PINNED'},
            {'name': 'Large', 'cpu': '1000m', 'memory': '1024Mi', 'status': 'PINNED'},
            {'name': 'X-Large', 'cpu': '2000m', 'memory': '2048Mi', 'status': 'PINNED'},
        ],
    }


@router.get('/domains')
def list_agent_domains(
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    with db._get_connection() as conn:
        return store.list_domains(conn, org_id=actor.organization_id, dept_id=department_id)


@router.post('/domains', status_code=201)
def create_agent_domain(
    body: CreateDomainRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        dom = store.create_domain(
            conn,
            org_id=actor.organization_id,
            dept_id=department_id,
            agent_id=body.agent_id,
            name=body.name,
            actor_id=actor.user_id or 'admin',
            project_id=body.project_id,
        )
        conn.commit()
    return dom


@router.get('/domains/{domain_id}/versions')
def list_agent_domain_versions(
    domain_id: str,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 1)
    try:
        with db._get_connection() as conn:
            return store.list_versions(conn, org_id=actor.organization_id, dept_id=department_id, domain_id=domain_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/domains/{domain_id}/freeze')
def set_agent_domain_freeze(
    domain_id: str,
    body: FreezeDomainRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            res = store.set_domain_frozen(
                conn, org_id=actor.organization_id, dept_id=department_id, domain_id=domain_id, frozen=body.frozen
            )
            conn.commit()
            return res
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/domains/{domain_id}/versions/{version}/quarantine')
def quarantine_agent_domain_version(
    domain_id: str,
    version: int,
    body: QuarantineVersionRequest,
    request: Request,
    department_id: str = Query(..., min_length=1),
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    actor.require(department_id, 3)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            res = store.quarantine_version(
                conn,
                org_id=actor.organization_id,
                dept_id=department_id,
                domain_id=domain_id,
                version=version,
                reason=body.reason,
                actor_id=actor.user_id or 'admin',
            )
            conn.commit()
            return res
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
