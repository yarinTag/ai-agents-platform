"""Integration and security tests for Phase O2 (Jira/Linear Ticketing & Cross-Workflow Orchestrations)."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import create_access_token
from integrations.mcp_ssrf_guard import SSRFViolationError
from integrations.ticketing_connectors import (
    JiraClient,
    LinearClient,
    parse_jira_event,
    parse_linear_event,
    verify_jira_webhook_signature,
    verify_linear_webhook_signature,
)
from persistence import DatabaseManager
from storage import orchestrations as orch_store
from workflows import orchestration_coordinator as coordinator


def _fake_resolver(ip: str):
    return lambda host, port, type=None: [(2, 1, 6, '', (ip, port))]


def _sign_hex(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()


class _RecordingTransport(httpx.BaseTransport):
    """Minimal in-memory httpx transport for verifying outbound URLs and payloads without mocks."""

    def __init__(self, status_code: int = 200, json_body: dict | None = None):
        self.requests: list[httpx.Request] = []
        self._status_code = status_code
        self._json_body = json_body or {'ok': True}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self._status_code, json=self._json_body)


def _seed_db(tmp_path, name: str = 'o2.db') -> DatabaseManager:
    db = DatabaseManager(str(tmp_path / name))
    db.create_organization(id='org1', name='Org 1', slug='org1')
    db.create_department(id='d1', name='Dept 1', organization_id='org1')
    db.create_user(id='admin1', organization_id='org1', email='a1@example.test', full_name='Admin 1', role='ORG_ADMIN')
    db.create_user(id='op1', organization_id='org1', email='o1@example.test', full_name='Op 1', role='OPERATOR')
    db.add_user_to_department('d1', 'op1', 'OPERATOR')
    db.create_organization(id='org2', name='Org 2', slug='org2')
    db.create_department(id='d2', name='Dept 2', organization_id='org2')
    db.create_user(id='admin2', organization_id='org2', email='a2@example.test', full_name='Admin 2', role='ORG_ADMIN')
    with db._get_connection() as conn:
        for wid in ('wf-triage', 'wf-rca', 'wf-fix'):
            conn.execute(
                "INSERT INTO workflows (id, name, department_id, organization_id, definition_json) VALUES (?, ?, 'd1', 'org1', '{}')",
                (wid, wid),
            )
        conn.commit()
    return db


def _build_app(db: DatabaseManager) -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_db_manager] = lambda: db
    register_routers(app)
    return app


def test_jira_and_linear_hmac_verification():
    body = b'{"issue":{"key":"SEC-42"}}'
    secret = 'super-webhook-secret'
    valid_hex = _sign_hex(body, secret)

    assert verify_jira_webhook_signature(body, f'sha256={valid_hex}', secret) is True
    assert verify_jira_webhook_signature(body, f'sha256={"0" * 64}', secret) is False
    assert verify_jira_webhook_signature(body, None, secret) is False
    assert verify_jira_webhook_signature(body, valid_hex, secret) is False
    assert verify_jira_webhook_signature(body, f'sha256={valid_hex}', '') is False

    assert verify_linear_webhook_signature(body, valid_hex, secret) is True
    assert verify_linear_webhook_signature(body, 'f' * 64, secret) is False
    assert verify_linear_webhook_signature(body, None, secret) is False
    assert verify_linear_webhook_signature(body, f'sha256={valid_hex}', secret) is False
    assert verify_linear_webhook_signature(body, valid_hex, '') is False

    jira_evt = parse_jira_event({
        'webhookEvent': 'jira:issue_created',
        'delivery_id': 'j-1',
        'issue': {
            'key': 'ENG-101',
            'self': 'https://jira.example.com/rest/api/3/issue/10001',
            'fields': {
                'summary': 'Fix login race',
                'description': {'type': 'doc', 'content': [{'type': 'paragraph', 'content': [{'type': 'text', 'text': 'Details'}]}]},
                'priority': {'name': 'High'},
                'status': {'name': 'Open'},
                'labels': ['bug', 'auth'],
            },
        },
    })
    assert jira_evt.provider == 'jira' and jira_evt.external_ticket_id == 'ENG-101'
    assert jira_evt.description == 'Details' and jira_evt.labels == ('bug', 'auth')

    lin_evt = parse_linear_event({
        'type': 'Issue',
        'action': 'create',
        'webhookId': 'l-1',
        'url': 'https://linear.app/team/issue/LIN-9',
        'data': {
            'identifier': 'LIN-9',
            'title': 'Memory spike',
            'description': 'OOM on worker',
            'priority': 1,
            'state': {'name': 'Triage'},
            'labels': [{'name': 'incident'}],
        },
    })
    assert lin_evt.provider == 'linear' and lin_evt.external_ticket_id == 'LIN-9'
    assert lin_evt.priority == 'urgent' and lin_evt.labels == ('incident',)


def test_ssrf_guard_blocks_private_metadata_and_insecure_ticketing_urls():
    with pytest.raises(SSRFViolationError):
        JiraClient('https://169.254.169.254', 'tok')
    with pytest.raises(SSRFViolationError):
        JiraClient('https://jira.internal', 'tok', resolver=_fake_resolver('10.0.0.8'))
    with pytest.raises(SSRFViolationError):
        JiraClient('http://jira.example.com', 'tok', require_https=True, resolver=_fake_resolver('93.184.216.34'))
    with pytest.raises(SSRFViolationError):
        JiraClient('https://user:pass@jira.example.com', 'tok', resolver=_fake_resolver('93.184.216.34'))
    with pytest.raises(SSRFViolationError):
        LinearClient('lin_key', base_url='https://metadata.google.internal/graphql')
    with pytest.raises(SSRFViolationError):
        LinearClient('lin_key', base_url='https://linear.internal/graphql', resolver=_fake_resolver('127.0.0.1'))

    # Secret must never appear in repr.
    client = JiraClient('https://jira.example.com', 'top-secret-token', resolver=_fake_resolver('93.184.216.34'))
    assert 'top-secret-token' not in repr(client)


def test_ticketing_clients_and_server_owned_ticket_sync():
    jira_transport = _RecordingTransport(json_body={'id': 'comment-1'})
    jira = JiraClient(
        'https://jira.example.com',
        'jira-secret-tok',
        email='bot@example.com',
        resolver=_fake_resolver('93.184.216.34'),
        transport=jira_transport,
    )
    run = {'run_id': 'orun_123', 'external_ticket_id': 'ENG-42', 'status': 'TRIAGED', 'current_stage_name': 'Triage'}
    receipt = {
        'run_id': 'orun_123',
        'status': 'TRIAGED',
        'stage_name': 'Triage',
        'workflow_execution_id': 'wexec_99',
        'artifact_manifest_sha256': 'a' * 64,
        'ticket_state_id': '31',
    }
    res = coordinator.sync_status_to_ticket(jira, run, receipt)
    assert res['ticket_id'] == 'ENG-42'
    assert len(jira_transport.requests) == 2
    assert jira_transport.requests[0].url.path == '/rest/api/3/issue/ENG-42/comment'
    assert jira_transport.requests[1].url.path == '/rest/api/3/issue/ENG-42/transitions'

    linear_transport = _RecordingTransport(json_body={'data': {'commentCreate': {'success': True}}})
    linear = LinearClient(
        'lin_api_secret',
        resolver=_fake_resolver('93.184.216.34'),
        transport=linear_transport,
    )
    linear.add_comment('LIN-7', 'Status synced')
    assert len(linear_transport.requests) == 1
    assert linear_transport.requests[0].headers['authorization'] == 'lin_api_secret'


def test_ticketing_webhook_ingress_hmac_and_delivery_dedup(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = _seed_db(tmp_path, 'ingress.db')
    app = _build_app(db)
    admin_tok = create_access_token({'sub': 'admin1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})

    with TestClient(app) as client:
        dres = client.post(
            '/api/v1/orchestrations/definitions?department_id=d1',
            headers={'Authorization': f'Bearer {admin_tok}'},
            json={
                'name': 'Incident Pipeline',
                'stages': [
                    {'name': 'Triage', 'workflow_id': 'wf-triage'},
                    {'name': 'RCA', 'workflow_id': 'wf-rca'},
                ],
            },
        )
        assert dres.status_code == 201
        def_id = dres.json()['definition_id']

        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_JIRA_PROD_SECRET', 'jira-wh-secret')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_JIRA_PROD_ORG_ID', 'org1')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_JIRA_PROD_DEPT_ID', 'd1')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_JIRA_PROD_DEFINITION_ID', def_id)

        jira_payload = json.dumps({
            'webhookEvent': 'jira:issue_created',
            'issue': {'key': 'INC-5', 'fields': {'summary': 'API latency spike'}},
        }).encode('utf-8')
        sig = f'sha256={_sign_hex(jira_payload, "jira-wh-secret")}'

        # Hyphenated binding ID rejected (prevents env-key collision with jira_prod)
        assert client.post('/api/v1/ticketing-ingress/jira/jira-prod', content=jira_payload, headers={'X-Hub-Signature': sig}).status_code == 400
        # Missing signature -> 401
        assert client.post('/api/v1/ticketing-ingress/jira/jira_prod', content=jira_payload).status_code == 401
        # Forged signature -> 401
        assert client.post(
            '/api/v1/ticketing-ingress/jira/jira_prod',
            content=jira_payload,
            headers={'X-Hub-Signature': f'sha256={"b" * 64}'},
        ).status_code == 401

        # Valid Jira delivery -> 201
        ok1 = client.post(
            '/api/v1/ticketing-ingress/jira/jira_prod',
            content=jira_payload,
            headers={'X-Hub-Signature': sig, 'X-Atlassian-Webhook-Identifier': 'deliv-100'},
        )
        assert ok1.status_code == 201 and ok1.json()['duplicate'] is False
        run_id = ok1.json()['run']['run_id']

        # Duplicate Jira delivery (even with spoofed unsigned header) -> minimal 200 response
        ok2 = client.post(
            '/api/v1/ticketing-ingress/jira/jira_prod',
            content=jira_payload,
            headers={'X-Hub-Signature': sig, 'X-Atlassian-Webhook-Identifier': 'deliv-100'},
        )
        assert ok2.status_code == 200 and ok2.json()['status'] == 'duplicate'
        assert 'run' not in ok2.json() and 'receipt' not in ok2.json()
        ok3 = client.post(
            '/api/v1/ticketing-ingress/jira/jira_prod',
            content=jira_payload,
            headers={'X-Hub-Signature': sig, 'X-Atlassian-Webhook-Identifier': 'deliv-spoofed'},
        )
        assert ok3.status_code == 200 and ok3.json()['status'] == 'duplicate'

        # Verify Linear ingress + dedup
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_LIN_1_SECRET', 'lin-wh-secret')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_LIN_1_ORG_ID', 'org1')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_LIN_1_DEPT_ID', 'd1')
        monkeypatch.setenv('PLATFORM_TICKETING_BINDING_LIN_1_DEFINITION_ID', def_id)

        lin_payload = json.dumps({
            'type': 'Issue',
            'action': 'create',
            'webhookId': 'lin-deliv-77',
            'data': {'identifier': 'LIN-77', 'title': 'Queue stall'},
        }).encode('utf-8')
        lin_sig = _sign_hex(lin_payload, 'lin-wh-secret')
        assert client.post('/api/v1/ticketing-ingress/linear/lin_1', content=lin_payload).status_code == 401
        assert client.post('/api/v1/ticketing-ingress/linear/lin_1', content=lin_payload, headers={'Linear-Signature': 'c' * 64}).status_code == 401
        l1 = client.post('/api/v1/ticketing-ingress/linear/lin_1', content=lin_payload, headers={'Linear-Signature': lin_sig})
        l2 = client.post('/api/v1/ticketing-ingress/linear/lin_1', content=lin_payload, headers={'Linear-Signature': lin_sig})
        assert l1.status_code == 201 and l2.status_code == 200
        assert l2.json()['status'] == 'duplicate' and 'run' not in l2.json()

    with db._get_connection() as conn:
        receipt_count = conn.execute('SELECT COUNT(*) FROM ticketing_webhook_receipts').fetchone()[0]
        run_count = conn.execute('SELECT COUNT(*) FROM orchestration_runs').fetchone()[0]
        assert receipt_count == 2 and run_count == 2


def test_three_stage_orchestration_progression_approval_and_escalation(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = _seed_db(tmp_path, 'stages.db')
    with db._get_connection() as conn:
        for wid, eid in (('wf-1', 'ex-0'), ('wf-2', 'ex-1'), ('wf-3', 'ex-2')):
            conn.execute(
                "INSERT INTO workflows (id, name, department_id, organization_id, definition_json) VALUES (?, ?, 'd1', 'org1', '{}')",
                (wid, wid),
            )
            conn.execute(
                "INSERT INTO workflow_executions (id, workflow_id, trigger_type, status, department_id) VALUES (?, ?, 'MANUAL', 'COMPLETED', 'd1')",
                (eid, wid),
            )
        conn.commit()
    app = _build_app(db)
    admin_tok = create_access_token({'sub': 'admin1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})
    op_tok = create_access_token({'sub': 'op1', 'org_id': 'org1', 'role': 'OPERATOR'})

    with TestClient(app) as client:
        dres = client.post(
            '/api/v1/orchestrations/definitions?department_id=d1',
            headers={'Authorization': f'Bearer {admin_tok}'},
            json={
                'name': '3-Stage SDLC',
                'stages': [
                    {'name': 'Triage', 'workflow_id': 'wf-1', 'run_status': 'TRIAGED'},
                    {'name': 'RCA', 'workflow_id': 'wf-2', 'run_status': 'RCA_DONE'},
                    {'name': 'Fix', 'workflow_id': 'wf-3', 'run_status': 'FIX_IN_PROGRESS', 'requires_approval': True},
                ],
            },
        )
        assert dres.status_code == 201
        def_id = dres.json()['definition_id']

        run_res = client.post(
            '/api/v1/orchestrations/runs?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={'definition_id': def_id, 'idempotency_key': 'k-1', 'external_ticket_id': 'ENG-9', 'ticket_title': 'Bug'},
        )
        assert run_res.status_code == 201 and run_res.json()['status'] == 'REPORTED'
        run_id = run_res.json()['run_id']

        # Quarantined artifact fails closed (409)
        bad = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/advance?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={
                'stage_index': 0,
                'workflow_execution_id': 'ex-0',
                'outcome': 'SUCCEEDED',
                'artifact_manifest': [{'artifact_id': 'a1', 'sha256': 'c' * 64, 'quarantined': True}],
            },
        )
        assert bad.status_code == 409

        # Stage 0 -> RCA (RCA_DONE)
        s0 = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/advance?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={
                'stage_index': 0,
                'workflow_execution_id': 'ex-0',
                'outcome': 'SUCCEEDED',
                'artifact_manifest': [{'artifact_id': 'triage-rep', 'sha256': '1' * 64}],
            },
        )
        assert s0.status_code == 200 and s0.json()['status'] == 'RCA_DONE' and s0.json()['current_stage_index'] == 1

        # Stage 1 -> WAITING_APPROVAL (gate before Stage 2 Fix)
        s1 = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/advance?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={'stage_index': 1, 'workflow_execution_id': 'ex-1', 'outcome': 'SUCCEEDED'},
        )
        assert s1.status_code == 200 and s1.json()['status'] == 'WAITING_APPROVAL' and s1.json()['current_stage_index'] == 2

        # Operator cannot approve (level 3 required; request_policy masks insufficient dept rank as 404)
        deny = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/approve?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
        )
        assert deny.status_code == 404

        # Admin approves -> FIX_IN_PROGRESS
        ap = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/approve?department_id=d1',
            headers={'Authorization': f'Bearer {admin_tok}'},
        )
        assert ap.status_code == 200 and ap.json()['status'] == 'FIX_IN_PROGRESS'

        # Stage 2 -> COMPLETED
        s2 = client.post(
            f'/api/v1/orchestrations/runs/{run_id}/advance?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={'stage_index': 2, 'workflow_execution_id': 'ex-2', 'outcome': 'SUCCEEDED'},
        )
        assert s2.status_code == 200 and s2.json()['status'] == 'COMPLETED'

        # Second run escalates on BUDGET_EXCEEDED
        r2 = client.post(
            '/api/v1/orchestrations/runs?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={'definition_id': def_id, 'idempotency_key': 'k-2'},
        ).json()['run_id']
        esc = client.post(
            f'/api/v1/orchestrations/runs/{r2}/advance?department_id=d1',
            headers={'Authorization': f'Bearer {op_tok}'},
            json={'stage_index': 0, 'workflow_execution_id': 'ex-fail', 'outcome': 'BUDGET_EXCEEDED'},
        )
        assert esc.status_code == 200 and esc.json()['status'] == 'ESCALATED'
        assert 'BUDGET_EXCEEDED' in (esc.json()['escalation_reason'] or '')


def test_orchestration_cas_revision_conflict_and_immutability(tmp_path):
    db = _seed_db(tmp_path, 'cas.db')
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        d1 = orch_store.create_definition(
            conn, org_id='org1', dept_id='d1', name='Pipeline', stages=[{'name': 'Triage'}], actor_id='admin1'
        )
        assert d1['active_revision'] == 1
        d2 = orch_store.revise_definition(
            conn, org_id='org1', dept_id='d1', definition_id=d1['definition_id'],
            expected_revision=1, stages=[{'name': 'Triage'}, {'name': 'Fix'}], actor_id='admin1',
        )
        assert d2['active_revision'] == 2
        with pytest.raises(ValueError, match='Revision conflict'):
            orch_store.revise_definition(
                conn, org_id='org1', dept_id='d1', definition_id=d1['definition_id'],
                expected_revision=1, stages=[{'name': 'Stale'}], actor_id='admin1',
            )
        with pytest.raises(sqlite3.IntegrityError, match='immutable'):
            conn.execute(
                "UPDATE orchestration_definition_revisions SET stages_json='[]' WHERE definition_id=?",
                (d1['definition_id'],),
            )
        with pytest.raises(sqlite3.IntegrityError, match='immutable'):
            conn.execute(
                'DELETE FROM orchestration_definition_revisions WHERE definition_id=?',
                (d1['definition_id'],),
            )
        conn.commit()


def test_orchestration_cross_tenant_isolation_and_rbac(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_DEV_MODE', '1')
    db = _seed_db(tmp_path, 'tenant.db')
    app = _build_app(db)
    admin1 = create_access_token({'sub': 'admin1', 'org_id': 'org1', 'role': 'ORG_ADMIN'})
    admin2 = create_access_token({'sub': 'admin2', 'org_id': 'org2', 'role': 'ORG_ADMIN'})

    with TestClient(app) as client:
        dres = client.post(
            '/api/v1/orchestrations/definitions?department_id=d1',
            headers={'Authorization': f'Bearer {admin1}'},
            json={'name': 'Org1 Pipe', 'stages': [{'name': 'Triage'}]},
        )
        def_id = dres.json()['definition_id']
        run_id = client.post(
            '/api/v1/orchestrations/runs?department_id=d1',
            headers={'Authorization': f'Bearer {admin1}'},
            json={'definition_id': def_id, 'idempotency_key': 'iso-1'},
        ).json()['run_id']

        # org2 cannot read org1's run (request_policy masks foreign-tenant department d1 as 404 too)
        assert client.get(
            f'/api/v1/orchestrations/runs/{run_id}?department_id=d2',
            headers={'Authorization': f'Bearer {admin2}'},
        ).status_code == 404
        assert client.get(
            f'/api/v1/orchestrations/runs/{run_id}?department_id=d1',
            headers={'Authorization': f'Bearer {admin2}'},
        ).status_code == 404
        assert client.post(
            f'/api/v1/orchestrations/runs/{run_id}/cancel?department_id=d2',
            headers={'Authorization': f'Bearer {admin2}'},
            json={'reason': 'cross-tenant attempt'},
        ).status_code == 404
        assert client.get(
            '/api/v1/orchestrations/definitions?department_id=d2',
            headers={'Authorization': f'Bearer {admin2}'},
        ).json() == []
