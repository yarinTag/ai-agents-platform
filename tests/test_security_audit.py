"""AI-69 real authenticated HTTP and disposable tenant databases."""
import hashlib
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import create_access_token
from storage.security_audit import read_security_audit
from test_workflow_chat import setup
from test_workflow_agent_domains import bound, complete
from test_workspace_effects import publication, start, response


@pytest.fixture
def audit(setup):
    db, identity, _ = setup
    db.create_organization(id='foreign', name='Foreign', slug='foreign')
    db.create_department(id='outside', name='Outside', organization_id='foreign')
    db.create_department(id='second', name='Second', organization_id='org-chat')
    for kind, ident, org in [('agent', 'chat-agent', 'org-chat'), ('department', 'dept-chat', 'org-chat'),
                             ('department', 'second', 'org-chat'), ('department', 'outside', 'foreign'),
                             ('department', 'outside', 'org-chat'), ('agent', 'chat-agent', 'foreign'),
                             ('unreviewed', 'outside', 'org-chat')]:
        db.log_audit('PRIVATE_OPERATION', 'chat-user', kind, ident,
                     {'organization_id': org, 'prompt_preview': 'sensitive-prompt'},
                     ip_address='192.0.2.13', correlation_id='private-correlation')
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    with TestClient(app, headers={'Authorization': 'Bearer ' + create_access_token(identity)}) as client:
        yield db, client


@pytest.mark.parametrize('path', ['/api/v1/audit', '/api/v1/auth'])
def test_audit_scope_precedes_limit_and_follows_revocation(audit, path):
    db, client = audit
    url = path + '/logs'
    page = client.get(url, params={'action': 'PRIVATE_OPERATION', 'limit': 2})
    assert page.status_code == 200, page.text
    assert [r['entity_id'] for r in page.json()] == ['second', 'dept-chat']
    assert 'sensitive-prompt' not in page.text and '192.0.2.13' not in page.text
    assert page.headers['cache-control'] == 'no-store'
    client.headers['X-Department-ID'] = 'dept-chat'
    result = client.get(url, params={'actor': 'chat-user', 'action': 'PRIVATE_OPERATION'})
    assert {r['entity_id'] for r in result.json()} == {'dept-chat', 'chat-agent'}
    assert len(result.json()) == 2
    assert client.get(url, params={'entity_type': 'unreviewed'}).json() == []
    assert client.get(url, headers={'X-Department-ID': 'outside'}).status_code in (403, 404)
    with db._get_connection() as conn:
        conn.execute("UPDATE users SET role='MEMBER' WHERE id='chat-user'")
    assert client.get(url).status_code == 403
    assert client.post(path + '/support-export').status_code == 403
    with pytest.raises(PermissionError):
        read_security_audit(db, 'org-chat', 'chat-user', None, export=True)


def test_support_download_minimizes_and_correlates_only_within_bundle(audit):
    db, client = audit
    client.headers['X-Department-ID'] = 'dept-chat'
    reply = client.post('/api/v1/audit/support-export')
    assert reply.status_code == 200, reply.text
    assert reply.headers['cache-control'] == 'no-store'
    assert 'attachment' in reply.headers['content-disposition']
    for secret in ('chat-user', 'chat-agent', 'dept-chat', 'sensitive-prompt', '192.0.2.13',
                   'private-correlation', 'PRIVATE_OPERATION', 'outside', 'second'):
        assert secret not in reply.text
    rows = reply.json()['records']
    assert len(rows) == 2 and rows[0]['correlation'] == rows[1]['correlation']
    audit_event, = db.get_audit_logs(action='audit.support.export')
    assert audit_event['entity_id'] == 'dept-chat'
    assert audit_event['details']['sha256'] == hashlib.sha256(reply.content).hexdigest()
    other = client.post('/api/v1/audit/support-export').json()['records']
    assert rows[0]['correlation'] not in {r['correlation'] for r in other}


def test_export_cannot_succeed_without_recording_receipt(audit):
    db, client = audit
    with db._get_connection() as conn:
        conn.execute("""CREATE TRIGGER no_receipts BEFORE INSERT ON audit_logs
                     WHEN NEW.action='audit.support.export'
                     BEGIN SELECT RAISE(ABORT,'audit offline'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='audit offline'):
        client.post('/api/v1/audit/support-export')
    assert not db.get_audit_logs(action='audit.support.export')


def test_execution_support_package_has_only_scoped_operational_evidence(publication):
    from storage import workspace_effects
    db, step, task, record, _ = publication
    operation = start(publication)
    workspace_effects.confirm_push(db, operation)
    workspace_effects.start_draft(db, operation, step)
    workspace_effects.confirm_draft(db, operation, response())
    complete(db, task, record)
    db.create_department(id='second', name='Second', organization_id='org-chat')
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    token = create_access_token({'sub': 'chat-user', 'org_id': 'org-chat'})
    with TestClient(app, headers={'Authorization': 'Bearer ' + token}) as client:
        path = '/api/v1/audit/executions/exec-domain/support-export'
        assert client.post(path, headers={'X-Department-ID': 'second'}).status_code in (403, 404)
        reply = client.post(path, headers={'X-Department-ID': 'dept-chat'})
        assert reply.status_code == 200, reply.text
        item, = reply.json()['steps']
        assert item['git']['draft'] == 'CONFIRMED' and item['domain']['state'] == 'PROMOTED'
        for secret in ('private text', 'filtered output', 'org/repo', operation, 'exec-domain', task.run_id):
            assert secret not in reply.text
        event, = db.get_audit_logs(action='audit.support.export')
        assert event['entity_id'] == 'exec-domain'
