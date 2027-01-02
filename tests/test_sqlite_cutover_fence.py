"""Real SQLite source freeze and application connection authority contracts."""
from contextlib import closing
import shutil
import sqlite3

import pytest

from storage.configuration_snapshot import MigrationConflict
from storage.connection import ConnectionStore, SourceAuthorityUnavailable
from storage.source_authority import CONFIG_ENV, configured_source_authority
from storage.operational_snapshot import extract_operational_history
from storage.sqlite_cutover_fence import freeze_source, inspect_frozen
from tests.cutover_test_support import single_org_source, domain_source
from storage.domain_history_archive import preview
from storage.workflow_history_snapshot import extract_workflow_history
from tests.test_configuration_migration import source
from tests.test_execution_migration import history_source
from tests.test_agent_migration import agent_source
from tests.operational_migration_support import operational_source


def freeze(path, identifier='a' * 32):
    snapshot = extract_operational_history(path, 'org-a')
    return freeze_source(path, 'org-a', 'user-org-a', identifier, expected_sha256=snapshot.sha256)


def test_schema_archive_checks_digest_and_connector(single_org_source):
    from storage.mcp_tool_approvals import record_discovered_tool, approve_tool_schema
    from storage.domain_history_archive import capture
    with closing(sqlite3.connect(single_org_source)) as conn, conn:
        conn.row_factory = sqlite3.Row
        key = dict(org_id='org-a', connector_id='connector-a', tool_name='read_file')
        record_discovered_tool(conn, **key, schema_obj={'type': 'object'})
        approve_tool_schema(conn, **key, actor_id='user-org-a')
        assert capture(conn, 'org-a')['mcp_tool_schema_approvals'][0]['status'] == 'APPROVED'
        conn.execute("UPDATE mcp_tool_schema_approvals SET latest_schema_json='{}'")
        with pytest.raises(MigrationConflict, match='schema hash mismatch'):
            capture(conn, 'org-a')
        conn.execute("UPDATE mcp_tool_schema_approvals SET connector_id='foreign'")
        with pytest.raises(MigrationConflict, match='foreign schema approval'):
            capture(conn, 'org-a')


def test_domain_freeze_binds_preview_and_quarantine(domain_source):
    archive = preview(domain_source, 'org-a')
    assert archive['counts']['agent_domain_quarantine'] == 1
    snapshot = extract_workflow_history(domain_source, 'org-a')
    assert snapshot.report()['agent_domain_archive']['sha256'] == archive['sha256']
    args = dict(expected_sha256=snapshot.sha256, profile='workflow-history')
    with pytest.raises(MigrationConflict, match='reviewed preview'):
        freeze_source(domain_source, 'org-a', 'user-org-a', 'b' * 32, **args)
    proof = freeze_source(domain_source, 'org-a', 'user-org-a', 'b' * 32,
                          expected_domain_sha256=archive['sha256'], **args)
    assert inspect_frozen(domain_source, 'org-a') == proof
    with closing(sqlite3.connect(domain_source)) as conn, conn:
        with pytest.raises(sqlite3.Error, match='SOURCE_AUTHORITY_FROZEN'):
            conn.execute('DELETE FROM agent_domain_quarantine')
        conn.execute('DROP TRIGGER domain_freeze_agent_domain_quarantine_delete')
    with pytest.raises(MigrationConflict, match='guards changed'):
        inspect_frozen(domain_source, 'org-a')


@pytest.mark.parametrize('mutation', [
    "UPDATE agent_domains SET head_version=2",
    "UPDATE agent_domains SET active_writer_attempt_id='busy'",
    "UPDATE agent_domains SET project_id='unowned'",
    "UPDATE agent_domain_quarantine SET organization_id='foreign'",
    "DROP TRIGGER agent_domain_versions_no_UPDATE; UPDATE agent_domain_versions SET manifest_json='[]'",
])
def test_invalid_domain_history_rejected(domain_source, mutation):
    with closing(sqlite3.connect(domain_source)) as conn, conn:
        conn.executescript(mutation)
    with pytest.raises(MigrationConflict, match='Agent domain archive'):
        preview(domain_source, 'org-a')


