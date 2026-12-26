"""Regression runs, attempts, cancel/rerun, artifacts and scoped SSE streaming API."""
import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import StreamingResponse

from regression.admission import is_terminal
from regression.definitions import Key, RunRequest
from storage import regression_registry as store
from storage.regression_artifacts import ArtifactsRepository
from storage.regression_runs_repo import RunsRepository
from .regression_common import Limit, Offset, registry

runs_router = APIRouter()


@runs_router.post('/suites/{suite_id}/runs', status_code=202)
def admit_run(
    request: Request,
    department_id: Key,
    suite_id: Key,
    body: RunRequest,
    idempotency_key: Annotated[Key, Header()],
):
    with registry(request, department_id, 2, write=True) as repo:
        return RunsRepository(repo).admit_run(suite_id, body, idempotency_key)


@runs_router.get('/runs')
def list_runs(
    request: Request,
    department_id: Key,
    suite_id: Key | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    with registry(request, department_id, 1) as repo:
        return RunsRepository(repo).list_runs(suite_id, limit, offset)


@runs_router.get('/runs/{run_id}')
def get_run(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return RunsRepository(repo).get_run(run_id)


@runs_router.get('/runs/{run_id}/cases')
def list_run_cases(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return RunsRepository(repo).list_run_cases(run_id)


@runs_router.post('/runs/{run_id}/cancel')
def cancel_run(request: Request, department_id: Key, run_id: Key, reason: str | None = None):
    with registry(request, department_id, 2, write=True) as repo:
        return RunsRepository(repo).cancel_run(run_id, reason)


@runs_router.post('/runs/{run_id}/rerun', status_code=202)
def rerun(
    request: Request,
    department_id: Key,
    run_id: Key,
    idempotency_key: Annotated[Key, Header()],
):
    with registry(request, department_id, 2, write=True) as repo:
        return RunsRepository(repo).rerun(run_id, idempotency_key)


@runs_router.get('/runs/{run_id}/artifacts')
def list_artifacts(request: Request, department_id: Key, run_id: Key):
    with registry(request, department_id, 1) as repo:
        return ArtifactsRepository(repo).list_artifacts(run_id)


@runs_router.get('/runs/{run_id}/artifacts/{artifact_id}')
def get_artifact(request: Request, department_id: Key, run_id: Key, artifact_id: Key):
    with registry(request, department_id, 1) as repo:
        item = ArtifactsRepository(repo).get_artifact(run_id, artifact_id)
    return Response(
        content=item['content'],
        media_type='application/octet-stream',
        headers={
            'Cache-Control': 'no-store',
            'X-Artifact-SHA256': item['content_sha256'],
            'X-Artifact-Redacted': 'true' if item['redacted'] else 'false',
        },
    )


@runs_router.get('/runs/{run_id}/stream')
async def stream_run(
    request: Request,
    department_id: Key,
    run_id: Key,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header(alias='Last-Event-ID')] = None,
):
    cursor = after_seq
    if last_event_id and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))
    # Verify initial access before opening SSE headers.
    with registry(request, department_id, 1) as repo:
        RunsRepository(repo).get_run(run_id)

    async def event_generator():
        nonlocal cursor
        actor = request.state.access_actor
        for _ in range(12):
            if await request.is_disconnected():
                break
            try:
                with store.session(actor, department_id, 1, write=False) as repo:
                    runs_repo = RunsRepository(repo)
                    run = runs_repo.get_run(run_id)
                    events = runs_repo.poll_events(run_id, after_seq=cursor, limit=64)
            except (PermissionError, LookupError, store.Unavailable):
                yield f'event: access_revoked\ndata: {json.dumps({"status": 403})}\n\n'
                return
            for ev in events:
                cursor = ev['seq']
                yield f"id: {cursor}\nevent: {ev['event_type']}\ndata: {json.dumps(ev)}\n\n"
            if is_terminal(run['status']):
                yield f"event: close\ndata: {json.dumps({'run_id': run_id, 'status': run['status'], 'verdict': run['verdict']})}\n\n"
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'},
    )
