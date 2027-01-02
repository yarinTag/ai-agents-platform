"""Agent Environments, Machine Profiles and Persistent Domain Continuity API (AI-57 / AI-68)."""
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
    from workflows.runner_admission import configured_runner_profiles, RunnerAdmissionUnavailable
    sizes = ('Standard', 'Large', 'X-Large')
    try:
        config = configured_runner_profiles()
    except RunnerAdmissionUnavailable:
        return {'configured': False, 'profiles': [
            {'name': name, 'cpu': '—', 'memory': '—', 'status': 'UNCONFIGURED'} for name in sizes]}
    profiles = []
    for name in sizes:
        profile = config.profiles.for_size(name)
        profiles.append({'name': name, 'cpu': f'{profile.cpu_millis}m',
                         'memory': f'{profile.memory_mib}Mi', 'status': 'PINNED'})
    return {'configured': True, 'profiles': profiles}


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
        if not body.name.strip():
            raise HTTPException(422, 'Domain name is required.')
        if not conn.execute('SELECT 1 FROM agents WHERE id=? AND organization_id=? AND department_id=?',
                            (body.agent_id, actor.organization_id, department_id)).fetchone():
            raise HTTPException(404, 'Agent not found in this department.')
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
