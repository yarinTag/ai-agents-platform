"""Scoped, paged replay of persisted workflow step events."""
import hashlib
import json
from itertools import islice

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response

from runtime.completion_validation import redact_candidate
from runtime.tool_activity import TOOL_OUTPUT_BYTES, project_tool_activity, retain_tool_activity
from ..dependencies import get_db_manager
from ..security.identity import load_actor
from ..security.resource_access import Resources
from ..security.response_policy import sanitize

router = APIRouter()
RECENT_STEP_EVENTS = 500
TOOL_OUTPUT_PAGE_CHARS = 8192
_OBSERVATION_DETAILS = {
    'tool_started': ('input_preview',),
    'tool_finished': ('output_preview', 'output_truncated', 'output_available', 'diff'),
}


def project_step_event(event):
    if not isinstance(event, dict):
        return {'data': event}
    kind = event.get('type')
    if kind not in ('tool_started', 'tool_finished'):
        return event
    activity = project_tool_activity(event)
    if activity is None:
        return {'type': kind}
    return {**activity, **{key: event[key] for key in _OBSERVATION_DETAILS[kind] if key in event}}


def step_history_anchor(execution_id, step_id, task, before):
    identity = json.dumps([execution_id, step_id, task.run_id, str(task.created_at)], separators=(',', ':'))
    digest = hashlib.sha256(identity.encode())
    for event in islice(task.events, before - 1):
        digest.update(b'\0')
        digest.update(json.dumps(sanitize(project_step_event(event)), sort_keys=True, separators=(',', ':')).encode())
    return f'{before}:{digest.hexdigest()}'


def _scoped_step_task(request, db, execution_id, step_id):
    resources = Resources(load_actor(request, db))
    resources.require('execution', execution_id)
    with db._get_connection() as conn:
        step = conn.execute(
            'SELECT task_run_id FROM workflow_step_runs WHERE id=? AND execution_id=?',
            (step_id, execution_id),
        ).fetchone()
    if not step:
        raise HTTPException(404, 'Step not found in this execution.')
    return resources.require('task', step['task_run_id']) if step['task_run_id'] else None


@router.get('/executions/{execution_id}/steps/{step_id}/tool-output/{call_id}')
def get_workflow_tool_output(
    execution_id: str,
    step_id: str,
    request: Request,
    response: Response,
    call_id: str = Path(..., pattern=r'^[a-f0-9]{32}$'),
    page: int = Query(0, ge=0, le=31),
    db=Depends(get_db_manager),
):
    task = _scoped_step_task(request, db, execution_id, step_id)
    if task is None or not any(
        isinstance(event, dict) and event.get('type') == 'tool_finished'
        and event.get('tool_call_id') == call_id and event.get('output_available') is True
        for event in task.events
    ):
        raise HTTPException(404, 'Tool output is unavailable.')
    stored = db.read_tool_output(task.run_id, task.created_at, call_id)
    if stored is None:
        raise HTTPException(404, 'Tool output is unavailable.')
    content, truncated = stored
    content = redact_candidate(content).encode('utf-8')
    truncated = truncated or len(content) > TOOL_OUTPUT_BYTES
    content = content[:TOOL_OUTPUT_BYTES].decode('utf-8', errors='ignore')
    start = page * TOOL_OUTPUT_PAGE_CHARS
    if start >= len(content):
        raise HTTPException(404, 'Tool output page is unavailable.')
    end = start + TOOL_OUTPUT_PAGE_CHARS
    response.headers['Cache-Control'] = 'no-store'
    return {
        'text': content[start:end], 'page': page,
        'next_page': page + 1 if end < len(content) else None, 'truncated': truncated,
    }


@router.get('/executions/{execution_id}/steps/{step_id}/events')
def get_workflow_step_events(
    execution_id: str,
    step_id: str,
    request: Request,
    response: Response,
    before: int = Query(..., ge=1),
    limit: int = Query(50, ge=1, le=100),
    anchor: str | None = Query(None, pattern=r'^[1-9][0-9]{0,8}:[a-f0-9]{64}$'),
    db=Depends(get_db_manager),
):
    task = _scoped_step_task(request, db, execution_id, step_id)
    events = task.events if task else []
    end = before - 1
    if end > len(events):
        raise HTTPException(409, 'The event position is outside this step history.')
    if anchor is not None:
        boundary = int(anchor.split(':', 1)[0])
        if (not task or not before <= boundary <= len(events) + 1
                or anchor != step_history_anchor(execution_id, step_id, task, boundary)):
            raise HTTPException(409, 'The step event history changed. Reload the current execution.')
    start = max(0, end - limit)
    response.headers['Cache-Control'] = 'no-store'
    return {
        'events': [{**project_step_event(event), 'seq': seq}
                   for seq, event in enumerate(events[start:end], start + 1)],
        'before': start + 1 if start else None,
    }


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
    task = _scoped_step_task(request, db, execution_id, step_id)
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
