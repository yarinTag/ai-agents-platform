"""SQLite repository for baselines, comparisons, gate decisions, waivers and quarantine (R4)."""
from datetime import datetime, timezone
import json
import uuid
from typing import Any

from regression.definitions import BaselineContract, WaiverContract, canonical, digest
from regression.enums import RunStatus
from .regression_registry import Conflict, Registry


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class BaselinesRepository:
    """Scoped persistence for approved baselines, comparisons, gate decisions and waivers."""

    def __init__(self, registry: Registry):
        self.registry = registry
        self.conn = registry.conn
        self.scope = registry.scope
        self.user = registry.user
        self.write_level = registry.write_level

    def create_baseline(self, suite_id: str, contract: BaselineContract) -> dict[str, Any]:
        if self.write_level < 3:
            raise PermissionError()
        run = self.conn.execute(
            """SELECT * FROM regression_runs
               WHERE organization_id=? AND department_id=? AND run_id=? AND suite_id=?""",
            (*self.scope, contract.source_run_id, suite_id),
        ).fetchone()
        if not run or run['status'] != RunStatus.COMPLETED.value or run['verdict'] != 'PASS':
            raise Conflict()
        if (run['suite_revision'] != contract.suite_revision
                or run['environment_id'] != contract.environment_id
                or run['environment_revision'] != contract.environment_revision
                or run['target_commit'] != contract.target_commit):
            raise Conflict()
        quarantined = self.conn.execute(
            """SELECT 1 FROM regression_artifacts
               WHERE organization_id=? AND department_id=? AND run_id=? AND quarantined_at IS NOT NULL LIMIT 1""",
            (*self.scope, contract.source_run_id),
        ).fetchone()
        if quarantined:
            raise Conflict()
        cases = self.conn.execute(
            """SELECT case_key, final_verdict FROM regression_case_runs
               WHERE organization_id=? AND department_id=? AND run_id=? ORDER BY case_key""",
            (*self.scope, contract.source_run_id),
        ).fetchall()
        summary = {'cases': {r['case_key']: r['final_verdict'] for r in cases}}
        baseline_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_baselines (
                baseline_id,organization_id,department_id,suite_id,suite_revision,
                environment_id,environment_revision,source_run_id,target_commit,
                cohort_sha256,summary_json,approved_by,notes,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                baseline_id, *self.scope, suite_id, contract.suite_revision,
                contract.environment_id, contract.environment_revision,
                contract.source_run_id, contract.target_commit,
                contract.cohort_sha256, canonical(summary), self.user, contract.notes, now,
            ),
        )
        return self.get_baseline(baseline_id)

    def get_baseline(self, baseline_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            'SELECT * FROM regression_baselines WHERE organization_id=? AND department_id=? AND baseline_id=?',
            (*self.scope, baseline_id),
        ).fetchone()
        if not row:
            raise LookupError()
        data = dict(row)
        data['summary'] = json.loads(data.pop('summary_json'))
        return data

    def list_baselines(self, suite_id: str, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT * FROM regression_baselines
               WHERE organization_id=? AND department_id=? AND suite_id=?
               ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            (*self.scope, suite_id, limit, offset),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['summary'] = json.loads(d.pop('summary_json'))
            out.append(d)
        return out

    def save_gate_decision(self, run_id: str, decision: dict[str, Any]) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        decision_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_gate_decisions (
                decision_id,run_id,organization_id,department_id,
                plan_sha256,decision_json,decision_sha256,verdict,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                decision_id, run_id, *self.scope,
                decision['plan_sha256'], canonical(decision),
                decision['decision_sha256'], decision['verdict'], now,
            ),
        )
        return self.get_gate_decision(run_id)

    def get_gate_decision(self, run_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """SELECT * FROM regression_gate_decisions
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY created_at DESC LIMIT 1""",
            (*self.scope, run_id),
        ).fetchone()
        if not row:
            raise LookupError()
        data = dict(row)
        data['decision'] = json.loads(data.pop('decision_json'))
        return data

    def save_comparison(self, run_id: str, baseline_id: str, comparison: dict[str, Any]) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        comparison_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_comparisons (
                comparison_id,run_id,baseline_id,organization_id,department_id,
                comparison_json,comparison_sha256,verdict,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                comparison_id, run_id, baseline_id, *self.scope,
                canonical(comparison), comparison['comparison_sha256'],
                comparison['verdict'], now,
            ),
        )
        return {'comparison_id': comparison_id, 'run_id': run_id, 'baseline_id': baseline_id, **comparison}

    def list_comparisons(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT * FROM regression_comparisons
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY created_at DESC""",
            (*self.scope, run_id),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['comparison'] = json.loads(d.pop('comparison_json'))
            out.append(d)
        return out

    def create_waiver(self, run_id: str, contract: WaiverContract) -> dict[str, Any]:
        if self.write_level < 3:
            raise PermissionError()
        if contract.rule_key.lower() in {'security', 'blocked', 'cleanup_unconfirmed'}:
            raise Conflict()
        run = self.conn.execute(
            'SELECT 1 FROM regression_runs WHERE organization_id=? AND department_id=? AND run_id=?',
            (*self.scope, run_id),
        ).fetchone()
        if not run:
            raise LookupError()
        waiver_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_waivers (
                waiver_id,run_id,organization_id,department_id,rule_key,
                case_keys_json,reason,approved_by,expires_at,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                waiver_id, run_id, *self.scope, contract.rule_key,
                canonical(contract.case_keys), contract.reason,
                self.user, contract.expires_at, now,
            ),
        )
        return {
            'waiver_id': waiver_id,
            'run_id': run_id,
            'rule_key': contract.rule_key,
            'case_keys': contract.case_keys,
            'reason': contract.reason,
            'approved_by': self.user,
            'expires_at': contract.expires_at,
            'created_at': now,
        }

    def list_waivers(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT * FROM regression_waivers
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY created_at DESC""",
            (*self.scope, run_id),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['case_keys'] = json.loads(d.pop('case_keys_json'))
            out.append(d)
        return out
