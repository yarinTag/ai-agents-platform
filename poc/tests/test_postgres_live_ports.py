"""Live PostgreSQL v5 domain ports, RLS isolation, and concurrent budget/lock fencing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3
import uuid

import pytest

from storage.backend_selection import (
    BackendSelectionError,
    StorageBackendConfig,
    verify_active_authority,
)
from storage.postgres_cutover_decisions import PostgresWorkflowCutoverDecisions
from storage.sqlite_cutover_fence import freeze_source
from storage.postgres_live_ports import (
    BudgetExceededError,
    LockConflictError,
    PostgresLivePorts,
)
from storage.workflow_history_postgres import WorkflowHistoryMigration
from storage.workflow_history_snapshot import extract_workflow_history
from poc.tests.cutover_test_support import single_org_source
from poc.tests.test_postgres_current_authority import add_roles
from poc.tests.test_configuration_migration import source
from poc.tests.test_execution_migration import history_source
from poc.tests.test_agent_migration import agent_source
from poc.tests.operational_migration_support import operational_source
from poc.tests.test_runner_postgres import journal


@pytest.fixture
def live_pg(operational_source, journal):
    add_roles(operational_source)
    with sqlite3.connect(operational_source) as conn:
        conn.execute(
            "UPDATE departments SET monthly_budget_usd = 2.0, budget_action = 'BLOCK' WHERE id = 'dept-org-a'"
        )
    namespace = 'live_ports_' + uuid.uuid4().hex[:20]
    migration = WorkflowHistoryMigration(journal.connect, namespace)
    snapshot = extract_workflow_history(operational_source, 'org-a')
    migration.apply(snapshot, expected_sha256=snapshot.sha256)
    ports = PostgresLivePorts(journal.connect, namespace)
    try:
        yield ports, journal.connect, namespace
    finally:
        from psycopg2 import sql
        with journal.transaction('org-a') as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(namespace)))


def test_live_ports_crud_personal_authority_and_no_cross_dept_takeover(live_pg):
    ports, _, _ = live_pg
    depts = ports.list_departments('org-a', 'manager')
    assert [d['id'] for d in depts] == ['dept-org-a']

    # Member cannot create agents (requires level 3); manager can.
    with pytest.raises(PermissionError):
        ports.save_agent('org-a', 'member', agent_id='ag-denied', name='Denied', department_id='dept-org-a')

    saved = ports.save_agent('org-a', 'manager', agent_id='ag-pg-1', name='PG Agent', department_id='dept-org-a')
    assert saved['id'] == 'ag-pg-1'
    assert any(a['id'] == 'ag-pg-1' for a in ports.list_agents('org-a', 'member'))

    # Org admin creates an agent in dept-other; dept-org-a manager cannot hijack or transfer it.
    ports.save_agent('org-a', 'user-org-a', agent_id='ag-other', name='Other', department_id='dept-other')
    with pytest.raises(PermissionError):
        ports.save_agent('org-a', 'manager', agent_id='ag-other', name='Hijack', department_id='dept-org-a')
    with pytest.raises(PermissionError):
        ports.save_agent('org-a', 'user-org-a', agent_id='ag-other', name='Transfer', department_id='dept-org-a')

    # Non-admin cannot list users or audit logs; admin sees agent.saved audit entries.
    with pytest.raises(PermissionError):
        ports.list_users('org-a', 'manager')
    with pytest.raises(PermissionError):
        ports.list_audit_logs('org-a', 'manager')
    with pytest.raises(ValueError):
        ports.list_audit_logs('org-a', 'user-org-a', limit=0)
    audits = ports.list_audit_logs('org-a', 'user-org-a', limit=10)
    assert any(a['action'] == 'agent.saved' and a['entity_id'] == 'ag-pg-1' for a in audits)


def test_concurrent_resource_lock_release_boundary_and_budget_fencing(live_pg):
    ports, _, _ = live_pg
    workflows = ports.list_workflows('org-a', 'operator')
    wf_id = workflows[0]['id']
    with pytest.raises(ValueError):
        ports.create_execution('org-a', 'operator', execution_id='bad', workflow_id=wf_id, status='COMPLETED')

    ports.create_execution('org-a', 'operator', execution_id='pg-exec-1', workflow_id=wf_id, status='RUNNING')
    ports.create_execution('org-a', 'operator', execution_id='pg-exec-2', workflow_id=wf_id, status='RUNNING')

    with pytest.raises(ValueError):
        ports.claim_resource_lock(
            'org-a', 'operator',
            department_id='dept-org-a', resource_key='repo:core', execution_id='pg-exec-1',
            pre_dispatch_seconds=0,
        )

    # Two concurrent callers race for the same resource lock; exactly one wins.
    def try_claim(exec_id):
        try:
            ports.claim_resource_lock(
                'org-a', 'operator',
                department_id='dept-org-a', resource_key='repo:core', execution_id=exec_id,
            )
            return 'won'
        except LockConflictError:
            return 'conflict'

    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(try_claim, ('pg-exec-1', 'pg-exec-2')))
    assert outcomes == ['conflict', 'won']

    # Active lock cannot be released by OPERATOR or even MANAGER while execution is RUNNING.
    with pytest.raises(PermissionError):
        ports.release_resource_lock(
            'org-a', 'operator', department_id='dept-org-a', resource_key='repo:core', execution_id='pg-exec-1'
        )
    assert ports.release_resource_lock(
        'org-a', 'manager', department_id='dept-org-a', resource_key='repo:core', execution_id='pg-exec-1'
    ) is False

    # Two concurrent $1.50 reservations against a $2.00 monthly budget; exactly one succeeds.
    now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)

    def try_reserve(idx):
        try:
            row = ports.reserve_department_budget(
                'org-a', 'operator',
                department_id='dept-org-a', execution_id='pg-exec-1', task_id=f't-{idx}',
                model='claude-sonnet', reserved_usd=1.50, now=now,
            )
            return ('reserved', row['id'])
        except BudgetExceededError:
            return ('exceeded', None)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(try_reserve, (1, 2)))
    statuses = sorted(r[0] for r in results)
    assert statuses == ['exceeded', 'reserved']
    won_id = next(r[1] for r in results if r[0] == 'reserved')

    # SETTLED without charged_usd and UNKNOWN with charged_usd are both rejected.
    with pytest.raises(ValueError):
        ports.settle_department_budget('org-a', 'operator', request_id=won_id, state='SETTLED', charged_usd=None)
    with pytest.raises(ValueError):
        ports.settle_department_budget('org-a', 'operator', request_id=won_id, state='UNKNOWN', charged_usd=0.25)

    # Settle to $0.25 actual spend; now a second $1.50 reservation fits ($0.25 + $1.50 < $2.00).
    settled = ports.settle_department_budget(
        'org-a', 'operator', request_id=won_id, state='SETTLED', charged_usd=0.25,
    )
    assert settled['state'] == 'SETTLED'
    second = ports.reserve_department_budget(
        'org-a', 'operator',
        department_id='dept-org-a', execution_id='pg-exec-1', task_id='t-after',
        model='claude-sonnet', reserved_usd=1.50, now=now,
    )
    assert second['state'] == 'RESERVED'

    # Settled terminal paused_clean execution can be retired by manager with audit entry.
    with ports.transaction('org-a') as cursor:
        cursor.execute(
            "UPDATE workflow_executions SET status = 'COMPLETED' WHERE organization_id = 'org-a' AND id = 'pg-exec-1'"
        )
        cursor.execute(
            """UPDATE workflow_resource_locks SET paused_clean = 1
               WHERE organization_id = 'org-a' AND execution_id = 'pg-exec-1'"""
        )
    # Find which execution won the lock; retire it if pg-exec-1 won, else mark pg-exec-2 terminal too.
    with ports.transaction('org-a') as cursor:
        cursor.execute(
            "UPDATE workflow_executions SET status = 'COMPLETED' WHERE organization_id = 'org-a' AND id = 'pg-exec-2'"
        )
        cursor.execute(
            """UPDATE workflow_resource_locks SET paused_clean = 1
               WHERE organization_id = 'org-a' AND execution_id = 'pg-exec-2'"""
        )
        cursor.execute(
            """SELECT execution_id FROM workflow_resource_locks
               WHERE organization_id = 'org-a' AND department_id = 'dept-org-a' AND resource_key = 'repo:core'"""
        )
        winner = cursor.fetchone()['execution_id']
    assert ports.release_resource_lock(
        'org-a', 'manager', department_id='dept-org-a', resource_key='repo:core', execution_id=winner
    ) is True
    audits = ports.list_audit_logs('org-a', 'user-org-a', limit=20)
    assert any(a['action'] == 'workflow.resource_lock.retired' and a['entity_id'] == winner for a in audits)


def test_verify_active_authority_enforces_staged_cutover_decision(single_org_source, journal):
    namespace = 'auth_ports_' + uuid.uuid4().hex[:20]
    migration = WorkflowHistoryMigration(journal.connect, namespace)
    snapshot = extract_workflow_history(single_org_source, 'org-a')
    migration.apply(snapshot, expected_sha256=snapshot.sha256)
    decisions = PostgresWorkflowCutoverDecisions(journal.connect, namespace)
    decisions.initialize('org-a', 'user-org-a')
    cutover_id = 'b' * 32
    cfg = StorageBackendConfig(
        backend='postgres',
        organization_id='org-a',
        recovery_epoch=1,
        authority_decision_id=cutover_id,
        namespace=namespace,
        profile='workflow-history',
    )
    try:
        # Fails closed before a STAGED decision exists.
        with pytest.raises(BackendSelectionError):
            verify_active_authority(cfg, connect=journal.connect)

        freeze_source(
            single_org_source, 'org-a', 'user-org-a', cutover_id,
            expected_sha256=snapshot.sha256, profile='workflow-history',
        )
        decisions.stage('org-a', single_org_source, 'user-org-a')
        proof = verify_active_authority(cfg, connect=journal.connect)
        assert proof.backend == 'postgres'
        assert proof.authority_decision_id == cutover_id
    finally:
        from psycopg2 import sql
        with journal.transaction('org-a') as cursor:
            cursor.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(namespace)))
