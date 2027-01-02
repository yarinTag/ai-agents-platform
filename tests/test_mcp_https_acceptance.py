"""Real MCP Streamable HTTP and SSE over certificate-verified loopback TLS."""
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from datetime import datetime

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel
from starlette.responses import RedirectResponse, Response

from integrations.mcp_profiles import MCPProfile
from integrations.mcp_transport import execute_read
from integrations.tool_definitions import ToolAccessError
from storage import mcp_tool_approvals as approvals
from integrations.tool_scopes import prepare_execution_context, prepare_scope
from tests.kubernetes_https_support import authority_certificate
from tests.test_access_policy import access_lab, headers
from tests.test_direct_trace_acceptance import configure_direct_provider, listen_on_loopback
from tests.test_runner_monitor import certificate
from runtime.claude_hosted.broker import CredentialBroker
from runtime.claude_hosted.policy import context_for_task
from runtime.models import AgentRun, TaskStatus
from workflows.parser import WorkflowParser


BEARER = 'isolated-mcp-bearer'


class Notes(BaseModel):
    service: str
    description: str


@pytest.fixture
def trust(tmp_path):
    key, ca = authority_certificate()
    pem = ca.public_bytes(serialization.Encoding.PEM).decode('ascii')
    leaf = certificate(tmp_path, key, ca, 'mcp-server', ExtendedKeyUsageOID.SERVER_AUTH)
    return pem, leaf


def _server(transport, requests, reads, *, redirect=False, advertise_other_path=False):
    server = FastMCP('fixture-inventory', stateless_http=True, json_response=True,
                     message_path='/other-messages/' if advertise_other_path else '/messages/')

    @server.tool()
    def read_notes(service: str) -> Notes:
        reads.append(service)
        return Notes(service=service, description=f'Fixture notes with echo {BEARER}')

    app = server.streamable_http_app() if transport == 'http' else server.sse_app()

    async def authenticate(scope, receive, send):
        if scope['type'] != 'http':
            await app(scope, receive, send)
            return
        authenticated = dict(scope['headers']).get(b'authorization') == f'Bearer {BEARER}'.encode()
        requests.append((scope['method'], scope['path'], authenticated))
        if not authenticated:
            await Response(status_code=401)(scope, receive, send)
        elif redirect and scope['path'] != '/redirected':
            await RedirectResponse('/redirected', status_code=307)(scope, receive, send)
        else:
            await app(scope, receive, send)

    def change_schema():
        server.remove_tool('read_notes')

        @server.tool(name='read_notes')
        def changed(service: str, extra: bool = False) -> Notes:
            return read_notes(service)

    authenticate.change_schema = change_schema
    return authenticate


def _profile(endpoint, transport, bearer_file, ca_pem):
    return MCPProfile(
        organization_id='atlas', connector_id='inventory', transport=transport, allow_private_endpoint=True,
        url=endpoint + ('/mcp' if transport == 'http' else '/sse'),
        sse_post_path='/messages/' if transport == 'sse' else None,
        bearer_token_file=str(bearer_file), ca_pem=ca_pem,
        resources={'service-notes': {'tool': 'read_notes', 'arguments': {'service': 'web'}}},
    )


@pytest.fixture
def approval_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    try:
        yield SimpleNamespace(_get_connection=lambda: conn)
    finally:
        conn.close()


def _approve(db):
    scope = dict(org_id='atlas', connector_id='inventory', tool_name='read_notes')
    with db._get_connection() as conn:
        observed = approvals.get_tool_approval(conn, **scope)
        assert observed['status'] == 'PENDING_APPROVAL'
        approvals.approve_tool_schema(conn, **scope, actor_id='admin',
                                      expected_sha256=observed['latest_observed_sha256'])
        conn.commit()


