"""Atomic SQLite repository for regression runs, attempts, assertions and SSE events (R2)."""
from datetime import datetime, timezone
import json
import uuid
from typing import Any

from regression.admission import (
    TransitionError,
    request_fingerprint,
    resolve_selection,
    validate_rerun_source,
    validate_transition,
)
from regression.definitions import Preview, RunRequest, Suite, canonical, digest
from regression.enums import CaseVerdict, RunStatus
from .regression_registry import Conflict, Registry

_ATTEMPT_TO_CASE_VERDICT = {
    'PASS': CaseVerdict.PASSED.value,
    'FAIL': CaseVerdict.FAILED.value,
    'SKIPPED': CaseVerdict.SKIPPED.value,
    'BLOCKED': CaseVerdict.BLOCKED.value,
    'ERROR': CaseVerdict.ERROR.value,
}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunsRepository:
    """Scoped run execution repository sharing the caller's SQLite authority transaction."""

    def __init__(self, registry: Registry):
        self.registry = registry
        self.conn = registry.conn
        self.scope = registry.scope
        self.user = registry.user
        self.write_level = registry.write_level

    def _emit(self, run_id: str, event_type: str, payload: dict[str, Any]) -> None:
        self.conn.execute(
            """INSERT INTO regression_events (run_id,organization_id,department_id,event_type,payload_json)
               VALUES (?,?,?,?,?)""",
            (run_id, *self.scope, event_type, canonical(payload)),
        )

    def admit_run(self, suite_id: str, request: RunRequest, idempotency_key: str) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        fingerprint = request_fingerprint(suite_id, request)
        existing = self.conn.execute(
            """SELECT run_id, request_sha256 FROM regression_runs
               WHERE organization_id=? AND department_id=? AND idempotency_key=?""",
            (*self.scope, idempotency_key),
        ).fetchone()
        if existing:
            if existing['request_sha256'] != fingerprint:
                raise Conflict()
            return self.get_run(existing['run_id'])

        if request.plan_id:
            frozen = self.registry.plan(request.plan_id)
            if frozen['plan']['suite_id'] != suite_id:
                raise Conflict()
        else:
            preview_req = Preview(
                suite_revision=request.suite_revision,
                environment_id=request.environment_id,
                environment_revision=request.environment_revision,
                target_commit=request.target_commit,
            )
            frozen = self.registry.freeze(suite_id, preview_req, f'run:{idempotency_key}')

        plan = frozen['plan']
        suite_row = self.registry.latest('suite', suite_id)
        if suite_row['revision'] != plan['suite_revision']:
            raise Conflict()
        suite_data = suite_row['definition'].copy()
        suite_data.pop('workflow_sha256', None)
        suite_obj = Suite.model_validate(suite_data)
        all_cases = [c.model_dump(mode='json') for c in suite_obj.cases]
        selected = resolve_selection(all_cases, request.selected_cases)
        selected_set = set(selected)

        run_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_runs (
                run_id,organization_id,department_id,suite_id,suite_revision,
                environment_id,environment_revision,plan_id,plan_sha256,
                initiator_id,target_commit,trigger_type,idempotency_key,
                request_sha256,selection_json,status,baseline_id,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, *self.scope, suite_id, plan['suite_revision'],
                plan['environment_id'], plan['environment_revision'],
                frozen['plan_id'], frozen['plan_sha256'],
                self.user, plan['target_commit'], request.trigger_type,
                idempotency_key, fingerprint, canonical(list(selected)),
                RunStatus.QUEUED.value, request.baseline_id, now, now,
            ),
        )
        for case in all_cases:
            if case['key'] not in selected_set:
                continue
            self.conn.execute(
                """INSERT INTO regression_case_runs (
                    case_run_id,run_id,organization_id,department_id,
                    case_key,case_sha256,adapter,state,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    uuid.uuid4().hex, run_id, *self.scope,
                    case['key'], digest(case), case['adapter'],
                    'PENDING', now,
                ),
            )
        self._emit(run_id, 'run_admitted', {'status': RunStatus.QUEUED.value, 'cases': list(selected)})
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """SELECT * FROM regression_runs
               WHERE organization_id=? AND department_id=? AND run_id=?""",
            (*self.scope, run_id),
        ).fetchone()
        if not row:
            raise LookupError()
        data = dict(row)
        data['selected_cases'] = json.loads(data.pop('selection_json'))
        return data

    def list_runs(self, suite_id: str | None, limit: int, offset: int) -> list[dict[str, Any]]:
        if suite_id:
            rows = self.conn.execute(
                """SELECT * FROM regression_runs
                   WHERE organization_id=? AND department_id=? AND suite_id=?
                   ORDER BY created_at DESC LIMIT ? OFFSET ?""",
                (*self.scope, suite_id, limit, offset),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT * FROM regression_runs
                   WHERE organization_id=? AND department_id=?
                   ORDER BY created_at DESC LIMIT ? OFFSET ?""",
                (*self.scope, limit, offset),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item['selected_cases'] = json.loads(item.pop('selection_json'))
            out.append(item)
        return out

    def list_run_cases(self, run_id: str) -> list[dict[str, Any]]:
        self.get_run(run_id)
        cases = self.conn.execute(
            """SELECT * FROM regression_case_runs
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY case_key""",
            (*self.scope, run_id),
        ).fetchall()
        results = []
        for case_row in cases:
            item = dict(case_row)
            attempts = self.conn.execute(
                """SELECT * FROM regression_attempts
                   WHERE organization_id=? AND department_id=? AND case_run_id=?
                   ORDER BY attempt_no ASC""",
                (*self.scope, item['case_run_id']),
            ).fetchall()
            attempt_list = []
            for att in attempts:
                att_dict = dict(att)
                att_dict['cleanup_confirmed'] = bool(att_dict['cleanup_confirmed'])
                att_dict['uncertain_effect'] = bool(att_dict['uncertain_effect'])
                assertions = self.conn.execute(
                    """SELECT assertion_id, status, reason, evidence_ref FROM regression_assertions
                       WHERE attempt_id=? ORDER BY assertion_id""",
                    (att_dict['attempt_id'],),
                ).fetchall()
                att_dict['assertions'] = [dict(a) for a in assertions]
                attempt_list.append(att_dict)
            item['attempts'] = attempt_list
            results.append(item)
        return results

    def transition_run(
        self,
        run_id: str,
        new_status: str,
        *,
        verdict: str | None = None,
        workflow_execution_id: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        current = self.get_run(run_id)
        try:
            nxt = validate_transition(current['status'], new_status)
        except TransitionError as exc:
            raise Conflict() from exc
        now = _utc_iso()
        completed_at = now if nxt in {RunStatus.COMPLETED, RunStatus.CANCELLED, RunStatus.INFRA_ERROR} else current['completed_at']
        self.conn.execute(
            """UPDATE regression_runs
               SET status=?, verdict=COALESCE(?, verdict),
                   workflow_execution_id=COALESCE(?, workflow_execution_id),
                   blocked_reason=COALESCE(?, blocked_reason),
                   updated_at=?, completed_at=?
               WHERE organization_id=? AND department_id=? AND run_id=?""",
            (nxt.value, verdict, workflow_execution_id, reason, now, completed_at, *self.scope, run_id),
        )
        self._emit(run_id, 'status_changed', {'status': nxt.value, 'verdict': verdict, 'reason': reason})
        return self.get_run(run_id)

    def record_attempt(
        self,
        run_id: str,
        case_key: str,
        *,
        attempt_no: int,
        verdict: str,
        exit_code: int | None,
        cleanup_confirmed: bool,
        uncertain_effect: bool,
        assertions: list[tuple[str, str]],
        case_sha256: str,
        task_run_id: str | None = None,
        duration_ms: int | None = None,
    ) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        run = self.get_run(run_id)
        case_row = self.conn.execute(
            """SELECT * FROM regression_case_runs
               WHERE organization_id=? AND department_id=? AND run_id=? AND case_key=?""",
            (*self.scope, run_id, case_key),
        ).fetchone()
        if not case_row or case_row['case_sha256'] != case_sha256:
            raise Conflict()
        attempt_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_attempts (
                attempt_id,case_run_id,run_id,organization_id,department_id,
                case_key,attempt_no,case_sha256,verdict,exit_code,
                cleanup_confirmed,uncertain_effect,task_run_id,duration_ms,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                attempt_id, case_row['case_run_id'], run_id, *self.scope,
                case_key, attempt_no, case_sha256, verdict, exit_code,
                1 if cleanup_confirmed else 0, 1 if uncertain_effect else 0,
                task_run_id, duration_ms, now,
            ),
        )
        for assertion_id, status in assertions:
            self.conn.execute(
                """INSERT INTO regression_assertions (
                    assertion_row_id,attempt_id,run_id,organization_id,department_id,
                    assertion_id,status,created_at
                ) VALUES (?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, attempt_id, run_id, *self.scope, assertion_id, status, now),
            )
        mapped = _ATTEMPT_TO_CASE_VERDICT.get(verdict, CaseVerdict.ERROR.value)
        blocked_reason = None
        if not cleanup_confirmed or uncertain_effect or verdict == 'BLOCKED':
            mapped = CaseVerdict.BLOCKED.value
            blocked_reason = 'unconfirmed_cleanup_or_uncertain_effect'
        self.conn.execute(
            """UPDATE regression_case_runs
               SET state='TERMINAL', final_verdict=?, attempt_count=attempt_count+1,
                   blocked_reason=COALESCE(?, blocked_reason), updated_at=?
               WHERE case_run_id=?""",
            (mapped, blocked_reason, now, case_row['case_run_id']),
        )
        self._emit(run_id, 'attempt_recorded', {'case_key': case_key, 'attempt_no': attempt_no, 'verdict': verdict})
        if blocked_reason and run['status'] in {RunStatus.PREPARING.value, RunStatus.RUNNING.value, RunStatus.CANCELLING.value}:
            self.transition_run(run_id, RunStatus.RECOVERY_REQUIRED.value, verdict='BLOCKED', reason=blocked_reason)
        return {'attempt_id': attempt_id, 'case_key': case_key, 'attempt_no': attempt_no, 'verdict': verdict}

    def cancel_run(self, run_id: str, reason: str | None = None) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        run = self.get_run(run_id)
        if run['status'] == RunStatus.QUEUED.value:
            return self.transition_run(run_id, RunStatus.CANCELLED.value, verdict='INCONCLUSIVE', reason=reason or 'cancelled_before_dispatch')
        if run['status'] in {RunStatus.PREPARING.value, RunStatus.RUNNING.value}:
            return self.transition_run(run_id, RunStatus.CANCELLING.value, reason=reason or 'operator_stop_requested')
        if run['status'] in {RunStatus.CANCELLING.value, RunStatus.CANCELLED.value}:
            return run
        raise Conflict()

    def rerun(self, source_run_id: str, idempotency_key: str) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        source = self.get_run(source_run_id)
        try:
            validate_rerun_source(source)
        except (TransitionError, ValueError) as exc:
            raise Conflict() from exc
        req = RunRequest(
            suite_revision=source['suite_revision'],
            environment_id=source['environment_id'],
            environment_revision=source['environment_revision'],
            target_commit=source['target_commit'],
            trigger_type='RERUN',
            selected_cases=source['selected_cases'],
            baseline_id=source.get('baseline_id'),
        )
        return self.admit_run(source['suite_id'], req, idempotency_key)

    def poll_events(self, run_id: str, after_seq: int = 0, limit: int = 64) -> list[dict[str, Any]]:
        self.get_run(run_id)
        rows = self.conn.execute(
            """SELECT seq, event_type, payload_json, created_at FROM regression_events
               WHERE organization_id=? AND department_id=? AND run_id=? AND seq>?
               ORDER BY seq ASC LIMIT ?""",
            (*self.scope, run_id, after_seq, limit),
        ).fetchall()
        return [
            {
                'seq': r['seq'],
                'event_type': r['event_type'],
                'payload': json.loads(r['payload_json']),
                'created_at': r['created_at'],
            }
            for r in rows
        ]
