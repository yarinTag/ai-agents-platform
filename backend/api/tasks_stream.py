"""Authorized replay of task events from the checkpointed execution log."""
import asyncio
import hashlib
import json
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from ..dependencies import TaskStatus, get_db_manager, get_optional_runtime_adapter
from ..security import get_current_org_id
from ..security.identity import load_actor
from ..security.resource_access import Resources
from ..security.response_policy import sanitize
from .tasks_mapping import task_run_to_response


router = APIRouter()
_active_connections = {}
_CURSOR_PATTERN = r"^[1-9][0-9]{0,8}:[a-f0-9]{64}$"
_CHECK_INTERVAL = 0.5
_HEARTBEAT_INTERVAL = 15
_BATCH_SIZE = 64
_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
_NAMED_EVENTS = {"result", "error", "end_of_output"}


def _authorized_task(request, db, run_id, conversation_id):
    claims = getattr(request.state, "user", None) or {}
    expiry = claims.get("exp")
    if not claims.get("service") and (not isinstance(expiry, (int, float)) or time.time() >= expiry):
        raise HTTPException(401, "The user session is no longer valid.")
    actor = load_actor(request, db)
    actor.require(level=1)
    run = Resources(actor).require("task", run_id)
    if conversation_id is not None:
        conversation = db.get_conversation(conversation_id)
        if (not conversation or conversation["task_id"] != run_id or conversation["agent_id"] != run.agent_id
                or conversation.get("project_id") not in (None, run.project_id)):
            raise HTTPException(404, "Conversation task not found in the authorized scope.")
    return run


def _resume_task_stream(request, db, run_id, conversation_id, sequence, last_event_id):
    run = _authorized_task(request, db, run_id, conversation_id)
    if sequence > len(run.events):
        raise HTTPException(409, "The event cursor is stale. Reopen the stream from sequence zero.")
    digest = _task_digest(run, conversation_id)
    for event in run.events[:sequence]:
        _advance(digest, event)
    if last_event_id and last_event_id != f"{sequence}:{digest.hexdigest()}":
        raise HTTPException(409, "The event cursor is stale. Reopen the stream from sequence zero.")
    return run, digest


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _task_digest(run, conversation_id):
    identity = [run.run_id, str(run.created_at)]
    if conversation_id is not None:
        identity.append(conversation_id)
    return hashlib.sha256(_encode(identity).encode())


def _advance(digest, event):
    digest.update(b"\0")
    digest.update(_encode(sanitize(event)).encode())


def _format_sse(name, payload, event_id=None):
    cursor = f"id: {event_id}\n" if event_id is not None else ""
    return f"{cursor}event: {name}\ndata: {_encode(sanitize(payload))}\n\n"


@router.get("/{run_id}/events")
@router.get("/{run_id}/events/")
async def task_events(
    run_id: str,
    request: Request,
    conversation_id: str | None = Query(None, min_length=1, max_length=256),
    after_seq: int = Query(0, ge=0, le=999_999_999),
    last_event_id: str | None = Header(None, alias="Last-Event-ID", pattern=_CURSOR_PATTERN),
    db_manager=Depends(get_db_manager),
):
    """Replay checkpointed task events before tailing the same snapshot source."""
    sequence = int(last_event_id.split(":", 1)[0]) if last_event_id else after_seq
    run, digest = await asyncio.to_thread(
        _resume_task_stream, request, db_manager, run_id, conversation_id, sequence, last_event_id,
    )

    async def notifications():
        previous = run
        position = sequence
        heartbeat = time.monotonic() + _HEARTBEAT_INTERVAL
        yield _format_sse("connected", {"run_id": run_id, "status": run.status, "timestamp": time.monotonic()})

        while not await request.is_disconnected():
            try:
                current = await asyncio.to_thread(_authorized_task, request, db_manager, run_id, conversation_id)
            except HTTPException as error:
                if error.status_code not in (401, 403, 404):
                    raise
                yield _format_sse("access_revoked", {"status": error.status_code})
                return

            if (current.created_at != previous.created_at or len(current.events) < position
                    or current.events[:position] != previous.events[:position]):
                yield _format_sse("reset", {"run_id": run_id, "after_seq": 0}, event_id="")
                return

            batch_end = min(position + _BATCH_SIZE, len(current.events))
            for event in current.events[position:batch_end]:
                position += 1
                _advance(digest, event)
                payload = dict(event, _run_id=run_id) if isinstance(event, dict) else {"data": event, "_run_id": run_id}
                kind = payload.get("type")
                name = kind if isinstance(kind, str) and kind in _NAMED_EVENTS else "event"
                yield _format_sse(name, payload, event_id=f"{position}:{digest.hexdigest()}")

            previous = current
            if position < len(current.events):
                continue
            if current.status in _TERMINAL:
                update = task_run_to_response(current)
                update.pop("events")
                yield _format_sse("update", update)
                yield _format_sse("close", {"run_id": run_id})
                return
            if time.monotonic() >= heartbeat:
                yield _format_sse("heartbeat", {"run_id": run_id, "timestamp": time.monotonic()})
                heartbeat = time.monotonic() + _HEARTBEAT_INTERVAL
            await asyncio.sleep(_CHECK_INTERVAL)

    return StreamingResponse(
        notifications(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/{run_id}/logs")
@router.get("/{run_id}/logs/")
async def get_task_logs(
    run_id: str,
    request: Request,
    db_manager = Depends(get_db_manager),
    runtime_adapter = Depends(get_optional_runtime_adapter)
):
    """Get full task execution logs/events from persistence or live runtime."""
    run = db_manager.get_task_run(run_id)
    if not run and hasattr(runtime_adapter, "get_run_status"):
        run = runtime_adapter.get_run_status(run_id)
    if not run and hasattr(runtime_adapter, "list_runs"):
        for r in runtime_adapter.list_runs():
            if getattr(r, "run_id", None) == run_id:
                run = r
                break
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task not found: {run_id}"
        )
    org_id = get_current_org_id(request)
    if org_id and getattr(run, "organization_id", None) and run.organization_id != org_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task not found: {run_id}"
        )

    return {
        "run_id": run.run_id,
        "events": getattr(run, "events", None) or [],
        "status": run.status.value if hasattr(run.status, "value") else str(run.status),
        "result": run.result,
        "error": run.error
    }

