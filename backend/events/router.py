"""
System events and monitoring API endpoints.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status, Request
from fastapi.responses import StreamingResponse
from typing import List, Optional, Any
import asyncio
import json
from datetime import datetime, timedelta

# All PoC imports go through the centralized dependencies module
from ..dependencies import (
    get_config_manager, get_db_manager, get_runtime_adapter, get_optional_runtime_adapter,
    get_event_bus, get_event_service,
    TaskStatus, EventBus, EventService, PlatformEvent
)


router = APIRouter()


@router.get("/stream")
@router.get("/stream/")
async def stream_events(
    request: Request,
    agent_id: Optional[str] = None,
    task_id: Optional[str] = None,
    project_id: Optional[str] = None,
    after_sequence: Optional[int] = Query(None, ge=0),
    last_event_id: Optional[int] = Header(None, alias="Last-Event-ID", ge=0),
    since: Optional[str] = None,
    live: bool = True,
    limit: Optional[int] = Query(None, ge=1),
    event_bus: EventBus = Depends(get_event_bus),
    event_service: EventService = Depends(get_event_service),
):
    """Replay and tail authorized SQLite events. The bus wakes the live reader."""
    from ..security import get_authorized_scope
    from .scope import EventScope
    from ..security.response_policy import sanitize

    db = event_service.db_manager
    tenant = EventScope(db, get_authorized_scope(request, db))
    filters = {key: value for key, value in (
        ("agent_id", agent_id), ("task_id", task_id), ("project_id", project_id),
    ) if value is not None}
    cursor = last_event_id if last_event_id is not None else after_sequence

    def event_frame(event):
        if not tenant.allows(event):
            return None
        data = event.to_dict()
        if event.task_id and not (data.get("payload") or {}).get("workflow_execution_id"):
            data["payload"] = {**(data.get("payload") or {}), **db.get_task_workflow_context(event.task_id)}
        event_id = f"id: {event.sequence_number}\n" if event.sequence_number else ""
        return f"{event_id}event: {event.event_type}\ndata: {json.dumps(sanitize(data))}\n\n"

    async def high_watermark():
        return await asyncio.to_thread(db.get_next_sequence_number) - 1

    async def event_generator():
        queue, unsubscribe = event_bus.subscribe(
            filter_fn=lambda event: all(getattr(event, key) == value for key, value in filters.items())
        )
        sent_count = 0
        last_seq = cursor if cursor is not None else 0

        async def replay(through, since_filter=None):
            nonlocal last_seq, sent_count
            while last_seq < through:
                page = await asyncio.to_thread(event_service.get_events, **filters,
                                              after_sequence=last_seq, since=since_filter, limit=100)
                for event in page:
                    if event.sequence_number > through:
                        break
                    last_seq = event.sequence_number
                    frame = await asyncio.to_thread(event_frame, event)
                    if frame:
                        yield frame
                        sent_count += 1
                        if limit is not None and sent_count >= limit:
                            return
                if len(page) < 100 or page[-1].sequence_number >= through:
                    break
            last_seq = max(last_seq, through)

        try:
            ceiling = await high_watermark()
            yield f"event: connected\ndata: {json.dumps({'status': 'connected', 'timestamp': datetime.now().isoformat()})}\n\n"

            if cursor is not None or since is not None:
                async for frame in replay(ceiling, since):
                    yield frame
                if limit is not None and sent_count >= limit:
                    return
            else:
                last_seq = ceiling

            if not live:
                return

            while not await request.is_disconnected():
                if not await asyncio.to_thread(tenant.active):
                    yield 'event: access_revoked\ndata: {"status":403}\n\n'
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=2.0)
                except asyncio.TimeoutError:
                    if not await asyncio.to_thread(tenant.active):
                        yield 'event: access_revoked\ndata: {"status":403}\n\n'
                        return
                    async for frame in replay(await high_watermark()):
                        yield frame
                    if limit is not None and sent_count >= limit:
                        return
                    yield f"event: heartbeat\ndata: {json.dumps({'timestamp': datetime.now().isoformat()})}\n\n"
                    continue

                if event.sequence_number:
                    async for frame in replay(event.sequence_number):
                        yield frame
                elif frame := await asyncio.to_thread(event_frame, event):
                    yield frame
                    sent_count += 1
                if limit is not None and sent_count >= limit:
                    return
        finally:
            unsubscribe()

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/system/stats")
async def get_system_stats(
    request: Request,
    config_manager = Depends(get_config_manager),
    db_manager = Depends(get_db_manager),
    runtime_adapter = Depends(get_optional_runtime_adapter)
):
    """Get statistics for the caller's organization only."""
    from ..security import get_current_org_id
    org_id = get_current_org_id(request)
    if not org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="An organization scope is required.")
    owned = lambda item: getattr(item, "organization_id", None) == org_id
    agents = [a for a in config_manager.list_agents() if owned(a)]
    projects = [p for p in config_manager.list_projects() if owned(p)]
    project_ids = {p.id for p in projects}
    skills = [s for s in db_manager.list_skills(organization_id=org_id) if s.project_id is None or s.project_id in project_ids]
    recent_tasks = db_manager.list_task_runs(limit=10, organization_id=org_id)

    # Count tasks by status
    task_counts = {status.value: 0 for status in TaskStatus}
    for task in recent_tasks:
        task_counts[task.status.value] = task_counts.get(task.status.value, 0) + 1

    # Get active runs from runtime adapter
    active_runs = []
    live_runs = runtime_adapter.list_runs() if runtime_adapter else recent_tasks
    for run in live_runs:
        run_id = run.run_id
        if owned(run) and run.status in [TaskStatus.QUEUED, TaskStatus.RUNNING]:
            active_runs.append({
                "run_id": run_id,
                "agent_id": run.agent_id,
                "project_id": run.project_id,
                "status": run.status.value,
                "started_at": run.started_at.isoformat() if run.started_at else None
            })

    return {
        "agents": {
            "total": len(agents),
            "by_status": {}  # Could add agent status tracking later
        },
        "projects": {
            "total": len(projects)
        },
        "skills": {
            "total": len(skills),
            "global": len([s for s in skills if s.project_id is None]),
            "project-specific": len([s for s in skills if s.project_id is not None])
        },
        "tasks": {
            "total_recent": len(recent_tasks),
            "by_status": task_counts,
            "active": len(active_runs),
            "active_runs": active_runs
        },
        "runtime_available": runtime_adapter is not None,
        "timestamp": datetime.utcnow().isoformat() + "Z"
    }


