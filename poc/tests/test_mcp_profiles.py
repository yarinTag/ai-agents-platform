"""Deployment-profile admission with real SQLite, HTTP routes and URL parsing."""
import json
from datetime import datetime

import pytest

from integrations.mcp_profiles import MCPProfile
from integrations.mcp_transport import allowed_request
from integrations.tool_definitions import ToolAccessError
from integrations.tool_scopes import prepare_execution_context, prepare_scope
from poc.tests.test_access_policy import access_lab, headers
from runtime.mcp_bridge import MCPBridge
from runtime.models import AgentRun, TaskStatus
from workflows.parser import WorkflowParser


def test_mcp_profiles_exact_http_and_sse_endpoints():
    config = {'organization_id': 'atlas', 'connector_id': 'inventory', 'url': 'https://tools.example.test/channels',
              'resources': {'service-notes': {'tool': 'read_notes', 'arguments': {'service': 'web'}}}}
    http = MCPProfile.model_validate({**config, 'transport': 'http'})
    http.verify()
    assert allowed_request(http, 'POST', http.url)
    assert not allowed_request(http, 'POST', http.url + '?target=other')
    assert not allowed_request(http, 'POST', 'https://tools.example.test/other')
    sse = MCPProfile.model_validate({**config, 'transport': 'sse', 'sse_post_path': '/messages/'})
    sse.verify()
    assert allowed_request(sse, 'GET', sse.url)
    assert allowed_request(sse, 'POST', 'https://tools.example.test/messages/?session_id=one')
    assert not allowed_request(sse, 'POST', 'https://other.example.test/messages/?session_id=one')
    assert not allowed_request(sse, 'POST', 'https://tools.example.test/messages/?session_id=one&session_id=two')


@pytest.mark.asyncio
async def test_mcp_profiles_require_exact_grant_resource_and_current_fingerprint(access_lab, tmp_path, monkeypatch):
    db, client, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    path = tmp_path / 'deployment-mcp.json'
    profiles = {'catalog': {'organization_id': 'atlas', 'connector_id': 'inventory', 'transport': 'http',
                'url': 'https://tools.example.test/mcp', 'resources': {
                    'service-notes': {'tool': 'read_notes', 'arguments': {'service': 'web'}}}}}
    path.write_text(json.dumps(profiles), encoding='utf-8')
    monkeypatch.setenv('PLATFORM_MCP_PROFILES_FILE', str(path))
    api = '/api/v1/mcp/connectors'
    install = {'id': 'inventory', 'name': 'Inventory', 'provider': 'mcp', 'configuration': {'profile_id': 'catalog'}}
    assert client.post(api, json=install, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 422
    assert client.post(api, json={**install, 'custom_command': 'unapproved'}, headers=headers(actor)).status_code == 422
    response = client.post(api, json=install, headers=headers(actor))
    assert response.status_code == 201
    assert len(db.list_mcp_tools('inventory')) == 1

    workflow = db.get_workflow('atlas_engineering_workflow')
    definition = WorkflowParser.from_dict({'name': 'Read notes', 'steps': [{'key': 'read',
        'agent_id': 'atlas_engineering_agent', 'prompt_template': 'Read notes.', 'mcp_servers': ['inventory'],
        'params': {'authorized_resources': [{'connector_id': 'inventory', 'tool_name': 'read_resource',
                                            'resource_id': 'service-notes'}]}}]})
    execution = db.create_workflow_execution('mcp-profile-exec', workflow.id, 'MANUAL', department_id=workflow.department_id)
    db.grant_department_mcp_access(workflow.department_id, 'inventory', allowed_tools=['*'], organization_id='atlas')
    with pytest.raises(ToolAccessError, match='Required connector tools'):
        prepare_execution_context(db, execution, workflow, definition, {'sub': actor.id})
    db.grant_department_mcp_access(workflow.department_id, 'inventory', allowed_tools=['read_resource'], organization_id='atlas')
    run = AgentRun('wf_task_mcp_profile', 'atlas_engineering_agent', None, 'Read notes', TaskStatus.RUNNING,
                   datetime.now(), organization_id='atlas')
    db.save_task_run(run)
    prepare_scope(db, run.run_id, execution.id, definition.steps[0])
    bridge = MCPBridge(db, run.run_id)
    tool, = bridge.inventory()
    assert tool['input_schema']['properties']['resource_id']['enum'] == ['service-notes']
    with pytest.raises(ToolAccessError, match='Invalid tool arguments'):
        await bridge.call_direct(tool['name'], {'resource_id': 'service-notes', 'tool': 'delete_notes'})
    with pytest.raises(ToolAccessError, match='outside the authorized'):
        await bridge.call_direct(tool['name'], {'resource_id': 'staff-notes'})
    profiles['catalog']['resources']['service-notes']['arguments']['service'] = 'payment'
    path.write_text(json.dumps(profiles), encoding='utf-8')
    with pytest.raises(ToolAccessError, match='changed after'):
        bridge.inventory()
