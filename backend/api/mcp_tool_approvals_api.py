"""Enterprise remote MCP tool schema approval, drift detection and revocation API (AI-76)."""
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import get_db_manager
from persistence import DatabaseManager
from storage import mcp_tool_approvals as store

router = APIRouter()


class RecordSchemaRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_obj: dict[str, Any] = Field(..., alias='schema')


class ApproveSchemaRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_sha256: Optional[str] = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class RevokeSchemaRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reason: str = Field(default='', max_length=256)


def _connector_in_org(db: DatabaseManager, org_id: str, connector_id: str) -> None:
    conn_obj = db.get_mcp_connector(connector_id)
    if not conn_obj or getattr(conn_obj, 'organization_id', None) != org_id:
        raise HTTPException(404, 'MCP connector not found in this organization.')


@router.get('/connectors/{connector_id}/tool-approvals')
def list_mcp_tool_approvals(
    connector_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    _connector_in_org(db, actor.organization_id, connector_id)
    with db._get_connection() as conn:
        return store.list_tool_approvals(conn, org_id=actor.organization_id, connector_id=connector_id)


@router.post('/connectors/{connector_id}/tool-approvals/{tool_name}/record', status_code=201)
def record_mcp_tool_schema(
    connector_id: str,
    tool_name: str,
    body: RecordSchemaRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    _connector_in_org(db, actor.organization_id, connector_id)
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        result = store.record_discovered_tool(
            conn,
            org_id=actor.organization_id,
            connector_id=connector_id,
            tool_name=tool_name,
            schema_obj=body.schema_obj,
        )
        conn.commit()
    return result


@router.post('/connectors/{connector_id}/tool-approvals/{tool_name}/approve')
def approve_mcp_tool_schema(
    connector_id: str,
    tool_name: str,
    body: ApproveSchemaRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    _connector_in_org(db, actor.organization_id, connector_id)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = store.approve_tool_schema(
                conn,
                org_id=actor.organization_id,
                connector_id=connector_id,
                tool_name=tool_name,
                actor_id=actor.user_id or 'admin',
                expected_sha256=body.expected_sha256,
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/connectors/{connector_id}/tool-approvals/{tool_name}/revoke')
def revoke_mcp_tool_schema(
    connector_id: str,
    tool_name: str,
    body: RevokeSchemaRequest,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    actor = request.state.access_actor
    _connector_in_org(db, actor.organization_id, connector_id)
    try:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            result = store.revoke_tool_approval(
                conn,
                org_id=actor.organization_id,
                connector_id=connector_id,
                tool_name=tool_name,
                actor_id=actor.user_id or 'admin',
                reason=body.reason,
            )
            conn.commit()
            return result
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
