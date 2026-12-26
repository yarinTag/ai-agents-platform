"""SQLite repository for agentic failure triage and CI/webhook trigger receipts (R7/R9)."""
from datetime import datetime, timezone
import json
import uuid
from typing import Any

from regression.agentic_triage import fingerprint_failure
from regression.definitions import TriageRequest, canonical
from regression.enums import TriageStatus
from .regression_registry import Conflict, Registry


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TriageAndTriggerRepository:
    """Scoped persistence for triage proposals and deduplicated CI trigger receipts."""

    def __init__(self, registry: Registry):
        self.registry = registry
        self.conn = registry.conn
        self.scope = registry.scope
        self.user = registry.user
        self.write_level = registry.write_level

    def create_triage(
        self,
        run_id: str,
        request: TriageRequest,
        *,
        failure_class: str = 'ASSERTION_FAILURE',
        failed_assertions: list[str] | None = None,
        proposal: dict[str, Any] | None = None,
        evidence_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        if self.write_level < 2:
            raise PermissionError()
        case_row = self.conn.execute(
            """SELECT case_sha256, final_verdict FROM regression_case_runs
               WHERE organization_id=? AND department_id=? AND run_id=? AND case_key=?""",
            (*self.scope, run_id, request.case_key),
        ).fetchone()
        if not case_row:
            raise LookupError()
        fp = fingerprint_failure(
            case_key=request.case_key,
            case_sha256=case_row['case_sha256'],
            failure_class=failure_class,
            failed_assertions=failed_assertions or [],
        )
        triage_id = uuid.uuid4().hex
        now = _utc_iso()
        body = proposal or {
            'hypothesis': f'Bounded {request.role} analysis requested for {request.case_key}',
            'max_cycles': request.max_cycles,
            'draft_pr_only': True,
        }
        self.conn.execute(
            """INSERT INTO regression_triage (
                triage_id,run_id,organization_id,department_id,case_key,
                fingerprint_sha256,role,status,proposal_json,evidence_refs_json,
                budget_cap_usd,created_by,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                triage_id, run_id, *self.scope, request.case_key,
                fp, request.role, TriageStatus.PROPOSED.value,
                canonical(body), canonical(evidence_refs or []),
                request.budget_cap_usd, self.user, now, now,
            ),
        )
        return self.get_triage(triage_id)

    def get_triage(self, triage_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            'SELECT * FROM regression_triage WHERE organization_id=? AND department_id=? AND triage_id=?',
            (*self.scope, triage_id),
        ).fetchone()
        if not row:
            raise LookupError()
        data = dict(row)
        data['proposal'] = json.loads(data.pop('proposal_json'))
        data['evidence_refs'] = json.loads(data.pop('evidence_refs_json'))
        return data

    def list_triage(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT * FROM regression_triage
               WHERE organization_id=? AND department_id=? AND run_id=?
               ORDER BY created_at DESC""",
            (*self.scope, run_id),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['proposal'] = json.loads(d.pop('proposal_json'))
            d['evidence_refs'] = json.loads(d.pop('evidence_refs_json'))
            out.append(d)
        return out

    def record_trigger_receipt(
        self,
        *,
        provider: str,
        delivery_id: str,
        repository: str,
        head_sha: str,
        suite_id: str,
        run_id: str | None = None,
        status: str = 'ADMITTED',
    ) -> dict[str, Any]:
        """Deduplicate signed GitHub/GitLab/Cron trigger deliveries by (org, provider, delivery_id)."""
        if self.write_level < 2:
            raise PermissionError()
        existing = self.conn.execute(
            """SELECT * FROM regression_trigger_receipts
               WHERE organization_id=? AND provider=? AND delivery_id=?""",
            (self.scope[0], provider, delivery_id),
        ).fetchone()
        if existing:
            if existing['head_sha'] != head_sha or existing['repository'] != repository:
                raise Conflict()
            return {**dict(existing), 'deduplicated': True}
        receipt_id = uuid.uuid4().hex
        now = _utc_iso()
        self.conn.execute(
            """INSERT INTO regression_trigger_receipts (
                receipt_id,organization_id,department_id,provider,delivery_id,
                repository,head_sha,suite_id,run_id,status,created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (receipt_id, *self.scope, provider, delivery_id, repository, head_sha, suite_id, run_id, status, now),
        )
        return {
            'receipt_id': receipt_id,
            'organization_id': self.scope[0],
            'department_id': self.scope[1],
            'provider': provider,
            'delivery_id': delivery_id,
            'repository': repository,
            'head_sha': head_sha,
            'suite_id': suite_id,
            'run_id': run_id,
            'status': status,
            'created_at': now,
            'deduplicated': False,
        }
