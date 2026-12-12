"""Scoped, paged replay of persisted Direct API tool observations."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from runtime.tool_activity import retain_tool_activity
from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter()


@router.get('/executions/{execution_id}/steps/{step_id}/tool-activity')
def get_workflow_tool_activity(
    execution_id: str,
    step_id: str,
    request: Request,
    response: Response,
    after: int | None = Query(None, ge=0),
    before: int | None = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=200),
    db=Depends(get_db_manager),
):
    if after is not None and before is not None:
        raise HTTPException(422, 'Use either after or before.')
    resources = Resources(load_actor(request, db))
    resources.require('execution', execution_id)
    with db._get_connection() as conn:
        step = conn.execute(
            'SELECT task_run_id FROM workflow_step_runs WHERE id=? AND execution_id=?',
            (step_id, execution_id),
        ).fetchone()
    if not step:
        raise HTTPException(404, 'Step not found in this execution.')
    task = resources.require('task', step['task_run_id']) if step['task_run_id'] else None
    events = retain_tool_activity(task.events) if task else []
    total = len(events)
    if (after is not None and after > total) or (before is not None and before > total + 1):
        raise HTTPException(409, 'The event position is outside this step history.')
    if after is not None:
        start, end = after, min(after + limit, total)
    else:
        end = total if before is None else before - 1
        start = max(0, end - limit)
    response.headers['Cache-Control'] = 'no-store'
    return {
        'events': [dict(event, seq=seq) for seq, event in enumerate(events[start:end], start + 1)],
        'before': start + 1 if start > 0 and end > start else None,
        'after': end if end < total else None,
    }
