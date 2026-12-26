"""Real one-organization SQLite source and disposable v4 PostgreSQL fixture."""
import sqlite3

import pytest

from storage.operational_snapshot import extract_operational_history
from storage.postgres_cutover_decisions import PostgresCutoverDecisions
from tests.test_configuration_migration import source
from tests.test_execution_migration import history_source
from tests.test_agent_migration import agent_source
from tests.operational_migration_support import operational_source
from tests.test_operational_migration import operational_migration
from tests.test_runner_postgres import journal


@pytest.fixture
def single_org_source(operational_source):
    with sqlite3.connect(operational_source) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute("DELETE FROM workflow_revisions WHERE workflow_id='wf-org-b'")
        connection.execute("DELETE FROM workflows WHERE organization_id='org-b'")
        connection.execute("DELETE FROM departments WHERE organization_id='org-b'")
        connection.execute("DELETE FROM users WHERE organization_id='org-b'")
        connection.execute("DELETE FROM organizations WHERE id='org-b'")
    return operational_source


@pytest.fixture
def decisions(single_org_source, operational_migration):
    snapshot = extract_operational_history(single_org_source, 'org-a')
    operational_migration.apply(snapshot, expected_sha256=snapshot.sha256)
    journal = PostgresCutoverDecisions(operational_migration.connect, operational_migration.namespace)
    journal.initialize('org-a', 'user-org-a')
    return journal
