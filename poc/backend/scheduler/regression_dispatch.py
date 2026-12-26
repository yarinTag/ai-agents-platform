"""CI webhook deduplication, Cron regression dispatch and server-owned check-status projection (R9)."""
from typing import Any

from regression.definitions import ImpactMappingContract, RunRequest, Suite
from regression.impact import select_impacted_cases
from storage.regression_registry import Registry
from storage.regression_runs_repo import RunsRepository
from storage.regression_triage_repo import TriageAndTriggerRepository

_GATE_TO_CHECK_CONCLUSION = {
    'PASS': 'success',
    'FAIL': 'failure',
    'BLOCKED': 'action_required',
    'INCONCLUSIVE': 'neutral',
}


def dispatch_ci_trigger(
    registry: Registry,
    *,
    provider: str,
    delivery_id: str,
    repository: str,
    head_sha: str,
    suite_id: str,
    environment_id: str,
    changed_paths: list[str] | None = None,
    mapping: ImpactMappingContract | None = None,
) -> dict[str, Any]:
    """Deduplicate signed GitHub/GitLab webhook, compute impact selection and admit run."""
    triage_repo = TriageAndTriggerRepository(registry)
    runs_repo = RunsRepository(registry)
    suite_row = registry.latest('suite', suite_id)
    env_row = registry.latest('environment', environment_id)
    suite_data = suite_row['definition'].copy()
    suite_data.pop('workflow_sha256', None)
    suite_obj = Suite.model_validate(suite_data)
    all_case_keys = [c.key for c in suite_obj.cases]

    snapshot = select_impacted_cases(changed_paths or [], mapping, all_case_keys)
    trigger_type = 'GITHUB_PR' if provider == 'github' else 'GITLAB_MR' if provider == 'gitlab' else 'WEBHOOK'
    idempotency_key = f'ci-{provider}-{delivery_id}'[:96]
    run_req = RunRequest(
        suite_revision=suite_row['revision'],
        environment_id=environment_id,
        environment_revision=env_row['revision'],
        target_commit=head_sha,
        trigger_type=trigger_type,
        selected_cases=list(snapshot.selected_cases),
    )
    run = runs_repo.admit_run(suite_id, run_req, idempotency_key)
    receipt = triage_repo.record_trigger_receipt(
        provider=provider,
        delivery_id=delivery_id,
        repository=repository,
        head_sha=head_sha,
        suite_id=suite_id,
        run_id=run['run_id'],
        status='ADMITTED',
    )
    return {
        'receipt': receipt,
        'run': run,
        'selection': {
            'selected_cases': list(snapshot.selected_cases),
            'confidence': snapshot.confidence,
            'fallback_triggered': snapshot.fallback_triggered,
            'fallback_reason': snapshot.fallback_reason,
            'snapshot_sha256': snapshot.snapshot_sha256,
        },
    }


def dispatch_scheduled_regression(
    registry: Registry,
    *,
    suite_id: str,
    environment_id: str,
    target_commit: str,
    slot_key: str,
) -> dict[str, Any]:
    """Idempotent UTC Cron dispatch for nightly full regression suites."""
    suite_row = registry.latest('suite', suite_id)
    env_row = registry.latest('environment', environment_id)
    run_req = RunRequest(
        suite_revision=suite_row['revision'],
        environment_id=environment_id,
        environment_revision=env_row['revision'],
        target_commit=target_commit,
        trigger_type='CRON',
    )
    idempotency_key = f'cron-{suite_id[:24]}-{slot_key}'[:96]
    return RunsRepository(registry).admit_run(suite_id, run_req, idempotency_key)


def build_check_status_payload(run_record: dict[str, Any], gate_decision: dict[str, Any]) -> dict[str, Any]:
    """Build a server-owned GitHub/GitLab check status bound to the exact head SHA."""
    effective = gate_decision.get('effective_verdict') or gate_decision.get('verdict', 'INCONCLUSIVE')
    conclusion = _GATE_TO_CHECK_CONCLUSION.get(effective, 'neutral')
    return {
        'head_sha': run_record['target_commit'],
        'run_id': run_record['run_id'],
        'suite_id': run_record['suite_id'],
        'suite_revision': run_record['suite_revision'],
        'decision_sha256': gate_decision['decision_sha256'],
        'verdict': effective,
        'conclusion': conclusion,
        'pass_rate': gate_decision.get('pass_rate'),
        'flakes': gate_decision.get('flakes', 0),
    }
