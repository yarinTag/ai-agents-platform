"""Only expose routes with v5 authority and explicit public projections."""
from fastapi import APIRouter, Depends, HTTPException, Request

from backend.dependencies import get_db_manager
from backend.security import authenticate_request
from backend.security.identity import load_actor
from backend.security.request_policy import authorize_request
from .oidc_login import router as login
from .audit import router as audit
from .organizations_auth import get_current_user_profile
from .organizations_models import DepartmentResponse, UserResponse


def register(app):
    import os
    from backend.router_registry import _protect_routes
    routes = APIRouter()
    routes.include_router(login)
    routes.include_router(audit, prefix='/audit')
    if os.getenv('PLATFORM_RUNNER_PILOT_CONFIG'):
        from .runner_pilot import router as pilot
        routes.include_router(pilot)
    routes.get('/auth/me')(get_current_user_profile)

    def selected(request, db, department_id):
        actor = load_actor(request, db)
        if department_id:
            actor.require(department_id)
        return actor, department_id or actor.selected_department

    @routes.get('/agents')
    @routes.get('/agents/')
    def list_agents(request: Request, department_id: str | None = None, db=Depends(get_db_manager)):
        actor, dept = selected(request, db, department_id)
        rows = db.list_agents(actor.organization_id, actor.user_id, department_id=dept)
        fields = ('id', 'organization_id', 'department_id', 'name', 'description', 'model', 'created_at', 'updated_at')
        return [{k: row[k] for k in fields} for row in rows if not dept or row['department_id'] == dept]

    @routes.get('/workflows')
    @routes.get('/workflows/')
    def list_workflows(request: Request, department_id: str | None = None,
                       active_only: bool = False, db=Depends(get_db_manager)):
        actor, dept = selected(request, db, department_id)
        rows = db.list_workflows(actor.organization_id, actor.user_id, department_id=dept)
        fields = ('id', 'organization_id', 'department_id', 'name', 'description', 'revision', 'created_at', 'updated_at')
        return [{**{k: row[k] for k in fields}, 'is_active': bool(row['is_active'])} for row in rows
                if (not dept or row['department_id'] == dept) and (not active_only or row['is_active'])]

    @routes.get('/departments', response_model=list[DepartmentResponse])
    def list_departments(request: Request, db=Depends(get_db_manager)):
        actor = load_actor(request, db)
        return db.list_departments(actor.organization_id, actor.user_id, selected_department=actor.selected_department)

    @routes.get('/organizations/{org_id}/users', response_model=list[UserResponse])
    def list_organization_users(org_id: str, request: Request, db=Depends(get_db_manager)):
        actor = load_actor(request, db)
        if actor.organization_id != org_id or not actor.admin:
            raise HTTPException(403, 'Organization administrator required.')
        return db.list_users(org_id, actor.user_id)

    before = len(app.routes)
    app.include_router(routes, prefix='/api/v1',
                       dependencies=[Depends(authenticate_request), Depends(authorize_request)])
    for route in app.routes[before:]:
        _protect_routes(route)
