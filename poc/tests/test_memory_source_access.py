"""Real SQLite/FastAPI source-aware project memory visibility contracts."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.dependencies import get_event_bus
from config import ProjectConfig
from events import EventBus
from events import PlatformEvent
from backend.events.scope import EventScope
from runtime.models import AgentRun, TaskStatus
from poc.tests.test_access_policy import access_lab, headers


@pytest.fixture
def memories(access_lab, tmp_path):
    db, client, actors = access_lab
    for identifier, org in [('shared', 'atlas'), ('other', 'atlas'), ('foreign', 'boreal')]:
        db.save_project(ProjectConfig(id=identifier, name=identifier, description='Fixture',
                        working_directory=str(tmp_path / identifier), organization_id=org))
    for identifier, agent, project, org in [
        ('visible-source', 'atlas_engineering_agent', 'shared', 'atlas'),
        ('restricted-source', 'atlas_finance_agent', 'shared', 'atlas'),
        ('other-project-source', 'atlas_engineering_agent', 'other', 'atlas'),
        ('foreign-source', 'boreal_engineering_agent', 'shared', 'boreal'),
    ]:
        db.save_task_run(AgentRun(run_id=identifier, agent_id=agent, project_id=project,
            prompt='Fixture only', status=TaskStatus.COMPLETED, created_at=datetime.now(),
            organization_id=org))
    for identifier, source in [
        ('public', {}), ('visible', {'source_task_id': 'visible-source'}),
        ('restricted', {'source_run_id': 'restricted-source'}),
        ('combined', {'source_task_id': 'visible-source', 'source_run_id': 'restricted-source'}),
        ('missing', {'source_task_id': 'deleted-source'}),
        ('foreign-derived', {'source_run_id': 'foreign-source'}),
        ('wrong-project', {'source_task_id': 'other-project-source'}),
        ('empty-source', {'source_run_id': ''}),
    ]:
        db.create_project_memory({'id': identifier, 'project_id': 'shared', 'category': 'INSIGHT',
            'title': identifier + '-private-title', 'content': identifier + '-private-content', **source})
    bus = EventBus()
    client.app.dependency_overrides[get_event_bus] = lambda: bus
    queue, unsubscribe = bus.subscribe()
    try:
        yield SimpleNamespace(db=db, client=client, actors=actors, queue=queue)
    finally:
        unsubscribe()


def read(case, role='MEMBER', department=None):
    return case.client.get('/api/v1/projects/shared/memories',
                           headers=headers(case.actors['atlas', role], department=department))


def test_lists_and_context_exclude_inaccessible_source_content_and_counts(memories):
    case = memories
    response = read(case)
    assert response.status_code == 200
    assert {item['id'] for item in response.json()} == {'public', 'visible'}
    context = case.client.get('/api/v1/projects/shared/context-prompt',
                              headers=headers(case.actors['atlas', 'MEMBER']))
    assert context.status_code == 200
    assert context.json()['memories_count'] == 2
    assert 'visible-private-content' in context.json()['context_prompt']
    for identifier in ('restricted', 'combined', 'missing', 'foreign-derived', 'wrong-project', 'empty-source'):
        assert identifier + '-private' not in response.text + context.text


def test_every_declared_source_requires_current_membership(memories):
    case = memories
    user = case.actors['atlas', 'MEMBER']
    case.db.add_user_to_department(department_id='atlas_finance', user_id=user.id, role='MEMBER')
    assert {item['id'] for item in read(case).json()} == {'public', 'visible', 'restricted', 'combined'}
    case.db.remove_user_from_department('atlas_finance', user.id)
    assert {item['id'] for item in read(case).json()} == {'public', 'visible'}


def test_org_admin_and_selected_department_do_not_bypass_source_scope(memories):
    case = memories
    assert {item['id'] for item in read(case, 'ORG_ADMIN').json()} == {'public', 'visible', 'restricted', 'combined'}
    assert {item['id'] for item in read(case, 'ORG_ADMIN', 'atlas_engineering').json()} == {'public', 'visible'}


@pytest.mark.parametrize('sources', [
    {'source_task_id': 'restricted-source'}, {'source_run_id': 'foreign-source'},
    {'source_task_id': 'missing'}, {'source_run_id': ''},
    {'source_task_id': 'visible-source', 'source_run_id': 'restricted-source'},
    {'source_task_id': 'other-project-source'},
])
def test_creation_rejects_bad_source_before_memory_or_event_mutation(memories, sources):
    case = memories
    before = case.db.list_project_memories('shared', include_sourced=True)
    response = case.client.post('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'),
        json={'title': 'New insight', 'content': 'Untrusted candidate', **sources})
    assert response.status_code == 404
    assert response.json()['detail'] == 'Memory not found in the authorized project.'
    assert case.db.list_project_memories('shared', include_sourced=True) == before
    assert case.queue.empty()


def test_source_free_legacy_memories_remain_shared_and_keep_their_event_title(memories):
    case = memories
    response = case.client.post('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'),
        json={'title': 'Shared convention', 'content': 'Explicit shared knowledge'})
    assert response.status_code == 201
    assert response.json()['id'] in {item['id'] for item in case.db.list_project_memories('shared')}
    assert case.queue.get_nowait().payload['title'] == 'Shared convention'


def test_sourced_memory_is_visible_to_authorized_http_reader_but_not_unscoped_runtime(memories):
    case = memories
    response = case.client.post('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'),
        json={'title': 'Derived private title', 'content': 'Derived private content',
              'source_task_id': 'visible-source', 'source_run_id': 'visible-source'})
    assert response.status_code == 201
    memory_id = response.json()['id']
    assert memory_id in {item['id'] for item in read(case).json()}
    assert {item['id'] for item in case.db.list_project_memories('shared')} == {'public'}
    event = case.queue.get_nowait()
    assert event.payload == {'id': memory_id, 'category': 'INSIGHT'}
    assert 'private' not in str(event.payload)


def test_deleting_a_source_hides_the_derived_memory_without_rewriting_it(memories):
    case = memories
    with case.db._get_connection() as conn:
        conn.execute("DELETE FROM task_runs WHERE run_id='visible-source'")
    assert {item['id'] for item in read(case).json()} == {'public'}
    assert case.db.get_project_memory('visible')['source_task_id'] == 'visible-source'


def test_delete_requires_source_access_as_well_as_project_management(memories):
    case = memories
    denied = case.client.delete('/api/v1/projects/shared/memories/restricted',
                                 headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'))
    assert denied.status_code == 404
    assert case.db.get_project_memory('restricted') is not None
    allowed = case.client.delete('/api/v1/projects/shared/memories/restricted',
                                  headers=headers(case.actors['atlas', 'ORG_ADMIN']))
    assert allowed.status_code == 204
    assert case.db.get_project_memory('restricted') is None


def test_author_agent_cannot_be_forged_outside_current_scope(memories):
    case = memories
    response = case.client.post('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'ORG_ADMIN'], department='atlas_engineering'),
        json={'title': 'Candidate', 'content': 'Candidate', 'author_agent_id': 'boreal_engineering_agent'})
    assert response.status_code == 404
    assert case.queue.empty()


def test_category_filter_preserves_source_visibility(memories):
    case = memories
    response = case.client.get('/api/v1/projects/shared/memories?category=INSIGHT',
                               headers=headers(case.actors['atlas', 'MEMBER']))
    assert {item['id'] for item in response.json()} == {'public', 'visible'}
    assert {item['id'] for item in case.db.list_project_memories('shared', 'INSIGHT')} == {'public'}


def test_empty_author_is_rejected_before_storage(memories):
    case = memories
    response = case.client.post('/api/v1/projects/shared/memories',
        headers=headers(case.actors['atlas', 'ORG_ADMIN']),
        json={'title': 'Candidate', 'content': 'Candidate', 'author_agent_id': ''})
    assert response.status_code == 404
    assert case.queue.empty()


def test_selected_department_revocation_hides_even_source_free_events(memories):
    case = memories
    user = case.actors['atlas', 'MEMBER']
    case.db.add_user_to_department(department_id='atlas_finance', user_id=user.id, role='MEMBER')
    scope = EventScope(case.db, {'org_id': 'atlas', 'user_id': user.id,
                                'selected_department_id': 'atlas_engineering'})
    event = PlatformEvent(event_type='memory.created', project_id='shared', payload={'id': 'public'})
    assert scope.allows(event)
    case.db.remove_user_from_department('atlas_engineering', user.id)
    assert not scope.allows(event)


def test_existing_admin_only_memory_write_policy_is_preserved(memories):
    case = memories
    manager = headers(case.actors['atlas', 'MANAGER'])
    assert case.client.post('/api/v1/projects/shared/memories', headers=manager,
        json={'title': 'Candidate', 'content': 'Candidate'}).status_code == 403
    assert case.client.delete('/api/v1/projects/shared/memories/public', headers=manager).status_code == 403
    assert case.db.get_project_memory('public') is not None


def test_historical_event_titles_cannot_bypass_current_source_access(memories):
    case = memories
    user = case.actors['atlas', 'MEMBER']
    scope = EventScope(case.db, {'org_id': 'atlas', 'user_id': user.id})
    event = PlatformEvent(event_id='historical-memory-event', event_type='memory.created',
        project_id='shared', source='memory_api', payload={'id': 'restricted', 'title': 'Private title'})
    assert not scope.allows(event)
    case.db.add_user_to_department(department_id='atlas_finance', user_id=user.id, role='MEMBER')
    assert scope.allows(event)
    case.db.remove_user_from_department('atlas_finance', user.id)
    assert not scope.allows(event)
    with case.db._get_connection() as conn:
        conn.execute("DELETE FROM task_runs WHERE run_id='restricted-source'")
    assert not scope.allows(event)


def test_source_free_event_remains_visible_but_wrong_project_or_missing_memory_is_hidden(memories):
    case = memories
    user = case.actors['atlas', 'MEMBER']
    scope = EventScope(case.db, {'org_id': 'atlas', 'user_id': user.id})
    event = PlatformEvent(event_id='legacy-memory-event', event_type='memory.created',
        project_id='shared', source='memory_api', payload={'id': 'public', 'title': 'Shared title'})
    assert scope.allows(event)
    event.project_id = 'other'
    assert not scope.allows(event)
    event.project_id = 'shared'
    event.payload = {'id': 'missing-memory'}
    assert not scope.allows(event)
    event.payload = {'id': ['malformed']}
    assert not scope.allows(event)
