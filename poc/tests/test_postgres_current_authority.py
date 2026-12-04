"""Unexecuted current PostgreSQL authority cases; real SQLite/PG, no service mocks."""
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from governance.models import PolicyDocument, PolicyRule
from storage.configuration_snapshot import extract_configuration
from storage.operational_snapshot import extract_operational_history
from storage.postgres_archive_authority import PostgresArchiveAuthority
from storage.postgres_authorized_configuration import PostgresAuthorizedConfiguration
from storage.postgres_authorized_history import PostgresAuthorizedHistory
from storage.postgres_identity import load_actor
from storage.postgres_operational_history import PostgresOperationalHistory
from poc.tests.test_configuration_migration import source, migration
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_operational_migration import operational_migration
from poc.tests.test_runner_postgres import journal


def add_roles(path):
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO departments (id,name,organization_id) VALUES ('dept-other','Other','org-a')")
        for role in ('MANAGER', 'OPERATOR', 'MEMBER'):
            user = role.lower()
            connection.execute('INSERT INTO users (id,organization_id,email,full_name,role,status) '
                'VALUES (?,?,?,?,?,?)', (user, 'org-a', user + '@example.invalid', user, role, 'ACTIVE'))
            connection.execute('INSERT INTO department_members (id,department_id,user_id,role) VALUES (?,?,?,?)',
                               ('member-' + user, 'dept-org-a', user, role))
        connection.execute('INSERT INTO mcp_connectors (id,name,provider,status,organization_id,configuration) '
            'VALUES (?,?,?,?,?,?)', ('github-a', 'GitHub', 'github', 'CONNECTED', 'org-a',
                json.dumps({'allowed_repos': ['example/repository'], 'department_default_tools': ['list_issues']})))


def configured_store(path, migration):
    add_roles(path)
    snapshot = extract_configuration(path, 'org-a')
    migration.apply(snapshot, expected_sha256=snapshot.sha256)
    return PostgresAuthorizedConfiguration(migration.connect, migration.namespace)


def rule(effect='deny', **changes):
    values = dict(id='restriction', capability_id='github.list_issues', connector_id='github-a',
                  resource_type='repository', resource_ids=['example/repository'], effect=effect)
    return PolicyRule(**{**values, **changes})


def test_workflow_roles_are_current_and_noop_cannot_bypass_revalidation(source, migration):
    store = configured_store(source, migration)
    assert store.get_workflow('org-a', 'wf-org-a', actor_id='member')['id'] == 'wf-org-a'
    with pytest.raises(PermissionError):
        store.update_workflow('org-a', 'wf-org-a', 1, {}, actor_id='member')
    changed = store.update_workflow('org-a', 'wf-org-a', 1, {'name': 'Authorized change'}, actor_id='operator')
    assert changed['revision'] == 2
    with migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE department_members SET role='MEMBER' WHERE user_id='operator'")
    with pytest.raises(PermissionError):
        store.update_workflow('org-a', 'wf-org-a', 2, {'name': 'Authorized change'}, actor_id='operator')
    with migration.transaction('org-a') as cursor:
        cursor.execute("SELECT actor_id,actor_label FROM workflow_revisions WHERE workflow_id='wf-org-a' AND revision=2")
        assert dict(cursor.fetchone()) == dict(actor_id='operator', actor_label='operator')


def test_workflow_move_requires_both_current_and_new_scope(source, migration):
    store = configured_store(source, migration)
    with pytest.raises(PermissionError):
        store.update_workflow('org-a', 'wf-org-a', 1, {'department_id': 'dept-other'}, actor_id='manager')
    with pytest.raises(PermissionError):
        store.update_workflow('org-a', 'wf-org-a', 1, {'department_id': 'dept-org-b'}, actor_id='user-org-a')
    with pytest.raises(PermissionError):
        store.get_workflow('org-a', 'wf-org-a', actor_id='user-org-a', selected_department='dept-other')


def test_managers_only_append_restrictions_using_existing_policy_algebra(source, migration):
    store = configured_store(source, migration)
    document = PolicyDocument(rules=[rule()])
    assert store.save_policy('org-a', 'department', 'dept-org-a', document, 0, actor_id='manager') == 1
    with pytest.raises(PermissionError):
        store.save_policy('org-a', 'department', 'dept-org-a', PolicyDocument(), 1, actor_id='manager')
    with pytest.raises(PermissionError):
        store.save_policy('org-a', 'department', 'dept-org-a',
            PolicyDocument(rules=[rule(), rule('allow', id='new-allow')]), 1, actor_id='manager')
    with pytest.raises(PermissionError):
        store.save_policy('org-a', 'organization', 'org-a', PolicyDocument(), 1, actor_id='manager')
    assert store.save_policy('org-a', 'department', 'dept-org-a',
        PolicyDocument(default='deny'), 1, actor_id='user-org-a') == 2


def test_inactive_override_suppresses_shared_github_inheritance(source, migration):
    store = configured_store(source, migration)
    with migration.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO department_mcp_access "
            "(id,organization_id,department_id,connector_id,allowed_tools,is_active) "
            "VALUES ('denial','org-a','dept-org-a','github-a','[]',0)")
    with pytest.raises(PermissionError):
        store.save_policy('org-a', 'department', 'dept-org-a', PolicyDocument(rules=[rule()]),
                          0, actor_id='manager')


