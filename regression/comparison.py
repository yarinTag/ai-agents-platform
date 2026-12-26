"""Baseline vs candidate comparison, cohort validation and flake detection (R4)."""
from typing import Any

from .definitions import digest


def detect_flakes(histories: dict[str, list[Any]]) -> dict[str, Any]:
    """Compute first-attempt pass rate, retry pass rate and flaky case list."""
    total = len(histories)
    if total == 0:
        return {'total_cases': 0, 'first_attempt_pass_rate': 0.0, 'retry_pass_rate': 0.0, 'flaky_cases': []}
    first_pass = 0
    final_pass = 0
    flaky: list[str] = []
    for key in sorted(histories):
        attempts = histories[key]
        if not attempts:
            continue
        verdicts = [a.verdict if hasattr(a, 'verdict') else a['verdict'] for a in attempts]
        if verdicts[0] == 'PASS':
            first_pass += 1
        if verdicts[-1] == 'PASS':
            final_pass += 1
        if len(set(verdicts)) > 1:
            flaky.append(key)
    return {
        'total_cases': total,
        'first_attempt_pass_rate': first_pass / total,
        'retry_pass_rate': final_pass / total,
        'flaky_cases': flaky,
    }


def compare_runs(
    *,
    baseline_id: str,
    baseline_cohort_sha256: str,
    candidate_run_id: str,
    candidate_cohort_sha256: str,
    baseline_cases: dict[str, str],
    candidate_cases: dict[str, str],
    baseline_p95_ms: float | None = None,
    candidate_p95_ms: float | None = None,
    max_p95_increase: float | None = None,
    baseline_ai_score: float | None = None,
    candidate_ai_score: float | None = None,
    max_ai_score_drop: float | None = None,
) -> dict[str, Any]:
    """Compare candidate evidence against an approved baseline in the exact same cohort."""
    if not baseline_cohort_sha256 or baseline_cohort_sha256 != candidate_cohort_sha256:
        payload = {
            'baseline_id': baseline_id,
            'candidate_run_id': candidate_run_id,
            'cohort_match': False,
            'verdict': 'INCONCLUSIVE',
            'reasons': ['cohort_mismatch'],
        }
        return {**payload, 'comparison_sha256': digest(payload)}

    all_keys = sorted(set(baseline_cases) | set(candidate_cases))
    new_failures = [k for k in all_keys if baseline_cases.get(k) == 'PASS' and candidate_cases.get(k) != 'PASS']
    fixed_cases = [k for k in all_keys if baseline_cases.get(k) != 'PASS' and candidate_cases.get(k) == 'PASS']
    persistent_failures = [k for k in all_keys if baseline_cases.get(k) != 'PASS' and candidate_cases.get(k) != 'PASS']

    reasons: list[str] = []
    if new_failures:
        reasons.append('new_case_failures')

    p95_delta_ratio = None
    if baseline_p95_ms is not None and candidate_p95_ms is not None and baseline_p95_ms > 0:
        p95_delta_ratio = (candidate_p95_ms - baseline_p95_ms) / baseline_p95_ms
        if max_p95_increase is not None and p95_delta_ratio > max_p95_increase:
            reasons.append('p95_regression')

    ai_score_delta = None
    if baseline_ai_score is not None and candidate_ai_score is not None:
        ai_score_delta = candidate_ai_score - baseline_ai_score
        if max_ai_score_drop is not None and (baseline_ai_score - candidate_ai_score) > max_ai_score_drop:
            reasons.append('ai_score_drop')

    verdict = 'FAIL' if reasons else 'PASS'
    payload = {
        'baseline_id': baseline_id,
        'candidate_run_id': candidate_run_id,
        'cohort_sha256': candidate_cohort_sha256,
        'cohort_match': True,
        'new_failures': new_failures,
        'fixed_cases': fixed_cases,
        'persistent_failures': persistent_failures,
        'p95_delta_ratio': p95_delta_ratio,
        'ai_score_delta': ai_score_delta,
        'reasons': reasons,
        'verdict': verdict,
    }
    return {**payload, 'comparison_sha256': digest(payload)}