def test_activation_rejects_populated_unmapped_journals(single_org_source):
    from storage.postgres_installation import require_complete_inventory
    with closing(sqlite3.connect(single_org_source)) as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS "future""journal" (id TEXT)')
        require_complete_inventory(connection)
        connection.execute('INSERT INTO "future""journal" VALUES (?)', ('pending',))
        with pytest.raises(MigrationConflict, match='outside v5 migration inventory'):
            require_complete_inventory(connection)


def test_freeze_blocks_new_and_previously_open_prepared_writers(single_org_source):
    old = sqlite3.connect(single_org_source)
    try:
        statement = "UPDATE task_runs SET result=result WHERE run_id='task-a'"
        old.execute(statement)
        old.commit()
        proof = freeze(single_org_source)
        with pytest.raises(sqlite3.Error, match='SOURCE_AUTHORITY_FROZEN'):
            old.execute(statement)
        old.rollback()
        assert inspect_frozen(single_org_source, 'org-a') == proof
        with sqlite3.connect(single_org_source) as connection:
            for statement in ("DELETE FROM users WHERE id='user-org-a'",
                              "INSERT INTO platform_settings(key,value) VALUES ('new','value')",
                              "UPDATE agents SET name='changed' WHERE id='agent-a'"):
                with pytest.raises(sqlite3.Error, match='SOURCE_AUTHORITY_FROZEN'):
                    connection.execute(statement)
                connection.rollback()
    finally:
        old.close()


def test_freeze_is_idempotent_and_never_an_execution_receipt(single_org_source):
    proof = freeze(single_org_source)
    again = freeze_source(single_org_source, 'org-a', 'user-org-a', 'a' * 32,
                          expected_sha256=proof.snapshot_sha256)
    assert proof == again and proof.report()['dispatch_allowed'] is False
    with pytest.raises(MigrationConflict, match='Another frozen source'):
        freeze_source(single_org_source, 'org-a', 'user-org-a', 'b' * 32,
                      expected_sha256=proof.snapshot_sha256)


def test_source_preview_change_rolls_back_without_installing_fence(single_org_source):
    snapshot = extract_operational_history(single_org_source, 'org-a')
    with sqlite3.connect(single_org_source) as connection:
        connection.execute("UPDATE task_runs SET result='changed' WHERE run_id='task-a'")
    with pytest.raises(MigrationConflict, match='Source changed'):
        freeze_source(single_org_source, 'org-a', 'user-org-a', 'a' * 32, expected_sha256=snapshot.sha256)
    with sqlite3.connect(single_org_source) as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='platform_authority_fence'").fetchone() is None
        connection.execute("UPDATE task_runs SET result='still writable' WHERE run_id='task-a'")


def test_multi_tenant_database_cannot_be_frozen_by_one_tenant_admin(operational_source):
    snapshot = extract_operational_history(operational_source, 'org-a')
    with pytest.raises(MigrationConflict, match='exactly one organization'):
        freeze_source(operational_source, 'org-a', 'user-org-a', 'a' * 32, expected_sha256=snapshot.sha256)
    with sqlite3.connect(operational_source) as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='platform_authority_fence'").fetchone() is None


def test_source_guard_tampering_is_not_a_valid_frozen_receipt(single_org_source):
    freeze(single_org_source)
    with sqlite3.connect(single_org_source) as connection:
        connection.execute('DROP TRIGGER cutover_guard_task_runs_update')
    with pytest.raises(MigrationConflict, match='trigger inventory changed'):
        inspect_frozen(single_org_source, 'org-a')


def test_copying_frozen_source_does_not_transfer_physical_identity(single_org_source, tmp_path):
    freeze(single_org_source)
    destination = tmp_path / 'copied.sqlite'
    shutil.copyfile(single_org_source, destination)
    with pytest.raises(MigrationConflict, match='receipt or guard integrity'):
        inspect_frozen(destination, 'org-a')