def test_policy_exact_resources_and_current_user_selectors_are_rechecked(source, migration):
    store = configured_store(source, migration)
    with pytest.raises(ValueError, match='exact currently configured'):
        store.save_policy('org-a', 'organization', 'org-a',
            PolicyDocument(rules=[rule(resource_ids=['different/repository'])]), 1, actor_id='user-org-a')
    with pytest.raises(ValueError, match='outside the organization'):
        store.save_policy('org-a', 'organization', 'org-a',
            PolicyDocument(rules=[rule(user_ids=['user-org-b'])]), 1, actor_id='user-org-a')
    with pytest.raises(PermissionError):
        store.capture_policies('org-a', 'dept-org-a')


@pytest.mark.parametrize('identity', ['', None, 'user-org-b', 'missing'])
def test_no_service_or_foreign_personal_identity_fallback(source, migration, identity):
    store = configured_store(source, migration)
    with pytest.raises(PermissionError):
        store.get_workflow('org-a', 'wf-org-a', actor_id=identity)


def test_suspended_admin_does_not_reuse_old_role(source, migration):
    store = configured_store(source, migration)
    with migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE users SET status='SUSPENDED' WHERE id='user-org-a'")
    with pytest.raises(PermissionError):
        store.save_policy('org-a', 'organization', 'org-a', PolicyDocument(), 1, actor_id='user-org-a')


def test_policy_locks_keep_membership_revocation_ordered_until_transaction_end(source, migration):
    store = configured_store(source, migration)

    def revoke():
        with store.transaction('org-a') as cursor:
            cursor.execute("UPDATE department_members SET role='MEMBER' WHERE user_id='manager'")

    with ThreadPoolExecutor(max_workers=1) as workers:
        with store.transaction('org-a') as cursor:
            actor = load_actor(cursor, 'org-a', 'manager')
            assert actor.allows('dept-org-a', 3)
            with pytest.raises(TypeError):
                actor.departments['dept-other'] = 4
            future = workers.submit(revoke)
            deadline = time.monotonic() + 3
            while True:
                cursor.execute('SELECT pg_stat_clear_snapshot()')
                cursor.execute("SELECT 1 FROM pg_stat_activity WHERE pid<>pg_backend_pid() "
                    "AND wait_event_type='Lock' AND query LIKE 'UPDATE department_members%'")
                if cursor.fetchone():
                    break
                assert time.monotonic() < deadline, 'Revocation never reached the held membership lock'
                time.sleep(0.02)
        future.result(timeout=3)
    with pytest.raises(PermissionError):
        store.update_workflow('org-a', 'wf-org-a', 1, {}, actor_id='manager')


def test_archive_views_use_current_resource_roles_and_do_not_grant_resume(
        operational_source, operational_migration):
    add_roles(operational_source)
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    view = PostgresOperationalHistory(operational_migration.connect, operational_migration.namespace)
    authority = PostgresArchiveAuthority('org-a', 'manager')
    assert view.get_task('org-a', 'task-a', validator=authority.task)['archive_only']
    assert view.get_execution('org-a', 'exec-a', validator=authority.execution)['replay_allowed'] is False
    assert view.get_conversation('org-a', 'conversation-a', validator=authority.conversation)['archive_only']
    assert view.get_hosted_request('org-a', 'budget-a', validator=authority.budget)['state'] == 'UNKNOWN'
    with pytest.raises(PermissionError):
        view.load_frozen_context('org-a', 'exec-a', validator=authority.frozen_context)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE agents SET department_id='dept-other' WHERE id='agent-a'")
    with pytest.raises(PermissionError):
        view.get_task('org-a', 'task-a', validator=authority.task)


def test_policy_connector_duplicate_json_is_not_interpreted_as_a_grant(source, migration):
    store = configured_store(source, migration)
    with migration.transaction('org-a') as cursor:
        cursor.execute('UPDATE mcp_connectors SET configuration=%s WHERE id=%s',
            ('{"allowed_repos":[],"allowed_repos":["example/repository"]}', 'github-a'))
    from storage.configuration_snapshot import MigrationConflict
    with pytest.raises(MigrationConflict, match='Invalid historical JSON'):
        store.save_policy('org-a', 'organization', 'org-a',
            PolicyDocument(rules=[rule()]), 1, actor_id='user-org-a')


def test_bound_history_api_selects_private_context_authority_itself(operational_source, operational_migration):
    add_roles(operational_source)
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    view = PostgresAuthorizedHistory(operational_migration.connect, operational_migration.namespace)
    assert view.get_task('org-a', 'task-a', actor_id='manager')['archive_only']
    with pytest.raises(PermissionError):
        view.load_frozen_context('org-a', 'exec-a', actor_id='manager')
    assert view.load_frozen_context('org-a', 'exec-a', actor_id='user-org-a')['replay_allowed'] is False
    with pytest.raises(TypeError):
        view.get_task('org-a', 'task-a', actor_id='manager', validator=lambda *_: True)


def test_current_connector_scope_is_required_for_ingress_metadata(operational_source, operational_migration):
    add_roles(operational_source)
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    view = PostgresOperationalHistory(operational_migration.connect, operational_migration.namespace)
    authority = PostgresArchiveAuthority('org-a', 'manager')
    with pytest.raises(PermissionError):
        view.get_ingress_event('org-a', 'event-a', validator=authority.ingress)
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO department_mcp_access "
            "(id,organization_id,department_id,connector_id,allowed_tools,is_active) "
            "VALUES ('grant','org-a','dept-org-a','connector-a','[]',1)")
    assert view.get_ingress_event('org-a', 'event-a', validator=authority.ingress)['archive_only']
    with operational_migration.transaction('org-a') as cursor:
        cursor.execute("UPDATE department_mcp_access SET is_active=0 WHERE id='grant'")
    with pytest.raises(PermissionError):
        view.get_ingress_event('org-a', 'event-a', validator=authority.ingress)
