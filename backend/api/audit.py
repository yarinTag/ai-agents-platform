"""
Audit logs and authentication status API endpoints.
Provides visibility into security events, task triggers, and access controls.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from storage.security_audit import read_security_audit
from typing import List, Optional, Dict, Any
from pydantic import BaseModel

from ..dependencies import get_db_manager
from ..security.auth import get_configured_api_key

router = APIRouter()


class AuditLogResponse(BaseModel):
    id: str
    action: str
    actor: str
    entity_type: str
    entity_id: str
    details: Optional[Dict[str, Any]] = None
    ip_address: Optional[str] = None
    correlation_id: Optional[str] = None
    timestamp: str


class AuthStatusResponse(BaseModel):
    configured: bool
    mode: str
    active_key_prefix: Optional[str] = None


@router.get("/status", response_model=AuthStatusResponse)
def get_auth_status(db_manager=Depends(get_db_manager)):
    """Check platform authentication configuration mode."""
    from ..security.installation_oidc import required
    if required(db_manager):
        return AuthStatusResponse(configured=True, mode='installation_oidc')
    key = get_configured_api_key()
    return AuthStatusResponse(
        configured=bool(key),
        mode="api_key_enforced" if key else "open_development",
        active_key_prefix=None
    )


@router.get("/logs", response_model=List[AuditLogResponse])
def list_audit_logs(
    request: Request, response: Response,
    limit: int = Query(100, ge=1, le=500),
    entity_type: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    actor: Optional[str] = Query(None),
    db_manager = Depends(get_db_manager)
):
    response.headers['Cache-Control'] = 'no-store'
    return _read(request, db_manager, limit=limit, entity_type=entity_type, action=action, actor=actor)


@router.post('/support-export')
def export_security_audit(request: Request, response: Response, limit: int = Query(100, ge=1, le=500),
                          db_manager=Depends(get_db_manager)):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Content-Disposition'] = 'attachment; filename="security-audit.json"'
    return _read(request, db_manager, export=True, limit=limit)


@router.post('/executions/{execution_id}/support-export')
def export_execution_support(execution_id: str, request: Request, response: Response,
                             db_manager=Depends(get_db_manager)):
    from storage.execution_support import export_execution
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Content-Disposition'] = 'attachment; filename="execution-support.json"'
    return _read(request, db_manager, reader=export_execution, execution=execution_id)


def _read(request, db, reader=read_security_audit, **options):
    actor = getattr(request.state, 'access_actor', None)
    if not actor or not actor.admin or not actor.user_id or actor.service:
        raise HTTPException(403, 'Personal administrator required.')
    try:
        return reader(db, actor.organization_id, actor.user_id, actor.selected_department, **options)
    except PermissionError:
        raise HTTPException(403, 'Audit access is no longer available.') from None
