"""Wait for changes to the persisted lifecycle of one authorized execution."""
import asyncio
import hashlib
import json
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter()
_ACTIVE = {"PENDING", "QUEUED", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "CANCELLING"}
_WAIT_SECONDS = 8
_CHECK_SECONDS = 2
_STREAM_SECONDS = 24
_CURSOR = r"^[a-f0-9]{64}$"


class WorkflowActivity(BaseModel):
    cursor: str
    active: bool


def _read_activity(request, db, execution_id):
    claims = getattr(request.state, "user", None) or {}
    expires = claims.get("exp")
    if not claims.get("service") and (not isinstance(expires, (int, float)) or time.time() >= expires):
        raise HTTPException(401, "The user session is no longer valid.")
    actor = load_actor(request, db)
    actor.require(level=1)
    resources = Resources(actor)
    execution = resources.require("execution", execution_id)

    with db._get_connection() as conn:
        steps = conn.execute(
            """SELECT s.id, s.status, s.task_run_id, s.started_at, s.completed_at,
                      s.input_tokens, s.output_tokens, s.cost_usd,
                      t.status, t.ended_at, t.input_tokens, t.output_tokens, t.cost_usd,
                      CASE WHEN json_valid(t.events) THEN json_array_length(t.events) ELSE 0 END
                 FROM workflow_step_runs AS s
                 LEFT JOIN task_runs AS t ON t.run_id = s.task_run_id
                WHERE s.execution_id = ?
                ORDER BY s.id""",
            (execution_id,),
        ).fetchall()
    for step in steps:
        if step["task_run_id"]:
            resources.require("task", step["task_run_id"])
    state = [
        execution_id, execution.status, execution.started_at, execution.completed_at,
        execution.total_input_tokens, execution.total_output_tokens, execution.total_cost_usd,
        [tuple(step) for step in steps],
    ]
    cursor = hashlib.sha256(json.dumps(state, default=str).encode()).hexdigest()
    return WorkflowActivity(cursor=cursor, active=execution.status in _ACTIVE)


@router.get("/executions/{execution_id}/activity", response_model=WorkflowActivity)
async def wait_for_execution_activity(
    execution_id: str,
    request: Request,
    response: Response,
    after: str | None = Query(None, pattern=_CURSOR),
    db=Depends(get_db_manager),
):
    """Return the current cursor, or wait briefly for it to change."""
    response.headers["Cache-Control"] = "no-store"
    deadline = time.monotonic() + _WAIT_SECONDS
    while True:
        activity = await asyncio.to_thread(_read_activity, request, db, execution_id)
        if activity.cursor != after or not activity.active or time.monotonic() >= deadline:
            return activity
        if await request.is_disconnected():
            return Response(status_code=204)
        await asyncio.sleep(min(_CHECK_SECONDS, max(0, deadline - time.monotonic())))


@router.get("/executions/{execution_id}/stream")
async def stream_execution_activity(
    execution_id: str,
    request: Request,
    last_event_id: str | None = Header(None, alias="Last-Event-ID", pattern=_CURSOR),
    db=Depends(get_db_manager),
):
    """Send authorized snapshots from durable execution state until the stream rotates."""
    initial = await asyncio.to_thread(_read_activity, request, db, execution_id)

    async def notifications():
        cursor = last_event_id
        activity = initial
        next_refresh = time.monotonic() + _WAIT_SECONDS
        deadline = time.monotonic() + _STREAM_SECONDS
        while not await request.is_disconnected():
            now = time.monotonic()
            if cursor != activity.cursor or not activity.active or now >= next_refresh:
                yield f"id: {activity.cursor}\nevent: activity\ndata: {activity.model_dump_json()}\n\n"
                cursor = activity.cursor
                next_refresh = now + _WAIT_SECONDS
            if not activity.active or now >= deadline:
                return
            await asyncio.sleep(min(_CHECK_SECONDS, max(0, deadline - time.monotonic())))
            try:
                activity = await asyncio.to_thread(_read_activity, request, db, execution_id)
            except HTTPException as error:
                if error.status_code in (401, 403, 404):
                    yield f'event: access_revoked\ndata: {{"status":{error.status_code}}}\n\n'
                    return
                raise

    return StreamingResponse(
        notifications(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
