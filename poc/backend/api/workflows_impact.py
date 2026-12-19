"""Scoped workflow publication outcomes from verified GitHub activity."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from workflows.impact_tracker import read_impact
from ..dependencies import get_db_manager
from ..security.resource_access import Resources
from .workflows_reliability import HOURS

router = APIRouter()


@router.get('/metrics/impact')
def get_workflow_impact(request: Request, response: Response, window: Literal['24h', '7d', '30d'] = '7d',
                        db=Depends(get_db_manager)):
    actor = request.state.access_actor
    if not actor.organization_id or not actor.allows():
        raise HTTPException(403, 'Workflow impact requires access to an organization.')
    resources = Resources(actor)
    end = int(datetime.now(timezone.utc).timestamp())
    groups = read_impact(db, actor.organization_id, end - HOURS[window] * 3600, end,
        visible=lambda row: resources.allows('execution', row['execution_id'])
        and resources.allows('connector', row['connector_id'])
        and (actor.admin or bool(db.get_department_mcp_access(row['department_id'], row['connector_id']))))
    response.headers['Cache-Control'] = 'private, no-store'
    return {'window': window, 'workflows': groups}
