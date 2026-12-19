"""Stop a real Direct workflow worker while its loopback response is still open."""
import asyncio
import json
from pathlib import Path
from threading import Event

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from runtime.models import TaskStatus
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, configure_workflow_engine,
    frames, listen_on_loopback, sse, through,
)


def held_stop_response(release_provider):
    async def hold_response():
        yield sse('message_start', message=dict(role='assistant', id='stop-turn', content=[],
                                               usage=dict(input_tokens=10, output_tokens=1)))
        yield sse('content_block_start', index=0, content_block=dict(type='text', text=''))
        yield sse('content_block_delta', index=0, delta=dict(type='text_delta', text='Waiting for stop.\n'))
        await asyncio.to_thread(release_provider.wait, 30)

    return StreamingResponse(hold_response(), media_type='text/event-stream')


def test_active_stop_reaps_direct_process_and_cancels_the_unadmitted_step(access_lab, monkeypatch):
    db, api, actors = access_lab
    organization, department = 'atlas', 'atlas_engineering'
    operator = actors[organization, 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    config = api.app.dependency_overrides[get_config_manager]()
    auth = headers(operator, department=department)
    release_provider = Event()
    prompts = []

    @api.app.post('/fixture-stop/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        assert request.headers.get('x-api-key') == 'isolated-provider-fixture' and body['stream'] is True
        prompts.append(body['messages'])

        return held_stop_response(release_provider)

    workflow = db.create_workflow(id='active-stop', name='Active stop', organization_id=organization,
                                  department_id=department, is_active=True, definition_json=json.dumps({'steps': [
        {'key': 'running', 'agent_id': agent.id, 'prompt_template': 'Wait for a response.', 'timeout_seconds': 45},
        {'key': 'later', 'agent_id': agent.id, 'prompt_template': 'Do not run.', 'depends_on': ['running']},
    ]}))
    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-stop/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        configure_workflow_engine(db, runtime, api.app)
        try:
            with httpx.Client(base_url=endpoint, timeout=16, trust_env=False) as client:
                started = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&background=true',
                                      json={}, headers=auth)
                assert started.status_code == 200, started.text
                path = f"/api/v1/workflows/executions/{started.json()['id']}"
                with client.stream('GET', path + '/stream', headers=auth) as activity:
                    for _, _, snapshot in frames(activity):
                        detail = client.get(path, headers=auth).json()
                        assert snapshot['active'], detail
                        if detail['step_runs']:
                            break
                task_id = detail['step_runs'][0]['task_run_id']
                sandbox = Path(detail['sandbox_path'])
                with client.stream('GET', f'/api/v1/tasks/{task_id}/events', headers=auth) as trace:
                    through(frames(trace), lambda frame: frame[2].get('type') == 'assistant_preview')
                process = runtime._processes[task_id]
                assert process.poll() is None and sandbox.is_dir()
                stopped = client.post(path + '/cancel', headers=auth)
                assert stopped.status_code == 202 and stopped.json()['status'] == 'CANCELLING'
                with client.stream('GET', path + '/stream', headers=auth) as activity:
                    through(frames(activity), lambda frame: frame[2].get('active') is False)
                detail = client.get(path, headers=auth).json()
                assert detail['status'] == 'CANCELLED' and detail['completed_at']
                steps = {step['step_key']: step for step in detail['step_runs']}
                assert set(steps) == {'running', 'later'}
                assert steps['running']['task_run_id'] == task_id and steps['running']['status'] == 'CANCELLED'
                assert steps['later']['status'] == 'CANCELLED' and steps['later']['task_run_id'] is None
                assert steps['later']['started_at'] is None and steps['later']['completed_at'] == detail['completed_at']
                assert db.get_task_run(task_id).status == TaskStatus.CANCELLED
                assert process.poll() is not None and task_id not in runtime._processes and not sandbox.exists()
                assert len(prompts) == 1 and not release_provider.is_set()
                with db._get_connection() as conn:
                    hold, = conn.execute('SELECT * FROM hosted_model_requests WHERE task_id=?', (task_id,)).fetchall()
                assert hold['state'] in ('RESERVED', 'UNKNOWN') and hold['charged_micros'] is None
                assert hold['reserved_micros'] > 0 and db.check_department_budget(department)['reserved_usd'] > 0
        finally:
            release_provider.set()
            runtime.shutdown()
