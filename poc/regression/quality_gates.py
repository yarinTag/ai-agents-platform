"""Pure evaluation for validated attempt histories. No publication authority."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from math import isfinite
from typing import Any

from .definitions import digest


@dataclass(frozen=True)
class Performance:
    cohort_sha256: str
    latency_ms: tuple[float, ...]

    def p95(self):
        if len(self.latency_ms) < 20 or any(type(v) not in (int, float)
                or not 0 < v <= 3600000 or not isfinite(v) for v in self.latency_ms):
            return None
        return sorted(self.latency_ms)[(95 * len(self.latency_ms) - 1) // 100]


@dataclass(frozen=True)
class AISample:
    cohort_sha256: str
    scores: tuple[float, ...]
    cost_usd: float

    def mean_score(self, min_sample_size: int) -> float | None:
        if len(self.scores) < min_sample_size:
            return None
        if any(type(v) not in (int, float) or not 0.0 <= v <= 100.0 or not isfinite(v) for v in self.scores):
            return None
        if type(self.cost_usd) not in (int, float) or not isfinite(self.cost_usd) or self.cost_usd < 0.0:
            return None
        return sum(self.scores) / len(self.scores)


def _waiver_active(waiver: dict[str, Any], now_iso: str) -> bool:
    if waiver.get('revoked_at'):
        return False
    expires = waiver.get('expires_at', '')
    return isinstance(expires, str) and expires > now_iso


def evaluate(
    suite,
    histories,
    *,
    plan_sha256,
    baseline=None,
    candidate=None,
    ai_baseline: AISample | None = None,
    ai_candidate: AISample | None = None,
    waivers: tuple[dict[str, Any], ...] = (),
    quarantined_cases: tuple[str, ...] = (),
):
    reasons = {'BLOCKED': [], 'FAIL': [], 'INCONCLUSIVE': []}
    passed = first_passed = flakes = 0
    gate = suite.gate
    quarantined_set = set(quarantined_cases)
    if set(histories) != {case.key for case in suite.cases}:
        reasons['INCONCLUSIVE'].append('case_set')
    for case in suite.cases:
        attempts = histories.get(case.key, ())
        if any(a.verdict == 'BLOCKED' for a in attempts):
            reasons['BLOCKED'].append(case.key)
            continue
        if not attempts or any(a.case_sha256 != digest(case.model_dump())
                or a.verdict not in {'PASS', 'FAIL'}
                or len(a.assertions) != len(case.assertions)
                or set(dict(a.assertions)) != set(case.assertions)
                or any(state not in {'PASS', 'FAIL'} for _, state in a.assertions)
                or (a.verdict == 'PASS') != all(state == 'PASS' for _, state in a.assertions)
                for a in attempts):
            reasons['INCONCLUSIVE'].append(case.key)
            continue
        first_passed += attempts[0].verdict == 'PASS'
        passed += attempts[-1].verdict == 'PASS'
        flakes += len({a.verdict for a in attempts}) > 1
        if 'security' in case.tags and any(a.verdict == 'FAIL' for a in attempts):
            reasons['FAIL'].append(case.key)
        elif (attempts[-1].verdict == 'FAIL'
              and set(case.tags).intersection(gate.required_tags)
              and case.key not in quarantined_set):
            reasons['FAIL'].append(case.key)
    count = len(suite.cases)
    if not reasons['INCONCLUSIVE'] and not reasons['BLOCKED'] and passed / count < gate.minimum_pass_rate:
        reasons['FAIL'].append('minimum_pass_rate')
    if flakes > gate.maximum_flakes:
        reasons['FAIL'].append('maximum_flakes')
    if gate.maximum_p95_increase is not None:
        if (not baseline or not candidate or not baseline.cohort_sha256
                or baseline.cohort_sha256 != candidate.cohort_sha256
                or baseline.p95() is None or candidate.p95() is None):
            reasons['INCONCLUSIVE'].append('performance_cohort')
        elif candidate.p95() > baseline.p95() * (1 + gate.maximum_p95_increase):
            reasons['FAIL'].append('p95_latency')
    if gate.ai is not None:
        min_n = gate.ai.minimum_sample_size
        cand_mean = ai_candidate.mean_score(min_n) if ai_candidate else None
        base_mean = ai_baseline.mean_score(min_n) if ai_baseline else None
        if (not ai_baseline or not ai_candidate or not ai_baseline.cohort_sha256
                or ai_baseline.cohort_sha256 != ai_candidate.cohort_sha256
                or cand_mean is None or base_mean is None):
            reasons['INCONCLUSIVE'].append('ai_cohort')
        else:
            if cand_mean < gate.ai.minimum_score:
                reasons['FAIL'].append('ai_minimum_score')
            if (base_mean - cand_mean) > gate.ai.maximum_score_drop:
                reasons['FAIL'].append('ai_score_drop')
            if ai_baseline.cost_usd > 0 and ai_candidate.cost_usd > ai_baseline.cost_usd * (1 + gate.ai.maximum_cost_increase):
                reasons['FAIL'].append('ai_cost_increase')

    evidence = {key: [asdict(a) for a in attempts] for key, attempts in histories.items()}
    raw_verdict = next((key for key, values in reasons.items() if values), 'PASS')
    decision = dict(plan_sha256=plan_sha256, suite_sha256=digest(suite.model_dump()),
                    attempts_sha256=digest(evidence), reasons=reasons, flakes=flakes,
                    first_pass_rate=first_passed / count, pass_rate=passed / count,
                    verdict=raw_verdict)
    if gate.maximum_p95_increase is not None:
        for name, sample in [('baseline', baseline), ('candidate', candidate)]:
            decision[name] = digest(asdict(sample)) if sample and sample.p95() is not None else None
    if waivers:
        security_cases = {c.key for c in suite.cases if 'security' in c.tags}
        now_iso = datetime.now(timezone.utc).isoformat()
        active = [w for w in waivers if _waiver_active(w, now_iso)]
        waived_rules = {w['rule_key'] for w in active}
        waived_cases = {ck for w in active for ck in w.get('case_keys', ())} - security_cases
        remaining_fail = [r for r in reasons['FAIL'] if r not in waived_rules and r not in waived_cases]
        effective = (
            'BLOCKED' if reasons['BLOCKED']
            else 'FAIL' if remaining_fail
            else 'INCONCLUSIVE' if reasons['INCONCLUSIVE']
            else 'PASS'
        )
        decision['effective_verdict'] = effective
        decision['applied_waivers'] = [w.get('waiver_id', w['rule_key']) for w in active]
    return {**decision, 'decision_sha256': digest(decision)}
