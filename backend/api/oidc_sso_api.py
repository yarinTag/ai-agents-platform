"""Per-organization OIDC SSO configuration and diagnostic token verification API (AI-61)."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import get_db_manager
from backend.security import oidc_sso
from backend.security.identity import load_actor
from integrations.mcp_ssrf_guard import SSRFViolationError
from persistence import DatabaseManager

router = APIRouter()


class OidcConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = Field(..., min_length=1, max_length=2048)
    client_id: str = Field(..., min_length=1, max_length=256)
    jwks_uri: str = Field(..., min_length=1, max_length=2048)
    ca_bundle_pem: Optional[str] = Field(default=None, max_length=oidc_sso.MAX_CA_BUNDLE_BYTES)
    group_role_map: dict[str, str] = Field(default_factory=dict)
    jit_provisioning_enabled: bool = False
    allowed_domains: list[str] = Field(default_factory=list)
    enabled: bool = False


class VerifyOidcTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id_token: str = Field(..., min_length=1, max_length=oidc_sso.MAX_TOKEN_LENGTH)
    jwks: Optional[dict[str, Any]] = None
    clock_skew_seconds: int = Field(default=oidc_sso.DEFAULT_CLOCK_SKEW_SECONDS, ge=0, le=oidc_sso.MAX_CLOCK_SKEW_SECONDS)
    nonce: Optional[str] = Field(default=None, max_length=512)


def _require_admin_actor(request: Request, db: DatabaseManager):
    from backend.security.installation_oidc import configured
    from runtime.engine_boundary import connectivity
    if configured() or connectivity() == 'air_gapped':
        raise HTTPException(403, 'This installation uses operator-managed OIDC trust.')
    actor = getattr(request.state, "access_actor", None)
    if actor is None:
        if not getattr(request.state, "user", None):
            raise HTTPException(status_code=401, detail="Authentication required.")
        actor = load_actor(request, db)
    if not actor.admin:
        raise HTTPException(status_code=403, detail="Access forbidden: ORG_ADMIN privileges required.")
    return actor


@router.get("/config")
def get_oidc_config(
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    """Return the organization's OIDC SSO configuration without exposing private keys or secrets."""
    actor = _require_admin_actor(request, db)
    with db._get_connection() as conn:
        cfg = oidc_sso.get_oidc_config(conn, actor.organization_id)
    if cfg is None:
        return {
            "organization_id": actor.organization_id,
            "configured": False,
            "enabled": False,
        }
    return {**cfg, "configured": True}


@router.put("/config")
def put_oidc_config(
    body: OidcConfigUpdateRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    """Validate HTTPS/SSRF constraints and persist the organization's OIDC SSO configuration."""
    actor = _require_admin_actor(request, db)
    try:
        with db._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            saved = oidc_sso.save_oidc_config(
                conn,
                organization_id=actor.organization_id,
                issuer=body.issuer,
                client_id=body.client_id,
                jwks_uri=body.jwks_uri,
                ca_bundle_pem=body.ca_bundle_pem,
                group_role_map=body.group_role_map,
                jit_provisioning_enabled=body.jit_provisioning_enabled,
                allowed_domains=body.allowed_domains,
                enabled=body.enabled,
                updated_by=actor.user_id or "admin",
            )
            conn.commit()
    except (SSRFViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**saved, "configured": True}


@router.post("/verify-token")
def verify_oidc_token_endpoint(
    body: VerifyOidcTokenRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    """Dry-run verify an ID token against the organization's configured OIDC settings and JWKS."""
    actor = _require_admin_actor(request, db)
    with db._get_connection() as conn:
        cfg = oidc_sso.get_oidc_config(conn, actor.organization_id)
    if cfg is None:
        raise HTTPException(status_code=404, detail="OIDC SSO is not configured for this organization.")
    try:
        if body.jwks is not None:
            jwks = body.jwks
            jwks_source = "supplied"
        else:
            jwks = oidc_sso.fetch_jwks(cfg["jwks_uri"], ca_bundle_pem=cfg.get("ca_bundle_pem"))
            jwks_source = "remote"
        claims = oidc_sso.verify_oidc_id_token(
            body.id_token,
            jwks=jwks,
            issuer=cfg["issuer"],
            client_id=cfg["client_id"],
            clock_skew_seconds=body.clock_skew_seconds,
            require_nonce=body.nonce,
        )
        groups = claims.get("groups") if isinstance(claims.get("groups"), list) else []
        mapped_role = oidc_sso.map_groups_to_role(groups, cfg.get("group_role_map") or {}, default_role="MEMBER")
    except (SSRFViolationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except oidc_sso.OIDCVerificationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    email = claims.get("email")
    allowed_domains = cfg.get("allowed_domains") or []
    domain_allowed = (
        oidc_sso.email_domain_allowed(email, allowed_domains)
        if isinstance(email, str) and allowed_domains
        else (not allowed_domains)
    )
    return {
        "valid": True,
        "jwks_source": jwks_source,
        "sub": claims.get("sub"),
        "email": email,
        "email_verified": claims.get("email_verified"),
        "issuer": claims.get("iss"),
        "audience": claims.get("aud"),
        "exp": claims.get("exp"),
        "groups": groups,
        "mapped_role": mapped_role,
        "domain_allowed": domain_allowed,
        "jit_provisioning_enabled": cfg["jit_provisioning_enabled"],
    }
