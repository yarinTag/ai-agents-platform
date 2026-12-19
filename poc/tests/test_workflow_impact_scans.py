"""Real SQLite scheduling and authorization contracts for background impact reads."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import time

import pytest

from backend.scheduler.impact_worker import poll_once
from backend.scheduler.engine import CronSchedulerEngine
from governance.store import capture
from integrations.github_impact import project_impact
from poc.tests.test_generic_governance_api import baseline
from poc.tests.test_workflow_impact import (CONNECTOR, SECRET, configure, confirmed_publication, payload)
from storage.external_identities import connector_settings
from storage.workflow_impact import record_observations
from storage.workflow_impact_scans import (FAILED_INTERVAL_SECONDS, LEASE_SECONDS, ImpactLeaseLost,
    claim, require_current, settle)
from workflows.impact_reconciliation import reconciliation_scope
from workflows.impact_tracker import due_publications

ORG, DEPARTMENT, EXECUTION = 'atlas', 'atlas_engineering', 'impact-run'


def personal_publication(db, now):
    confirmed_publication(db, now)
    context = {'initiator_id': 'atlas_OPERATOR', 'organization_id': ORG,
               'department_id': DEPARTMENT, 'governance': capture(db, ORG, DEPARTMENT)}
    with db._get_connection() as conn:
        conn.execute('INSERT INTO workflow_execution_tool_contexts(execution_id,context_json) VALUES (?,?)',
                     (EXECUTION, json.dumps(context)))


def test_due_scan_leases_serialize_and_fence_late_settlement(baseline, monkeypatch):
    db, _ = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    personal_publication(db, now)
    candidate, = due_publications(db, now)
    assert candidate['initiator_id'] == 'atlas_OPERATOR'
    with ThreadPoolExecutor(max_workers=2) as executor:
        active, = [value for value in executor.map(lambda _: claim(db, candidate, now), range(2)) if value]
    assert due_publications(db, now) == []
    rescan = claim(db, candidate, now + LEASE_SECONDS)
    assert rescan and rescan.token != active.token
    with db._get_connection() as conn:
        with pytest.raises(ImpactLeaseLost):
            settle(conn, active, now + LEASE_SECONDS)
        require_current(conn, rescan, now + LEASE_SECONDS)
        settle(conn, rescan, now + LEASE_SECONDS)
    assert not due_publications(db, now + LEASE_SECONDS)


def test_revoked_initiator_defers_scan_before_any_provider_request(baseline, monkeypatch):
    db, _ = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    personal_publication(db, now)
    subject, connector, _, _ = reconciliation_scope(
        db, ORG, EXECUTION, 'call_repo_impact', 'atlas_OPERATOR', check_revert=False, scheduled=True)
    assert (subject['execution_id'], connector.id) == (EXECUTION, CONNECTOR)
    db.update_user('atlas_OPERATOR', status='INACTIVE')
    assert poll_once(db)
    with db._get_connection() as conn:
        scan = conn.execute('SELECT next_scan_at,lease_token FROM workflow_pr_impact_scans').fetchone()
        assert scan['next_scan_at'] >= now + FAILED_INTERVAL_SECONDS
        assert scan['lease_token'] is None
        assert conn.execute('SELECT COUNT(*) FROM workflow_pr_impact_events').fetchone()[0] == 0


def test_abandoned_scan_cannot_commit_provider_observations(baseline, monkeypatch):
    db, _ = baseline
    configure(db, monkeypatch)
    now = int(time.time())
    personal_publication(db, now)
    candidate, = due_publications(db, now)
    abandoned = claim(db, candidate, now)
    current = claim(db, candidate, now + LEASE_SECONDS)
    data = json.dumps(payload(now)).encode()
    with db._get_connection() as conn:
        _, _, settings, version = connector_settings(conn, CONNECTOR)
    signature = 'sha256=' + hmac.new(SECRET.encode(), data, hashlib.sha256).hexdigest()
    observation = project_impact(data, {'x-github-event': 'pull_request', 'x-hub-signature-256': signature}, settings, now)
    with pytest.raises(ImpactLeaseLost):
        record_observations(db, CONNECTOR, version, [observation],
            settle=lambda conn: settle(conn, abandoned, now + LEASE_SECONDS))
    with db._get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM workflow_pr_impact_events').fetchone()[0] == 0
    assert record_observations(db, CONNECTOR, version, [observation],
        settle=lambda conn: settle(conn, current, now + LEASE_SECONDS)) == 1


@pytest.mark.asyncio
async def test_cron_lifecycle_runs_impact_only_when_workflows_are_enabled(baseline, monkeypatch):
    db, _ = baseline
    configure(db, monkeypatch)
    personal_publication(db, int(time.time()))
    db.update_user('atlas_OPERATOR', status='INACTIVE')
    scheduler = CronSchedulerEngine(db, None, workflow_impact_enabled=lambda: False)
    scheduler.start()
    try:
        assert scheduler._impact_task is None
    finally:
        await scheduler.stop()

    scheduler = CronSchedulerEngine(db, None, workflow_impact_enabled=lambda: True)
    scheduler.start()
    try:
        async with asyncio.timeout(5):
            while True:
                with db._get_connection() as conn:
                    settled = conn.execute("""SELECT 1 FROM workflow_pr_impact_scans
                        WHERE execution_id=? AND lease_token IS NULL AND next_scan_at>0""", (EXECUTION,)).fetchone()
                if settled:
                    break
                await asyncio.sleep(0.05)
    finally:
        await scheduler.stop()
    assert scheduler._impact_task is None
