"""Exercise the shared live trace in a real Chromium Mini-Chat drawer."""
import json
import os
from pathlib import Path
import subprocess
from threading import Event

import pytest
from fastapi import HTTPException, Request, Response
from starlette.middleware.cors import CORSMiddleware

from backend.dependencies import get_config_manager, get_runtime_adapter, get_optional_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, listen_on_loopback, register_provider,
)
from runtime.models import TaskStatus
from runtime.tenant_workspace import tenant_workspace


def test_mini_chat_trace_replays_only_the_selected_conversation(access_lab, monkeypatch):
    origin = os.getenv('WORKFLOW_TRACE_DASHBOARD_ORIGIN')
    if not origin or not os.getenv('WORKFLOW_TRACE_PLAYWRIGHT_MODULE'):
        pytest.skip('Requires a disposable dashboard build and Playwright Chromium.')
    assert origin.startswith('http://127.0.0.1:') and origin.rsplit(':', 1)[1].isdigit()
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    agent.model = 'default'
    db.save_agent(agent)
    auth = headers(operator, department=agent.department_id)
    route = f'/api/v1/chat/{agent.id}/sessions'
    session_ids = []
    for title in ('Live trace', 'Other conversation'):
        response = api.post(route, headers=auth, json={'title': title})
        assert response.status_code == 200
        session_ids.append(response.json()['session']['id'])
    live_id, other_id = session_ids
    other_initial = db.get_conversation(other_id)
    document = tenant_workspace(agent.organization_id, agent.department_id, create=True) / 'notes.txt'
    document.write_text('מצב לפני\n', encoding='utf-8')
    gates = {stage: Event() for stage in ('thinking', 'read', 'edit', 'finish')}
    observed = []
    register_provider(api.app, [gates['thinking'], gates['edit'], gates['finish']], observed, gates['read'])

    @api.app.post('/fixture-mini-chat/{stage}')
    def release(stage: str, request: Request):
        if request.headers.get('authorization') != auth['Authorization'] or stage not in gates:
            raise HTTPException(404)
        gates[stage].set()
        return Response(status_code=204)

    cors = CORSMiddleware(api.app, allow_origins=[origin], allow_methods=['GET', 'POST'], allow_headers=['*'])
    with listen_on_loopback(cors) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        config = api.app.dependency_overrides[get_config_manager]()
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        api.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime
        try:
            helper = Path(__file__).resolve().parents[1] / 'dashboard/tests/miniChatTrace.browser.cjs'
            result = subprocess.run(['node', str(helper)], input=json.dumps({
                'appOrigin': origin, 'apiOrigin': endpoint, 'token': auth['Authorization'].removeprefix('Bearer '),
                'agentId': agent.id, 'agentName': agent.name, 'liveId': live_id, 'otherId': other_id,
            }), capture_output=True, text=True, encoding='utf-8', timeout=70, check=False)
            assert result.returncode == 0, result.stderr
            run = db.get_task_run(db.get_conversation(live_id)['task_id'])
            assert run.status == TaskStatus.COMPLETED
            other = db.get_conversation(other_id)
            assert other['task_id'] == other_initial['task_id']
            assert other['runtime_session_id'] == other_initial['runtime_session_id']
            assert db.get_task_run(other['task_id']) is None
            assert db.get_chat_history(agent.id, conversation_id=other_id) == []
            assert document.read_text(encoding='utf-8') == 'מצב אחרי\n'
            assert len(observed) == 3
        finally:
            for gate in gates.values():
                gate.set()
            runtime.shutdown()