def test_ordinary_connection_cannot_delete_freeze_control(single_org_source):
    freeze(single_org_source)
    with sqlite3.connect(single_org_source) as connection:
        with pytest.raises(sqlite3.Error):
            connection.execute('DELETE FROM platform_authority_fence')
        connection.rollback()
    assert inspect_frozen(single_org_source, 'org-a').report()['source_state'] == 'FROZEN'


def test_application_connections_and_schema_startup_refuse_a_frozen_source(single_org_source):
    def initialize_tables():
        with store.connect() as connection:
            connection.execute('CREATE TABLE bootstrap_probe(id INTEGER PRIMARY KEY)')

    store = ConnectionStore(single_org_source, initialize_tables)
    with store.connect() as connection:
        assert connection.execute("SELECT 1 FROM organizations WHERE id='org-a'").fetchone()
    proof = freeze(single_org_source)
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        with store.connect():
            pytest.fail('Frozen source yielded an application connection.')
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        store.initialize()
    fresh = ConnectionStore(single_org_source, lambda: None)
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        with fresh.connect():
            pytest.fail('Fresh application accessed the frozen source.')
    assert inspect_frozen(single_org_source, 'org-a') == proof


def test_observed_cutover_source_cannot_self_heal_after_file_loss(single_org_source):
    freeze(single_org_source)
    store = ConnectionStore(single_org_source, lambda: pytest.fail('Missing cutover source was recreated.'))
    with pytest.raises(SourceAuthorityUnavailable, match='frozen for cutover'):
        with store.connect():
            pytest.fail('Frozen source yielded an application connection.')
    moved = single_org_source.with_name('retained-frozen.sqlite')
    single_org_source.rename(moved)
    with pytest.raises(SourceAuthorityUnavailable, match='cutover source is missing'):
        with store.connect():
            pytest.fail('Missing cutover source yielded an application connection.')
    assert not single_org_source.exists() and moved.exists()
    with sqlite3.connect(single_org_source) as replacement:
        replacement.execute('CREATE TABLE unrelated(id INTEGER PRIMARY KEY)')
    with pytest.raises(SourceAuthorityUnavailable, match='control is absent'):
        with store.connect():
            pytest.fail('Replacement file inherited the source authority.')


def test_ordinary_application_database_preserves_self_healing(tmp_path):
    path = tmp_path / 'ordinary.sqlite'

    def initialize_tables():
        with store.connect() as connection:
            assert connection.in_transaction
            with closing(sqlite3.connect(path, timeout=0)) as competitor:
                with pytest.raises(sqlite3.OperationalError, match='locked'):
                    competitor.execute('BEGIN IMMEDIATE')
            connection.execute('CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY)')

    store = ConnectionStore(path, initialize_tables)
    store.initialize()
    path.unlink()
    with store.connect() as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='records'").fetchone()
        assert not connection.execute('SELECT * FROM records').fetchall()


def test_application_refuses_an_incompatible_reserved_authority_control(tmp_path):
    path = tmp_path / 'invalid-control.sqlite'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE platform_authority_fence(id INTEGER PRIMARY KEY)')
    store = ConnectionStore(path, lambda: pytest.fail('Incompatible authority control was initialized.'))
    with pytest.raises(SourceAuthorityUnavailable, match='control is unavailable'):
        with store.connect():
            pytest.fail('Malformed authority control yielded an application connection.')


def test_invalid_external_authority_configuration_cannot_create_a_database(tmp_path, monkeypatch):
    from persistence import DatabaseManager

    path = tmp_path / 'missing.sqlite'
    config = tmp_path / 'authority.json'
    config.write_text('{"organization_id":"org-a","organization_id":"org-b"}', encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(config))
    with pytest.raises(SourceAuthorityUnavailable, match='configuration is invalid'):
        configured_source_authority(path)
    with pytest.raises(SourceAuthorityUnavailable, match='configuration is invalid'):
        DatabaseManager(path)
    assert not path.exists()
