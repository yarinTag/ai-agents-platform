"""Real SQLite/FastAPI project-memory quarantine and audited CAS contracts."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.events.scope import EventScope
from events import PlatformEvent
from orchestration.memory_resolution import resolve_from_memory
from storage.audit import AuditRepository
from storage.collaboration_schema import initialize
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_memory_source_access import memories


def review(case, memory_id='public', *, restore=False, revision=1,
           role='ORG_ADMIN', department=None, reason='SUSPICIOUS_CONTENT'):
    body = {'expected_revision': revision}
    if not restore:
        body['reason'] = reason
    action = 'restore' if restore else 'quarantine'
    return case.client.post(f'/api/v1/projects/shared/memories/{memory_id}/{action}', json=body,
        headers=headers(case.actors['atlas', role], department=department))


def test_quarantine_excludes_memory_from_normal_context_and_runtime(memories):
    case = memories
    response = review(case)
    assert response.status_code == 200
    assert response.json() == {'id': 'public', 'project_id': 'shared', 'quarantined': True, 'revision': 2}
    member = headers(case.actors['atlas', 'MEMBER'])
    listed = case.client.get('/api/v1/projects/shared/memories', headers=member)
    assert {item['id'] for item in listed.json()} == {'visible'}
    context = case.client.get('/api/v1/projects/shared/context-prompt?include_quarantined=true', headers=member)
    assert context.json()['memories_count'] == 1
    assert 'public-private' not in context.text
    assert case.db.list_project_memories('shared') == []
    assert resolve_from_memory(case.db, 'shared', 'public private title') is None
    assert case.db.get_project_memory('public')['content'] == 'public-private-content'


def test_review_listing_requires_admin_and_current_source_access(memories):
    case = memories
    review(case)
    for role in ('MEMBER', 'MANAGER'):
        response = case.client.get('/api/v1/projects/shared/memories?include_quarantined=true',
                                   headers=headers(case.actors['atlas', role]))
        assert response.status_code == 403
    response = case.client.get('/api/v1/projects/shared/memories?include_quarantined=true',
                               headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'))
    assert {item['id'] for item in response.json()} == {'public', 'visible'}
    assert next(item for item in response.json() if item['id'] == 'public')['quarantined'] is True


def test_restore_is_explicit_versioned_and_audited_without_content(memories):
    case = memories
    original = case.db.get_project_memory('public')
    assert review(case).status_code == 200
    assert review(case, restore=True, revision=2).json()['revision'] == 3
    current = case.db.get_project_memory('public')
    assert current['quarantined'] == 0
    assert {key: current[key] for key in ('title', 'content', 'tags', 'source_task_id', 'source_run_id')} == {
        key: original[key] for key in ('title', 'content', 'tags', 'source_task_id', 'source_run_id')}
    audits = case.db.get_audit_logs(entity_type='project_memory')
    assert {row['action'] for row in audits} == {'MEMORY_QUARANTINED', 'MEMORY_RESTORED'}
    assert all(row['actor'] == case.actors['atlas', 'ORG_ADMIN'].id for row in audits)
    assert all(row['details']['organization_id'] == 'atlas' for row in audits)
    assert 'private' not in json.dumps(audits)
    assert review(case, restore=True, revision=2).status_code == 409
    assert review(case, restore=True, revision=3).json()['revision'] == 3
    assert len(case.db.get_audit_logs(entity_type='project_memory')) == 2


def test_concurrent_same_revision_has_one_transition_and_one_audit(memories):
    case = memories
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: review(case), range(2)))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert case.db.get_project_memory('public')['revision'] == 2
    assert len(case.db.get_audit_logs(action='MEMORY_QUARANTINED')) == 1
    assert review(case, revision=2).json()['revision'] == 2
    assert len(case.db.get_audit_logs(action='MEMORY_QUARANTINED')) == 1


def test_blind_quarantine_exposes_only_metadata_and_restore_requires_lineage(memories):
    case = memories
    response = review(case, 'missing', reason='INVALID_PROVENANCE')
    assert response.status_code == 200
    assert set(response.json()) == {'id', 'project_id', 'revision', 'quarantined'}
    assert 'private' not in response.text and 'deleted-source' not in response.text
    assert review(case, 'missing', restore=True, revision=2).status_code == 404
    assert case.db.get_project_memory('missing')['quarantined'] == 1
    assert len(case.db.get_audit_logs(action='MEMORY_RESTORED')) == 0


def test_selected_department_controls_restore_after_blind_isolation(memories):
    case = memories
    assert review(case, 'restricted', department='atlas_engineering').status_code == 200
    assert review(case, 'restricted', restore=True, revision=2,
                  department='atlas_engineering').status_code == 404
    assert review(case, 'restricted', restore=True, revision=2).status_code == 200


@pytest.mark.parametrize('role', ['MEMBER', 'OPERATOR', 'MANAGER'])
def test_non_admin_review_is_denied_before_mutation(memories, role):
    case = memories
    assert review(case, role=role).status_code == 403
    assert review(case, restore=True, role=role).status_code == 403
    assert case.db.get_project_memory('public')['revision'] == 1
    assert case.db.get_audit_logs(entity_type='project_memory') == []


@pytest.mark.parametrize('body', [
    {'expected_revision': True, 'reason': 'POLICY_REVIEW'},
    {'expected_revision': 0, 'reason': 'POLICY_REVIEW'},
    {'expected_revision': '1', 'reason': 'POLICY_REVIEW'},
    {'expected_revision': 1, 'reason': 'arbitrary free text'},
    {'expected_revision': 1, 'reason': 'POLICY_REVIEW', 'actor_id': 'someone-else'},
])
def test_strict_review_payload_cannot_forge_revision_reason_or_actor(memories, body):
    case = memories
    response = case.client.post('/api/v1/projects/shared/memories/public/quarantine', json=body,
                                headers=headers(case.actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 422
    assert case.db.get_project_memory('public')['revision'] == 1


def test_foreign_or_wrong_project_memory_cannot_be_reviewed(memories):
    case = memories
    case.db.create_project_memory({'id': 'foreign-memory', 'project_id': 'foreign',
                                   'title': 'Foreign private', 'content': 'Foreign private'})
    assert review(case, 'foreign-memory').status_code == 404
    response = case.client.post('/api/v1/projects/foreign/memories/foreign-memory/quarantine',
        json={'expected_revision': 1, 'reason': 'POLICY_REVIEW'},
        headers=headers(case.actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 404
    assert case.db.get_project_memory('foreign-memory')['quarantined'] == 0


def test_audit_insert_failure_rolls_back_state_and_revision(memories):
    case = memories
    with case.db._get_connection() as conn:
        conn.execute("""CREATE TRIGGER reject_memory_audit BEFORE INSERT ON audit_logs
            WHEN NEW.action='MEMORY_QUARANTINED' BEGIN
            SELECT RAISE(ABORT, 'intentional audit failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        review(case)
    current = case.db.get_project_memory('public')
    assert current['quarantined'] == 0 and current['revision'] == 1
    assert case.db.get_audit_logs(entity_type='project_memory') == []


def test_existing_audit_api_commits_normally_and_caller_owned_transactions_roll_back(memories):
    case = memories
    audit = AuditRepository(case.db._get_connection)
    audit.log_audit('NORMAL_AUDIT', 'fixture', 'project', 'shared')
    assert len(case.db.get_audit_logs(action='NORMAL_AUDIT')) == 1
    with pytest.raises(RuntimeError):
        with case.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            audit.log_audit('ROLLED_BACK_AUDIT', 'fixture', 'project', 'shared', connection=conn)
            raise RuntimeError('intentional transaction rollback')
    assert case.db.get_audit_logs(action='ROLLED_BACK_AUDIT') == []


def test_quarantine_hides_historical_event_until_authorized_restore(memories):
    case = memories
    scope = EventScope(case.db, {'org_id': 'atlas', 'user_id': case.actors['atlas', 'MEMBER'].id})
    event = PlatformEvent(event_type='memory.created', project_id='shared', payload={'id': 'public'})
    assert scope.allows(event)
    review(case)
    assert not scope.allows(event)
    review(case, restore=True, revision=2)
    assert scope.allows(event)


def test_legacy_schema_upgrade_is_additive_and_preserves_existing_state(tmp_path):
    with sqlite3.connect(tmp_path / 'legacy-memory.db') as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE project_memories (id TEXT PRIMARY KEY,project_id TEXT,category TEXT,'
                     'title TEXT,content TEXT,tags TEXT,author_agent_id TEXT,created_at TEXT,updated_at TEXT)')
        conn.execute("INSERT INTO project_memories (id,project_id,category,title,content) "
                     "VALUES ('legacy','project','INSIGHT','Original','Original content')")
        initialize(conn)
        row = conn.execute("SELECT * FROM project_memories WHERE id='legacy'").fetchone()
        assert row['quarantined'] == 0 and row['revision'] == 1 and row['content'] == 'Original content'
        conn.execute("UPDATE project_memories SET quarantined=1,revision=2 WHERE id='legacy'")
        initialize(conn)
        row = conn.execute("SELECT * FROM project_memories WHERE id='legacy'").fetchone()
        assert row['quarantined'] == 1 and row['revision'] == 2 and row['content'] == 'Original content'


def test_admin_delete_of_quarantined_memory_still_requires_source_access(memories):
    case = memories
    assert review(case).status_code == 200
    assert case.client.delete('/api/v1/projects/shared/memories/public',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'])).status_code == 204
    assert review(case, 'restricted', department='atlas_engineering').status_code == 200
    assert case.client.delete('/api/v1/projects/shared/memories/restricted',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering')).status_code == 404
    assert case.db.get_project_memory('restricted') is not None


@pytest.mark.parametrize('restore', [False, True])
@pytest.mark.parametrize('change', ['disabled', 'demoted', 'service'])
def test_review_rejects_nonpersonal_or_revoked_admin(memories, monkeypatch, restore, change):
    case = memories
    assert review(case).status_code == 200
    auth = headers(case.actors['atlas', 'ORG_ADMIN'])
    if change == 'service':
        monkeypatch.setenv('PLATFORM_API_KEY', 'isolated-memory-review-service-key')
        monkeypatch.setenv('PLATFORM_API_KEY_ORG_ID', 'atlas')
        auth = {'X-API-Key': 'isolated-memory-review-service-key'}
    else:
        case.db.update_user(case.actors['atlas', 'ORG_ADMIN'].id,
            **({'status': 'INACTIVE'} if change == 'disabled' else {'role': 'MEMBER'}))
    action = 'restore' if restore else 'quarantine'
    payload = {'expected_revision': 2}
    if not restore:
        payload['reason'] = 'POLICY_REVIEW'
    response = case.client.post(f'/api/v1/projects/shared/memories/public/{action}', json=payload, headers=auth)
    assert response.status_code in {401, 403}
    assert case.db.get_project_memory('public')['revision'] == 2
    assert len(case.db.get_audit_logs(entity_type='project_memory')) == 1


def test_restore_rejects_extra_fields_without_changing_state(memories):
    case = memories
    assert review(case).status_code == 200
    response = case.client.post('/api/v1/projects/shared/memories/public/restore',
        json={'expected_revision': 2, 'reason': 'forged'},
        headers=headers(case.actors['atlas', 'ORG_ADMIN']))
    assert response.status_code == 422
    assert case.db.get_project_memory('public')['revision'] == 2
