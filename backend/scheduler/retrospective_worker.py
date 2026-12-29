"""Opt-in background scanner proposing retrospective lessons from recent failures (Phase O1)."""
import asyncio
import logging
import os
import sqlite3
from typing import Any

from workflows.retrospective_engine import (
    ForbiddenRetrospectiveTargetError,
    run_retrospective_analysis,
)

logger = logging.getLogger(__name__)
POLL_SECONDS = 120


def is_enabled() -> bool:
    return os.getenv('PLATFORM_RETROSPECTIVE_WORKER', '').strip() == '1'


def _has_table(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone() is not None


def _collect_regression_failures(conn, *, org_id: str, dept_id: str, limit: int) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if _has_table(conn, 'regression_triage'):
        try:
            rows = conn.execute(
                """SELECT triage_id, run_id, case_key, role, status
                   FROM regression_triage
                   WHERE organization_id=? AND department_id=? AND status IN ('OPEN','ESCALATED','FAILED')
                   ORDER BY created_at DESC LIMIT ?""",
                (org_id, dept_id, limit),
            ).fetchall()
            for r in rows:
                candidates.append({
                    'source_kind': 'REGRESSION_FAILURE',
                    'source_id': f"triage:{r['triage_id']}",
                    'evidence_payload': {
                        'run_id': r['run_id'],
                        'case_key': r['case_key'],
                        'role': r['role'],
                        'reason': f"Regression triage {r['status']} on case {r['case_key']}",
                    },
                })
        except sqlite3.OperationalError:
            pass
    if _has_table(conn, 'regression_runs'):
        try:
            rows = conn.execute(
                """SELECT run_id, suite_id, status, verdict, blocked_reason
                   FROM regression_runs
                   WHERE organization_id=? AND department_id=?
                     AND (verdict IN ('FAIL','ERROR') OR status IN ('FAILED','RECOVERY_REQUIRED'))
                   ORDER BY created_at DESC LIMIT ?""",
                (org_id, dept_id, limit),
            ).fetchall()
            for r in rows:
                candidates.append({
                    'source_kind': 'REGRESSION_FAILURE',
                    'source_id': f"regression_run:{r['run_id']}",
                    'evidence_payload': {
                        'suite_id': r['suite_id'],
                        'status': r['status'],
                        'verdict': r['verdict'],
                        'reason': r['blocked_reason'] or f"Regression run {r['run_id']} ended with {r['verdict'] or r['status']}",
                    },
                })
        except sqlite3.OperationalError:
            pass
    return candidates


def _collect_workflow_failures(conn, *, org_id: str, dept_id: str, limit: int) -> list[dict[str, Any]]:
    if not _has_table(conn, 'workflow_executions') or not _has_table(conn, 'workflows'):
        return []
    candidates: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """SELECT we.id, we.workflow_id, we.status, we.error_message
               FROM workflow_executions we
               JOIN workflows w ON w.id = we.workflow_id
               WHERE w.organization_id=? AND we.department_id=? AND we.status IN ('FAILED','ERROR')
               ORDER BY we.created_at DESC LIMIT ?""",
            (org_id, dept_id, limit),
        ).fetchall()
        for r in rows:
            candidates.append({
                'source_kind': 'WORKFLOW_FAILURE',
                'source_id': f"workflow_exec:{r['id']}",
                'evidence_payload': {
                    'workflow_id': r['workflow_id'],
                    'status': r['status'],
                    'error': r['error_message'] or f"Workflow execution {r['id']} failed",
                },
            })
    except sqlite3.OperationalError:
        pass
    return candidates


def scan_and_propose_once(
    db,
    *,
    org_id: str,
    dept_id: str,
    actor_id: str = 'system_retrospective',
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Inspect recent regression/workflow failures and emit PROPOSED proposals (never auto-approves)."""
    clamped = max(1, min(int(limit), 100))
    proposals: list[dict[str, Any]] = []
    with db._get_connection() as conn:
        candidates = (
            _collect_regression_failures(conn, org_id=org_id, dept_id=dept_id, limit=clamped)
            + _collect_workflow_failures(conn, org_id=org_id, dept_id=dept_id, limit=clamped)
        )[:clamped]
        if not candidates:
            return []
        conn.execute('BEGIN IMMEDIATE')
        for cand in candidates:
            try:
                res = run_retrospective_analysis(
                    conn,
                    org_id=org_id,
                    dept_id=dept_id,
                    actor_id=actor_id,
                    source_kind=cand['source_kind'],
                    source_id=cand['source_id'],
                    evidence_payload=cand['evidence_payload'],
                    target_kind='MEMORY',
                )
                proposals.append(res['proposal'])
            except (ForbiddenRetrospectiveTargetError, ValueError):
                continue
        conn.commit()
    return proposals


async def run(db, stop, *, org_id: str | None = None, dept_id: str | None = None) -> None:
    if not is_enabled():
        return
    while not stop.is_set():
        if org_id and dept_id:
            try:
                await asyncio.to_thread(scan_and_propose_once, db, org_id=org_id, dept_id=dept_id)
            except Exception:
                logger.warning('Scheduled retrospective scan is temporarily unavailable.')
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            continue
