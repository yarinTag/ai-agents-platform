"""Unexecuted actual PostgreSQL metadata decisions; no grant or external calls."""
import json

import pytest

from governance.models import PolicyDocument
from storage.postgres_decision_view import PostgresCapabilityInspector
from poc.tests.test_configuration_migration import source, migration
from poc.tests.test_postgres_current_authority import configured_store, rule
from poc.tests.test_runner_postgres import journal
from storage.operational_snapshot import extract_operational_history
from storage.postgres_operational_history import PostgresOperationalHistory
from poc.tests.test_postgres_current_authority import add_roles
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_operational_migration import operational_migration


def inspector(source, migration):
    store = configured_store(source, migration)
    with store.transaction('org-a') as cursor:
        cursor.execute('UPDATE mcp_connectors SET configuration=%s WHERE id=%s',
            (json.dumps({'allowed_repos': ['example/repository'], 'token': 'test-only-not-used',
                         'department_default_tools': ['list_issues']}), 'github-a'))
    return store, PostgresCapabilityInspector(store)


def inspect(view, **changes):
    return view.inspect('org-a', 'dept-org-a', 'github-a', 'github.list_issues',
                        'example/repository', **dict(dict(actor_id='operator'), **changes))


def test_shared_policy_evaluator_runs_on_current_pg_without_execution_permission(source, migration):
    store, view = inspector(source, migration)
    assert inspect(view)['decision'] == 'allowed'
    assert inspect(view)['non_executable']
    result = inspect(view, purpose='execution')
    assert result['decision'] == 'denied' and result['reason'] == 'DEPARTMENT_BUDGET_DENIED'
    store.save_policy('org-a', 'department', 'dept-org-a',
                      PolicyDocument(rules=[rule()]), 0, actor_id='user-org-a')
    result = inspect(view)
    assert result['decision'] == 'denied' and result['reason'] == 'POLICY_DENIED'


def test_inactive_department_grant_suppresses_github_inheritance(source, migration):
    store, view = inspector(source, migration)
    with store.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO department_mcp_access "
            "(id,organization_id,department_id,connector_id,allowed_tools,is_active) "
            "VALUES ('blocked','org-a','dept-org-a','github-a','*',0)")
    assert inspect(view)['reason'] == 'LEGACY_CEILING_DENIED'


def test_current_personal_revocation_and_configured_resources_are_rechecked(source, migration):
    store, view = inspector(source, migration)
    with store.transaction('org-a') as cursor:
        cursor.execute('UPDATE mcp_connectors SET configuration=%s WHERE id=%s',
                       ('{"allowed_repos":[],"token":"test-only"}', 'github-a'))
    assert inspect(view)['reason'] == 'RESOURCE_NOT_CONFIGURED'
    with store.transaction('org-a') as cursor:
        cursor.execute("UPDATE users SET status='SUSPENDED' WHERE id='operator'")
    with pytest.raises(PermissionError):
        inspect(view)


def test_unimplemented_gitlab_capability_never_becomes_granted(source, migration):
    _, view = inspector(source, migration)
    result = view.inspect('org-a', 'dept-org-a', 'github-a', 'gitlab.repository_snapshot',
                          '7', actor_id='operator')
    assert result['decision'] == 'denied' and result['reason'] == 'CAPABILITY_NOT_IMPLEMENTED'


@pytest.mark.parametrize('actor', ['', None, 'user-org-b'])
def test_no_service_or_foreign_actor_fallback(source, migration, actor):
    _, view = inspector(source, migration)
    with pytest.raises(PermissionError):
        inspect(view, actor_id=actor)


def test_agent_limits_use_the_same_scope_algorithm_on_current_pg_rows(operational_source, operational_migration):
    add_roles(operational_source)
    snapshot = extract_operational_history(operational_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    store = PostgresOperationalHistory(operational_migration.connect, operational_migration.namespace)
    with store.transaction('org-a') as cursor:
        cursor.execute('UPDATE mcp_connectors SET configuration=%s WHERE id=%s',
            (json.dumps({'allowed_repos': ['example/repository'], 'token': 'test-only-not-used',
                         'department_default_tools': ['list_issues']}), 'github-a'))
        cursor.execute("INSERT INTO mcp_tools (organization_id,id,connector_id,name) "
                       "VALUES ('org-a','issues-tool','github-a','list_issues')")
    view = PostgresCapabilityInspector(store)
    # Existing explicit GitLab-only agent row restricts the otherwise inherited
    # department GitHub grant; no permissive agent fallback is introduced.
    assert inspect(view, agent_id='agent-a')['reason'] == 'AGENT_CAPABILITY_DENIED'
    with store.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO mcp_agent_permissions (organization_id,id,agent_id,connector_id,tool_id) "
                       "VALUES ('org-a','issues-agent','agent-a','github-a','issues-tool')")
    assert inspect(view, agent_id='agent-a')['decision'] == 'allowed'
    with store.transaction('org-a') as cursor:
        cursor.execute("UPDATE agents SET department_id='dept-other' WHERE id='agent-a'")
    assert inspect(view, agent_id='agent-a')['reason'] == 'AGENT_OUTSIDE_SCOPE'
