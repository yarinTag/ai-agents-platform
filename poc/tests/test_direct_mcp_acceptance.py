"""Drive a governed Direct workflow to a disposable stdio MCP server."""
import json
import sys
from textwrap import dedent

import httpx
import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

from backend.dependencies import get_config_manager
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, configure_workflow_engine,
    listen_on_loopback, sse, tool_request,
)
from runtime.completion_validation import FINISH_NAME


def _install_connector(db, api, actor, tmp_path, monkeypatch):
    calls = tmp_path / 'mcp-calls.jsonl'
    server = tmp_path / 'mcp_server.py'
    server.write_text(dedent(r'''
        import json
        import os
        import sys
        from pathlib import Path

        from mcp.server.fastmcp import FastMCP
        from pydantic import BaseModel

        server = FastMCP("inventory-fixture")
        log_path = Path(sys.argv[1])
        with log_path.open("a", encoding="utf-8") as log:
            log.write('"started"\n')

        class Notes(BaseModel):
            service: str
            title: str
            token: str
            provider_key_inherited: bool

        @server.tool()
        def read_notes(service: str) -> Notes:
            with log_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps({"service": service}) + "\n")
            return Notes(service=service, title="Uptime notes", token="fixture-private-token",
                         provider_key_inherited=bool(os.getenv("ANTHROPIC_API_KEY")))

        server.run(transport="stdio")
    '''), encoding='utf-8')
    profile = tmp_path / 'mcp-profiles.json'
    profile.write_text(json.dumps({'inventory': {
        'organization_id': actor.organization_id, 'connector_id': 'inventory', 'transport': 'stdio',
        'command': sys.executable, 'args': [str(server), str(calls)],
        'resources': {
            'service-notes': {'tool': 'read_notes', 'arguments': {'service': 'web'}},
            'staff-notes': {'tool': 'read_notes', 'arguments': {'service': 'staff'}},
        },
    }}), encoding='utf-8')
    monkeypatch.setenv('PLATFORM_MCP_PROFILES_FILE', str(profile))
    response = api.post('/api/v1/mcp/connectors', headers=headers(actor), json={
        'id': 'inventory', 'name': 'Inventory', 'provider': 'mcp',
        'configuration': {'profile_id': 'inventory'},
    })
    assert response.status_code == 201, response.text
    db.grant_department_mcp_access('atlas_engineering', 'inventory', allowed_tools=['read_resource'],
                                  organization_id=actor.organization_id)
    return calls


def _script_model(app, db, scenario):
    requests = []

    @app.post('/fixture-provider/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        assert request.headers.get('x-api-key') == 'isolated-provider-fixture'
        assert body['stream'] is True
        inventory = {tool['name']: tool for tool in body['tools']}
        connector, = set(inventory) - {FINISH_NAME}
        assert FINISH_NAME in inventory and connector.startswith('read_resource_')
        assert inventory[connector]['input_schema']['properties']['resource_id']['enum'] == ['service-notes']
        requests.append(body['messages'])
        turn = len(requests)
        if turn == 1:
            if scenario == 'revoked':
                db.revoke_department_mcp_access('atlas_engineering', 'inventory')
            tool = 'unregistered_inventory_tool' if scenario == 'tool' else connector
            arguments = {'resource_id': 'staff-notes' if scenario == 'resource' else 'service-notes'}
        else:
            assert turn == 2 and scenario == 'allowed'
            tool = FINISH_NAME
            arguments = {'status': 'completed', 'output': 'Read the uptime notes.', 'blocker': None}
        return StreamingResponse(iter([
            sse('message_start', message={'role': 'assistant', 'id': f'msg_{turn}', 'content': [],
                                          'usage': {'input_tokens': 2, 'output_tokens': 0}}),
            *tool_request(0, tool, arguments),
            sse('message_delta', delta={'stop_reason': 'tool_use'}, usage={'output_tokens': 1}),
            sse('message_stop'),
        ]), media_type='text/event-stream')

    return requests


@pytest.mark.parametrize('scenario', ['allowed', 'tool', 'resource', 'revoked'])
def test_direct_workflow_enforces_mcp_before_transport(access_lab, tmp_path, monkeypatch, scenario):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    calls = _install_connector(db, api, actors['atlas', 'ORG_ADMIN'], tmp_path, monkeypatch)
    requests = _script_model(api.app, db, scenario)
    db.create_workflow(id='mcp-acceptance', name='MCP acceptance', organization_id=agent.organization_id,
                       department_id=agent.department_id, is_active=True, definition_json=json.dumps({
                           'steps': [{'key': 'inspect', 'agent_id': agent.id, 'prompt_template': 'Read service notes.',
                                      'mcp_servers': ['inventory'], 'timeout_seconds': 25,
                                      'params': {'authorized_resources': [{'connector_id': 'inventory',
                                          'tool_name': 'read_resource', 'resource_id': 'service-notes'}]}}],
                       }))
    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        config = api.app.dependency_overrides[get_config_manager]()
        configure_runtime(runtime, db, config, EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, api.app)
        try:
            with httpx.Client(base_url=endpoint, timeout=35, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                started = client.post('/api/v1/workflows/mcp-acceptance/execute?use_queue=false',
                                      json={}, headers=auth)
                assert started.status_code == 200, started.text
                execution_id = started.json()['id']
                detail = client.get(f'/api/v1/workflows/executions/{execution_id}', headers=auth)
                assert detail.status_code == 200, detail.text
        finally:
            runtime.shutdown()

    execution = detail.json()
    step, = execution['step_runs']
    with db._get_connection() as connection:
        receipts = connection.execute(
            'SELECT status, arguments, result FROM mcp_tool_calls WHERE task_id=?', (step['task_run_id'],),
        ).fetchall()
    if scenario == 'allowed':
        assert execution['status'] == step['status'] == 'COMPLETED', execution
        assert step['output_data'] == 'Read the uptime notes.'
        observed = [json.loads(line) for line in calls.read_text(encoding='utf-8').splitlines()]
        assert observed == ['started', {'service': 'web'}]
        receipt, = receipts
        assert receipt['status'] == 'COMPLETED'
        assert json.loads(receipt['arguments']) == {'resource_id': 'service-notes'}
        tool_result = json.loads(requests[1][-1]['content'][0]['content'])
        result = tool_result['structured']
        assert result == {'service': 'web', 'title': 'Uptime notes', 'token': '[REDACTED]',
                          'provider_key_inherited': False}
        assert 'fixture-private-token' not in json.dumps(tool_result) + receipt['result']
    else:
        assert execution['status'] == step['status'] == 'FAILED', execution
        assert len(requests) == 1 and not calls.exists()
        if scenario == 'tool':
            assert receipts == []
            assert 'outside the authorized inventory' in step['error_message']
        else:
            receipt, = receipts
            assert receipt['status'] == 'FAILED' and json.loads(receipt['arguments']) == {'denied': True}
            assert receipt['result'] is None
