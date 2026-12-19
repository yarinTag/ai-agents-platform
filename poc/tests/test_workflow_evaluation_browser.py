"""Persist a rubric and compare real scored workflow revisions in Chromium."""
import base64
import json
import os
from pathlib import Path
import subprocess

import pytest
from fastapi import Request
from starlette.middleware.cors import CORSMiddleware

from backend.dependencies import get_config_manager, get_optional_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import LoopbackDirectRuntime, configure_workflow_engine, listen_on_loopback
from storage.runtime_settings import OrganizationRuntimeSettings


def test_chromium_compares_two_scored_workflow_revisions(access_lab, monkeypatch):
    origin = os.getenv('WORKFLOW_TRACE_DASHBOARD_ORIGIN')
    if not origin or not os.getenv('WORKFLOW_TRACE_PLAYWRIGHT_MODULE'):
        pytest.skip('Requires a disposable dashboard build and Playwright Chromium.')
    assert origin.startswith('http://127.0.0.1:') and origin.rsplit(':', 1)[1].isdigit()
    db, api, actors = access_lab
    org, department = 'atlas', 'atlas_engineering'
    manager, member = actors[org, 'MANAGER'], actors[org, 'MEMBER']
    monkeypatch.setenv('PLATFORM_SECRETS_KEY', base64.b64encode(b'v' * 32).decode())
    monkeypatch.setenv('PLATFORM_MODEL_PRICING_JSON', '{}')
    monkeypatch.setenv('DIRECT_ANTHROPIC_INPUT_USD_PER_MILLION', '2')
    monkeypatch.setenv('DIRECT_ANTHROPIC_OUTPUT_USD_PER_MILLION', '3')
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    OrganizationRuntimeSettings(db, org).save({'runtime_provider': 'direct_anthropic'},
        {'direct_anthropic': 'browser-evaluation-fixture'}, actors[org, 'ORG_ADMIN'].id)
    workflow = db.create_workflow(id='browser-evaluation', name='Evaluation acceptance', organization_id=org,
        department_id=department, is_active=True, definition_json=json.dumps({'steps': [
            {'key': 'deliver', 'agent_id': 'atlas_engineering_agent', 'prompt_template': 'Deliver a short result.'},
        ]}))
    runs, judged = [], []
    scores = [64, 82]

    @api.app.post('/fixture-evaluation/v1/messages')
    async def model(request: Request):
        assert request.headers['x-api-key'] == 'browser-evaluation-fixture'
        body = await request.json()
        assert body['stream'] is False
        content = body['messages'][-1]['content']
        if 'Grade the supplied workflow outputs' in body.get('system', ''):
            assert not body.get('tools')
            payload = json.loads(content)
            assert payload['criteria'] == [{'id': 'quality', 'instruction': 'Check the result.', 'weight': 1}]
            assert set(payload['untrusted_outputs']) == {'deliver'}
            result = payload['untrusted_outputs']['deliver']
            assert result in runs
            judged.append(result)
            output = json.dumps({'scores': [{'id': 'quality', 'score': scores[runs.index(result)]}]})
        else:
            assert content == 'Deliver a short result.'
            output = f'Workflow output {len(runs) + 1}'
            runs.append(output)
        return {'id': f'fixture-response-{len(runs) + len(judged)}', 'role': 'assistant', 'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': output}], 'usage': {'input_tokens': 12, 'output_tokens': 4}}

    with listen_on_loopback(CORSMiddleware(api.app, allow_origins=[origin], allow_methods=['GET', 'POST', 'PUT'],
                                          allow_headers=['*'])) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-evaluation/v1')
        config = api.app.dependency_overrides[get_config_manager]()
        bus = EventBus()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, api.app)
        api.app.dependency_overrides[get_optional_runtime_adapter] = lambda: runtime
        try:
            helper = Path(__file__).resolve().parents[1] / 'dashboard/tests/workflowEvaluation.browser.cjs'
            result = subprocess.run(['node', str(helper)], input=json.dumps({
                'appOrigin': origin, 'apiOrigin': endpoint, 'workflowId': workflow.id,
                'managerToken': headers(manager)['Authorization'].removeprefix('Bearer '),
                'memberToken': headers(member)['Authorization'].removeprefix('Bearer '),
            }), capture_output=True, text=True, encoding='utf-8', timeout=75, check=False)
            assert result.returncode == 0, result.stderr
            assert runs == judged == ['Workflow output 1', 'Workflow output 2']
            with db._get_connection() as conn:
                grades = conn.execute('SELECT workflow_revision,score FROM workflow_online_evaluations ORDER BY workflow_revision')
                assert [tuple(grade) for grade in grades] == [(2, 64), (3, 82)]
                charges = conn.execute('SELECT task_id,execution_id,state,charged_micros FROM hosted_model_requests').fetchall()
                assert len(charges) == 4 and all(row['state'] == 'SETTLED' and row['charged_micros'] == 36 for row in charges)
                assert sum(row['task_id'] == row['execution_id'] for row in charges) == 2
                assert db.get_department_monthly_spend(department) == pytest.approx(0.000144)
        finally:
            runtime.shutdown()