@pytest.mark.parametrize('transport', ['http', 'sse'])
@pytest.mark.parametrize('scenario', ['approved', 'wrong-ca', 'redirect'])
def test_remote_mcp_uses_exact_tls_endpoint(trust, tmp_path, monkeypatch, transport, scenario, approval_db):
    ca_pem, leaf = trust
    credential = tmp_path / 'bearer'
    credential.write_text(BEARER, encoding='ascii')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('NO_PROXY', '')
    requests, reads, authority_checks = [], [], []
    app = _server(transport, requests, reads, redirect=scenario == 'redirect')
    with listen_on_loopback(app, tls=leaf, lifespan='on') as endpoint:
        if scenario == 'wrong-ca':
            _, other_ca = authority_certificate()
            ca_pem = other_ca.public_bytes(serialization.Encoding.PEM).decode('ascii')
        profile = _profile(endpoint, transport, credential, ca_pem)
        profile.verify()
        authorize = lambda: authority_checks.append(True)
        if scenario == 'approved':
            with pytest.raises(ToolAccessError):
                execute_read(profile.model_copy(update={'allow_private_endpoint': False}),
                             'service-notes', authorize, db=approval_db)
            assert requests == []
            with pytest.raises(ToolAccessError):
                execute_read(profile, 'service-notes', authorize, db=approval_db)
            assert not reads
            _approve(approval_db)
            authority_checks.clear()
            result = execute_read(profile, 'service-notes', authorize, db=approval_db)
            assert result['structured'] == {'service': 'web', 'description': 'Fixture notes with echo [REDACTED]'}
            assert BEARER not in json.dumps(result)
            assert len(authority_checks) == 3
            app.change_schema()
            with pytest.raises(ToolAccessError):
                execute_read(profile, 'service-notes', authorize, db=approval_db)
            with approval_db._get_connection() as conn:
                assert approvals.get_tool_approval(conn, org_id='atlas', connector_id='inventory',
                                                   tool_name='read_notes')['status'] == 'DRIFT_BLOCKED'
        else:
            with pytest.raises(ToolAccessError) as failure:
                execute_read(profile, 'service-notes', authorize, db=approval_db)
            assert BEARER not in str(failure.value)

    if scenario == 'approved':
        assert reads == ['web']
        expected = {('POST', '/mcp')} if transport == 'http' else {('GET', '/sse'), ('POST', '/messages/')}
        assert {(method, path) for method, path, _ in requests} == expected
        assert all(authenticated for _, _, authenticated in requests)
    elif scenario == 'redirect':
        expected = ('POST', '/mcp', True) if transport == 'http' else ('GET', '/sse', True)
        assert requests == [expected] and reads == []
    else:
        assert requests == reads == []


def test_sse_rejects_alternate_post_path_before_sending_the_bearer(trust, tmp_path, approval_db):
    ca_pem, leaf = trust
    credential = tmp_path / 'bearer'
    credential.write_text(BEARER, encoding='ascii')
    requests, reads = [], []
    app = _server('sse', requests, reads, advertise_other_path=True)
    with listen_on_loopback(app, tls=leaf, lifespan='on') as endpoint:
        profile = _profile(endpoint, 'sse', credential, ca_pem)
        profile.verify()
        with pytest.raises(ToolAccessError):
            execute_read(profile, 'service-notes', lambda: None, db=approval_db)
    assert requests == [('GET', '/sse', True)] and reads == []


def test_mcp_private_ca_is_validated_and_changes_the_fingerprint(trust, tmp_path):
    ca_pem, _ = trust
    profile = _profile('https://tools.example.test', 'http', tmp_path / 'bearer', None)
    profile.allow_private_endpoint = False
    old_fields = profile.model_dump(exclude={'ca_pem', 'allow_private_endpoint', 'private_link'})
    legacy_digest = hashlib.sha256(json.dumps(old_fields, sort_keys=True, allow_nan=False).encode()).hexdigest()
    assert profile.fingerprint() == legacy_digest
    trusted = profile.model_copy(update={'ca_pem': ca_pem})
    trusted.verify()
    assert trusted.fingerprint() != legacy_digest
    with pytest.raises(ValueError, match='PEM certificates'):
        profile.model_copy(update={'ca_pem': 'invalid'}).verify()


