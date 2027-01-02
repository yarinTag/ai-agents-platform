"""Installation-only browser login. No caller-supplied key material, redirects or role claims."""
import http.client
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from backend.dependencies import get_db_manager
from backend.security import installation_oidc as oidc
from backend.security.tokens import create_access_token
from .organizations_models import AuthResponse

router = APIRouter(prefix='/auth/oidc')
COOKIE = '__Host-platform-oidc'


class Callback(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', hide_input_in_errors=True)
    state: str = Field(pattern=r'^oidc\.[A-Za-z0-9_-]{43}$')
    code: str = Field(min_length=1, max_length=4096)


@router.get('/status')
def installation_login_status(db=Depends(get_db_manager)):
    return {'enabled': oidc.required(db)}


def _profile(request, db):
    try:
        cfg = oidc.profile()
        oidc.check_identity(db, cfg)
    except (ValueError, OSError):
        raise HTTPException(503, 'Organization sign-in unavailable.') from None
    if request.headers.get('origin') != cfg.redirect_uri[:-1]:
        raise HTTPException(403, 'Sign-in origin denied.')
    return cfg


@router.post('/start')
def start_installation_login(request: Request, response: Response, db=Depends(get_db_manager)):
    cfg = _profile(request, db)
    url, cookie = oidc.begin(cfg)
    response.set_cookie(COOKIE, cookie, secure=True, httponly=True, samesite='lax', max_age=180, path='/')
    response.headers['Cache-Control'] = 'no-store'
    return {'authorization_url': url}


@router.post('/finish', response_model=AuthResponse)
def finish_installation_login(body: Callback, request: Request, response: Response, db=Depends(get_db_manager)):
    from .organizations_auth import _session_departments
    cfg = _profile(request, db)
    try:
        flow = oidc.consume(db, cfg, request.cookies.get(COOKIE), body.state)
        token = oidc.exchange(cfg, flow, body.code)
        user, expiry = oidc.resolve(db, cfg, flow, token)
        org = db.get_organization(cfg.organization_id)
        if not org:
            raise ValueError('Unknown tenant.')
    except (ValueError, OSError, http.client.HTTPException, TypeError, OverflowError):
        raise HTTPException(401, 'Organization sign-in failed. Start again.') from None
    memberships = [d for d in db.get_user_departments(user.id) if d.get('organization_id') == org.id]
    session = create_access_token(dict(sub=user.id, email=user.email, role=user.role, org_id=org.id,
        departments=[dict(id=d['department_id'], role=d['department_role']) for d in memberships],
        oidc_profile=cfg.digest(), exp=expiry))
    if isinstance(db, oidc.PostgresIdentityStore):
        db.audit_login(cfg, user.id)
    else:
        db.log_audit(action='oidc.login', actor=user.id, entity_type='organization', entity_id=org.id,
                     details={'installation': cfg.installation_id, 'revision': cfg.revision})
    response.delete_cookie(COOKIE, path='/', secure=True, httponly=True, samesite='lax')
    response.headers['Cache-Control'] = 'no-store'
    return AuthResponse(token=session, user=user.to_dict(), organization=org.to_dict(),
                        departments=_session_departments(db, user, memberships))
