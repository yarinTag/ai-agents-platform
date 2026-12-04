"""Unexecuted real PostgreSQL policy capture/locking contracts, no runtime grant."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from governance.models import PolicyDocument, timestamp
from governance.store import capture
from storage.postgres_policy_view import PostgresPolicyView
from poc.tests.test_configuration_migration import source, migration
from poc.tests.test_postgres_current_authority import configured_store, rule
from poc.tests.test_runner_postgres import journal


def test_shared_capture_uses_pg_cursor_and_current_exact_policy_rows(source, migration):
    store = configured_store(source, migration)
    with store.transaction('org-a') as cursor:
        frozen = capture(PostgresPolicyView(cursor, 'org-a'), 'org-a', 'dept-org-a')
        assert frozen['organization_id'] == 'org-a' and frozen['department_id'] == 'dept-org-a'
        assert timestamp(frozen['captured_at']).tzinfo is not None
        assert len(frozen['policies']) == 2
        assert frozen['policies'][1]['revision'] == 0
    store.save_policy('org-a', 'department', 'dept-org-a',
                      PolicyDocument(rules=[rule()]), 0, actor_id='user-org-a')
    with store.transaction('org-a') as cursor:
        current = capture(PostgresPolicyView(cursor, 'org-a'), 'org-a', 'dept-org-a')
    assert current['policies'][1]['revision'] == 1
    assert current['policies'][1]['document']['rules'][0]['effect'] == 'deny'
    assert frozen['policies'][1]['revision'] == 0  # Returned capture never mutates.


@pytest.mark.parametrize('organization,department', [('org-b', 'dept-org-a'),
                                                    ('org-a', 'dept-org-b'), ('org-a', '')])
def test_capture_cannot_escape_the_scoped_transaction(source, migration, organization, department):
    store = configured_store(source, migration)
    with store.transaction('org-a') as cursor:
        with pytest.raises(PermissionError):
            capture(PostgresPolicyView(cursor, 'org-a'), organization, department)


def test_ambiguous_policy_json_cannot_be_captured_as_authority(source, migration):
    from storage.configuration_snapshot import MigrationConflict
    store = configured_store(source, migration)
    with store.transaction('org-a') as cursor:
        cursor.execute('UPDATE capability_policies SET document_json=%s WHERE scope_type=%s',
                       ('{"default":"deny","default":"legacy","rules":[]}', 'organization'))
    with store.transaction('org-a') as cursor:
        with pytest.raises(MigrationConflict, match='Invalid historical JSON'):
            capture(PostgresPolicyView(cursor, 'org-a'), 'org-a', 'dept-org-a')


def test_capture_locks_absent_department_policy_against_first_write(source, migration):
    store = configured_store(source, migration)

    def first_write():
        return store.save_policy('org-a', 'department', 'dept-org-a',
            PolicyDocument(default='deny'), 0, actor_id='user-org-a')

    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.transaction('org-a') as cursor:
            snapshot = capture(PostgresPolicyView(cursor, 'org-a'), 'org-a', 'dept-org-a')
            assert snapshot['policies'][1]['revision'] == 0
            future = pool.submit(first_write)
            deadline = time.monotonic() + 3
            while True:
                cursor.execute('SELECT pg_stat_clear_snapshot()')
                cursor.execute("SELECT 1 FROM pg_stat_activity WHERE pid<>pg_backend_pid() "
                    "AND wait_event_type='Lock' AND query LIKE 'SELECT id FROM organizations%'")
                if cursor.fetchone():
                    break
                assert time.monotonic() < deadline, 'Writer did not reach the held organization lock'
                time.sleep(0.02)
        assert future.result(timeout=3) == 1