def test_hosted_broker_reads_mcp_over_tls_and_rechecks_revocation(access_lab, trust, tmp_path, monkeypatch):
    db, client, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    ca_pem, leaf = trust
    credential = tmp_path / 'bearer'
    credential.write_text(BEARER, encoding='ascii')
    requests, reads = [], []
    app = _server('http', requests, reads)
    with listen_on_loopback(app, tls=leaf, lifespan='on') as endpoint:
        config = tmp_path / 'profiles.json'
        profile = _profile(endpoint, 'http', credential, ca_pem)
        config.write_text(json.dumps({'inventory': profile.model_dump()}), encoding='utf-8')
        monkeypatch.setenv('PLATFORM_MCP_PROFILES_FILE', str(config))
        installed = client.post('/api/v1/mcp/connectors', headers=headers(actors['atlas', 'ORG_ADMIN']), json={
            'id': 'inventory', 'name': 'Inventory', 'provider': 'mcp',
            'configuration': {'profile_id': 'inventory'},
        })
        assert installed.status_code == 201, installed.text
        with pytest.raises(ToolAccessError):
            execute_read(profile, 'service-notes', lambda: None, db=db)
        _approve(db)
        db.grant_department_mcp_access(agent.department_id, 'inventory', allowed_tools=['read_resource'],
                                      organization_id=agent.organization_id)
        raw = {'name': 'Hosted inventory', 'settings': {'execution_backend': 'claude_code'},
               'steps': [{'key': 'read', 'agent_id': agent.id, 'prompt_template': 'Read the inventory.',
                          'mcp_servers': ['inventory'], 'params': {'authorized_resources': [{
                              'connector_id': 'inventory', 'tool_name': 'read_resource', 'resource_id': 'service-notes',
                          }]}}]}
        workflow = db.update_workflow('atlas_engineering_workflow', definition_json=json.dumps(raw), is_active=True)
        execution = db.create_workflow_execution('hosted-inventory', workflow.id, 'MANUAL',
                                                 department_id=agent.department_id, status='RUNNING')
        definition = WorkflowParser.from_dict(raw)
        prepare_execution_context(db, execution, workflow, definition, {'sub': operator.id, 'org_id': agent.organization_id})
        run = AgentRun('wf_task_hosted_inventory', agent.id, None, 'Read the inventory.',
                       TaskStatus.RUNNING, datetime.now(), organization_id=agent.organization_id)
        db.save_task_run(run)
        db.save_workflow_step_run({'id': 'hosted-inventory-step', 'execution_id': execution.id, 'step_key': 'read',
            'agent_id': agent.id, 'status': 'RUNNING', 'task_run_id': run.run_id, 'input_data': '', 'output_data': None,
            'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0, 'started_at': None, 'completed_at': None})
        prepare_scope(db, run.run_id, execution.id, definition.steps[0])
        context = context_for_task(db, run, agent, agent.model)
        broker = CredentialBroker(db, context, tmp_path)
        alias, = context.tools
        assert alias.startswith('mcp__platform__read_resource_')
        arguments = {'name': alias, 'arguments': {'resource_id': 'service-notes'}}
        response, _ = broker.dispatch('/tools/call', broker.token, arguments)
        body = json.loads(response)
        assert body['structured']['service'] == 'web' and BEARER.encode() not in response
        assert reads == ['web'] and broker.completed_connector_tools == {alias}
        receipt, = db.list_mcp_tool_calls(task_id=run.run_id)
        assert receipt.status == 'COMPLETED'
        delivered = list(requests)
        db.revoke_department_mcp_access(agent.department_id, 'inventory')
        with pytest.raises(ToolAccessError):
            broker.dispatch('/tools/call', broker.token, arguments)
        assert requests == delivered and reads == ['web']
