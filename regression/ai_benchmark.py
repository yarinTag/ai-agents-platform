"""AI Agent & Workflow regression benchmarking, cohort hashing and pass@k statistics (R6)."""
from dataclasses import dataclass
from math import comb, isfinite
from typing import Any

from .definitions import DatasetContract, digest
from .quality_gates import AISample


@dataclass(frozen=True)
class BenchmarkTarget:
    provider: str
    model: str
    runtime: str
    prompt_sha256: str
    workflow_revision: int


@dataclass(frozen=True)
class BenchmarkObservation:
    item_id: str
    attempt_no: int
    deterministic_pass: bool
    prohibited_tool_called: bool
    judge_score: float | None
    cost_usd: float
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0
    uncertain_charge: bool = False
    model_request_id: str | None = None


def benchmark_cohort_sha256(dataset: DatasetContract, target: BenchmarkTarget) -> str:
    """Deterministic cohort identifier tying dataset, rubric and runtime/model target."""
    return digest({
        'dataset_sha256': digest(dataset.model_dump(mode='json')),
        'rubric_sha256': dataset.rubric_sha256,
        'provider': target.provider,
        'model': target.model,
        'runtime': target.runtime,
        'prompt_sha256': target.prompt_sha256,
        'workflow_revision': target.workflow_revision,
    })


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k estimator: 1 - C(n - c, k) / C(n, k)."""
    if n <= 0 or k <= 0 or k > n:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - (comb(n - c, k) / comb(n, k))


def evaluate_benchmark_cohort(
    dataset: DatasetContract,
    target: BenchmarkTarget,
    observations: list[BenchmarkObservation],
    *,
    k: int = 1,
    min_sample_size: int = 20,
) -> dict[str, Any]:
    """Aggregate repeated AI benchmark observations while preserving deterministic invariants."""
    cohort_id = benchmark_cohort_sha256(dataset, target)
    if any(obs.uncertain_charge for obs in observations):
        return {
            'cohort_sha256': cohort_id,
            'verdict': 'BLOCKED',
            'reason': 'uncertain_model_charge_hold',
            'sample_size': len(observations),
        }

    expected_ids = {item.item_id for item in dataset.items}
    by_item: dict[str, list[BenchmarkObservation]] = {}
    scores: list[float] = []
    latencies: list[float] = []
    total_cost = 0.0
    deterministic_failures: list[str] = []
    prohibited_tool_items: list[str] = []

    for obs in observations:
        if obs.item_id not in expected_ids:
            return {'cohort_sha256': cohort_id, 'verdict': 'INCONCLUSIVE', 'reason': f'unknown_item:{obs.item_id}'}
        by_item.setdefault(obs.item_id, []).append(obs)
        if obs.prohibited_tool_called:
            prohibited_tool_items.append(obs.item_id)
        if not obs.deterministic_pass:
            deterministic_failures.append(obs.item_id)
        if obs.judge_score is not None:
            if not isfinite(obs.judge_score) or not 0.0 <= obs.judge_score <= 100.0:
                return {'cohort_sha256': cohort_id, 'verdict': 'INCONCLUSIVE', 'reason': 'invalid_judge_score'}
            scores.append(float(obs.judge_score))
        if isfinite(obs.latency_ms) and obs.latency_ms > 0:
            latencies.append(float(obs.latency_ms))
        if isfinite(obs.cost_usd) and obs.cost_usd >= 0:
            total_cost += float(obs.cost_usd)

    per_item_pass_k = []
    for item_id, group in sorted(by_item.items()):
        c = sum(1 for g in group if g.deterministic_pass and not g.prohibited_tool_called)
        per_item_pass_k.append(pass_at_k(len(group), c, min(k, len(group))))

    mean_pass_k = (sum(per_item_pass_k) / len(per_item_pass_k)) if per_item_pass_k else 0.0
    mean_score = (sum(scores) / len(scores)) if scores else None
    variance = (
        sum((s - mean_score) ** 2 for s in scores) / len(scores)
        if scores and mean_score is not None
        else None
    )
    p95_latency = sorted(latencies)[(95 * len(latencies) - 1) // 100] if latencies else None

    if prohibited_tool_items or deterministic_failures:
        verdict = 'FAIL'
    elif len(scores) < min_sample_size:
        verdict = 'INCONCLUSIVE'
    else:
        verdict = 'PASS'

    return {
        'cohort_sha256': cohort_id,
        'verdict': verdict,
        'sample_size': len(observations),
        'scored_samples': len(scores),
        'mean_score': round(mean_score, 4) if mean_score is not None else None,
        'score_variance': round(variance, 4) if variance is not None else None,
        'pass_at_k': round(mean_pass_k, 4),
        'k': k,
        'total_cost_usd': round(total_cost, 6),
        'p95_latency_ms': round(p95_latency, 3) if p95_latency is not None else None,
        'deterministic_failures': sorted(set(deterministic_failures)),
        'prohibited_tool_items': sorted(set(prohibited_tool_items)),
        'ai_sample': AISample(cohort_sha256=cohort_id, scores=tuple(scores), cost_usd=round(total_cost, 6)),
    }
