"""Exercise workflow trace replay in Chromium against an isolated real API."""
import json
import os
from pathlib import Path
import subprocess
from threading import Event

import httpx
import pytest
from fastapi import HTTPException, Request, Response
from starlette.middleware.cors import CORSMiddleware

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, listen_on_loopback, register_provider, start_workflow,
)


def test_chromium_recovers_workflow_trace_during_direct_run(access_lab, monkeypatch):
    origin = os.getenv('WORKFLOW_TRACE_DASHBOARD_ORIGIN')
    if not origin or not os.getenv('WORKFLOW_TRACE_PLAYWRIGHT_MODULE'):
        pytest.skip('Requires a disposable dashboard build and Playwright Chromium.')
    assert origin.startswith('http://127.0.0.1:') and origin.rsplit(':', 1)[1].isdigit()

    db, api, actors = access_lab
    organization, department = 'atlas', 'atlas_engineering'
    operator = actors[organization, 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    agent.model = 'default'
    db.save_agent(agent)
    config = api.app.dependency_overrides[get_config_manager]()
    auth = headers(operator, department=department)
    document = tenant_workspace(organization, department, create=True) / 'notes.txt'
    document.write_text('מצב לפני\n', encoding='utf-8')
    thinking, read, edit, finish = Event(), Event(), Event(), Event()
    gates = {'thinking': thinking, 'read': read, 'edit': edit, 'finish': finish}
    observed = []
    task_id = None
    register_provider(api.app, [thinking, edit, finish], observed, read)
    db.create_workflow_execution('row-cancel', 'atlas_engineering_workflow', 'MANUAL',
                                 department_id=department, status='QUEUED')

    @api.app.post('/fixture-provider/browser-release/{stage}')
    def release(stage: str, request: Request):
        if request.headers.get('authorization') != auth['Authorization']:
            raise HTTPException(404)
        if stage == 'history' and task_id:
            task = db.get_task_run(task_id)
            assert task.status == TaskStatus.COMPLETED
            task.events.extend({'type': 'assistant_note', 'text': f'Archive checkpoint {index}'}
                               for index in range(1, 556))
            db.save_task_run(task)
        elif stage in gates:
            gates[stage].set()
        else:
            raise HTTPException(404)
        return Response(status_code=204)

    cors = CORSMiddleware(api.app, allow_origins=[origin], allow_methods=['GET'], allow_headers=['*'])
    with listen_on_loopback(cors) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, timeout=12, trust_env=False) as client:
                execution, _, task_id = start_workflow(client, db, runtime, api.app, agent, auth)
            helper = Path(__file__).resolve().parents[1] / 'dashboard/tests/workflowTrace.browser.cjs'
            result = subprocess.run(['node', str(helper)], input=json.dumps({
                'appOrigin': origin, 'apiOrigin': endpoint, 'token': auth['Authorization'].removeprefix('Bearer '),
                'gateUrl': endpoint + '/fixture-provider/browser-release',
                'path': '/workflows/trace-acceptance/logs?execution=' + execution.rsplit('/', 1)[1],
            }), capture_output=True, text=True, encoding='utf-8', timeout=60, check=False)
            assert result.returncode == 0, result.stderr
            assert len(observed) == 3
            assert db.get_task_run(task_id).status == TaskStatus.COMPLETED
            assert document.read_text(encoding='utf-8') == 'מצב אחרי\n'
            assert db.get_workflow_execution('row-cancel').status == 'CANCELLED'
        finally:
            for gate in gates.values():
                gate.set()
