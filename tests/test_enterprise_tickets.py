"""Integration and security tests for AI-76 (Remote MCP), AI-57/68 (Agent Domains/Envs) and AI-59 (Attempt Tokens)."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import create_access_token
from backend.security.attempt_capabilities import (
    AttemptCapabilityError,
    mint_attempt_token,
    revoke_attempt_tokens,
    verify_attempt_token,
)
from integrations.mcp_ssrf_guard import SSRFViolationError, validate_redirect_target, validate_remote_mcp_url
from persistence import AgentConfig, DatabaseManager, MCPConnector
from storage import agent_domains, mcp_tool_approvals


def _fake_resolver(ip):
    return lambda host, port, type=None: [(2, 1, 6, '', (ip, port))]


def test_ai76_ssrf_guard_blocks_metadata_private_and_redirects():
    with pytest.raises(SSRFViolationError):
        validate_remote_mcp_url('https://169.254.169.254/latest/meta-data')
    with pytest.raises(SSRFViolationError):
        validate_remote_mcp_url('http://mcp.example.com/sse', require_https=True)
    with pytest.raises(SSRFViolationError):
        validate_remote_mcp_url('https://user:pass@mcp.example.com/sse')
    with pytest.raises(SSRFViolationError):
        validate_remote_mcp_url('https://internal.corp/mcp', resolver=_fake_resolver('10.0.0.5'))
    # Explicitly allowlisted internal host passes.
    ok = validate_remote_mcp_url(
        'https://internal.corp/mcp',
        allowed_internal_hosts=('internal.corp',),
        resolver=_fake_resolver('10.0.0.5'),
    )
    assert ok == 'https://internal.corp/mcp'
    # Cross-origin redirect is blocked.
    with pytest.raises(SSRFViolationError):
        validate_redirect_target('https://a.example.com/mcp', 'https://b.example.com/mcp', resolver=_fake_resolver('93.184.216.34'))


def test_ai76_mcp_tool_schema_approval_drift_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = DatabaseManager(str(tmp_path / 'mcp.db'))
    db.create_organization(id='org1', name='Org1', slug='org1')
    db.create_department(id='d1', name='D1', organization_id='org1')
    db.create_user(id='u1', organization_id='org1', email='u1@example.test', full_name='U1', role='ORG_ADMIN')
    db.save_agent(AgentConfig(id='agent-1', name='Agent 1', description='Test', system_prompt='Test', department_id='d1', organization_id='org1'))
    db.save_mcp_connector(MCPConnector(id='conn1', name='RemoteMCP', provider='mcp', organization_id='org1'))

    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    token = create_access_token({'sub': 'u1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})

    with TestClient(app, headers={'Authorization': f'Bearer {token}'}) as client:
        rec = client.post('/api/v1/mcp/connectors/conn1/tool-approvals/query_db/record', json={'schema': {'type': 'object', 'v': 1}})
        assert rec.status_code == 201 and rec.json()['status'] == 'PENDING_APPROVAL'
        sha1 = rec.json()['latest_observed_sha256']

        # Unapproved tool fails closed.
        with db._get_connection() as conn:
            with pytest.raises(PermissionError):
                mcp_tool_approvals.assert_tool_approved(conn, org_id='org1', connector_id='conn1', tool_name='query_db', current_schema_sha256=sha1)

        # Explicit approval succeeds.
        app_res = client.post('/api/v1/mcp/connectors/conn1/tool-approvals/query_db/approve', json={'expected_sha256': sha1})
        assert app_res.status_code == 200 and app_res.json()['status'] == 'APPROVED'

        # Schema mutation triggers DRIFT_BLOCKED.
        rec2 = client.post('/api/v1/mcp/connectors/conn1/tool-approvals/query_db/record', json={'schema': {'type': 'object', 'v': 2}})
        assert rec2.json()['status'] == 'DRIFT_BLOCKED'

        # Revoke transitions cleanly.
        rev = client.post('/api/v1/mcp/connectors/conn1/tool-approvals/query_db/revoke', json={'reason': 'audit'})
        assert rev.status_code == 200 and rev.json()['status'] == 'REVOKED'


def test_ai57_ai68_agent_domains_fencing_promote_and_api(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = DatabaseManager(str(tmp_path / 'domains.db'))
    db.create_organization(id='org1', name='Org1', slug='org1')
    db.create_department(id='d1', name='D1', organization_id='org1')
    db.create_user(id='u1', organization_id='org1', email='u1@example.test', full_name='U1', role='ORG_ADMIN')
    db.save_agent(AgentConfig(id='agent-1', name='Agent 1', description='Test', system_prompt='Test', department_id='d1', organization_id='org1'))

    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    token = create_access_token({'sub': 'u1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})

    with TestClient(app, headers={'Authorization': f'Bearer {token}'}) as client:
        prof = client.get('/api/v1/agent-environments/profiles')
        assert prof.status_code == 200 and len(prof.json()['profiles']) == 3

        created = client.post(
            '/api/v1/agent-environments/domains?department_id=d1',
            json={'agent_id': 'agent-1', 'name': 'Primary Domain'},
        )
        assert created.status_code == 201
        dom_id = created.json()['domain_id']

        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            lease = agent_domains.claim_writer(conn, org_id='org1', dept_id='d1', domain_id=dom_id, attempt_id='att-1')
            # Competing active writer is rejected.
            with pytest.raises(ValueError, match='Another active attempt'):
                agent_domains.claim_writer(conn, org_id='org1', dept_id='d1', domain_id=dom_id, attempt_id='att-2')
            # Atomic CAS promote succeeds.
            v1 = agent_domains.promote(
                conn, org_id='org1', dept_id='d1', domain_id=dom_id,
                expected_base_version=0, attempt_id='att-1', attempt_epoch=lease['attempt_epoch'],
                artifact_manifest=[{'artifact_id': 'a1', 'sha256': 'a' * 64}], actor_id='u1',
            )
            assert v1['version'] == 1
            conn.commit()

        q = client.post(
            f'/api/v1/agent-environments/domains/{dom_id}/versions/1/quarantine?department_id=d1',
            json={'reason': 'suspicious output'},
        )
        assert q.status_code == 200 and q.json()['quarantined'] is True
        frz = client.post(f'/api/v1/agent-environments/domains/{dom_id}/freeze?department_id=d1', json={'frozen': True})
        assert frz.status_code == 200 and frz.json()['status'] == 'FROZEN'


def test_ai59_attempt_capability_tokens_lifecycle(tmp_path):
    db = DatabaseManager(str(tmp_path / 'caps.db'))
    secret = 'server-owned-test-secret-key-2026'
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)

    with db._get_connection() as conn:
        minted = mint_attempt_token(
            conn, org_id='org1', dept_id='d1', execution_id='ex1', attempt_id='att1',
            capabilities=['model_inference', 'artifact_read'], secret_key=secret, ttl_seconds=60, now=now,
        )
        verified = verify_attempt_token(
            conn, minted['token'], required_capability='model_inference', secret_key=secret,
            expected_org_id='org1', expected_attempt_id='att1', now=now + timedelta(seconds=30),
        )
        assert verified['attempt_id'] == 'att1'

        # Unapproved capability denied.
        with pytest.raises(AttemptCapabilityError):
            verify_attempt_token(conn, minted['token'], required_capability='git_push', secret_key=secret, now=now)

        # Expired token denied.
        with pytest.raises(AttemptCapabilityError, match='expired'):
            verify_attempt_token(conn, minted['token'], required_capability='model_inference', secret_key=secret, now=now + timedelta(seconds=61))

        # Revocation immediately invalidates token.
        assert revoke_attempt_tokens(conn, org_id='org1', attempt_id='att1', reason='cancelled') == 1
        with pytest.raises(AttemptCapabilityError, match='revoked'):
            verify_attempt_token(conn, minted['token'], required_capability='model_inference', secret_key=secret, now=now + timedelta(seconds=5))