@router.get("/system/health")
async def get_system_health(
    config_manager = Depends(get_config_manager),
    db_manager = Depends(get_db_manager),
    runtime_adapter = Depends(get_optional_runtime_adapter)
):
    """Get system health status."""
    health_checks = []
    overall_healthy = True

    # Check config manager
    try:
        agents = config_manager.list_agents()
        health_checks.append({
            "component": "config_manager",
            "status": "healthy",
            "message": "Configuration loaded"
        })
    except Exception as e:
        health_checks.append({
            "component": "config_manager",
            "status": "unhealthy",
            "message": str(e)
        })
        overall_healthy = False

    # Check database manager
    try:
        db_agents = db_manager.list_agents()
        health_checks.append({
            "component": "persistence_manager",
            "status": "healthy",
            "message": "Database reachable"
        })
    except Exception as e:
        health_checks.append({
            "component": "persistence_manager",
            "status": "unhealthy",
            "message": str(e)
        })
        overall_healthy = False

    # Check runtime adapter
    try:
        if runtime_adapter is None:
            raise RuntimeError("Runtime capability is unavailable")
        runs = runtime_adapter.list_runs()
        active_count = len([
            r for r in runs
            if r.status in [TaskStatus.QUEUED, TaskStatus.RUNNING]
        ])
        health_checks.append({
            "component": "runtime_adapter",
            "status": "healthy",
            "message": "Runtime responding"
        })
    except Exception as e:
        health_checks.append({
            "component": "runtime_adapter",
            "status": "unhealthy",
            "message": str(e)
        })
        overall_healthy = False

    return {
        "status": "healthy" if overall_healthy else "unhealthy",
        "checks": health_checks,
        "timestamp": datetime.utcnow().isoformat() + "Z"
    }


@router.get("/system/recent-activity")
async def get_recent_activity(
    request: Request,
    limit: int = 20,
    execution_scope: str = "all",
    db_manager = Depends(get_db_manager)
):
    """Get recent system activity across agents, projects, skills, and tasks."""
    if execution_scope not in ("all", "office", "workflow"):
        raise HTTPException(status_code=422, detail="Invalid execution_scope")
    from ..security import get_current_org_id
    try:
        # Get recent task runs
        recent_tasks = db_manager.list_task_runs(limit=limit, execution_scope=execution_scope,
            organization_id=get_current_org_id(request))

        activity = []
        for task in recent_tasks:
            activity.append({
                "type": "task",
                "action": f"Task {task.status.value}",
                "description": f"Agent {task.agent_id} -> {task.status.value}",
                "timestamp": task.ended_at.isoformat() if task.ended_at else task.created_at.isoformat(),
                "entity_id": task.run_id,
                "entity_type": "task_run",
                "agent_id": task.agent_id,
                "project_id": task.project_id
            })

        # Sort by timestamp descending
        activity.sort(key=lambda x: x["timestamp"], reverse=True)

        return {
            "activity": activity[:limit],
            "timestamp": datetime.utcnow().isoformat() + "Z"
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve recent activity: {str(e)}"
        )


# WebSocket endpoint for real-time system updates (optional enhancement)
@router.websocket("/ws/system")
async def system_websocket(websocket):
    """WebSocket endpoint for real-time system updates."""
    # This legacy websocket has no tenant-aware subscription protocol. Use authenticated SSE.
    await websocket.close(code=1008)
