"""Deterministic Impact-Based Regression selector with fail-closed full-suite fallback (R5)."""
from dataclasses import dataclass
from typing import Any

from .definitions import ImpactMappingContract, digest

DEFAULT_HIGH_RISK_PREFIXES = (
    'pyproject.toml',
    'requirements',
    'package-lock.json',
    'package.json',
    'Dockerfile',
    'docker-compose',
    '.github/workflows/',
    'poc/storage/',
    'poc/backend/security/',
    'poc/persistence.py',
)


@dataclass(frozen=True)
class SelectionSnapshot:
    selected_cases: tuple[str, ...]
    reasons: dict[str, tuple[str, ...]]
    confidence: float
    fallback_triggered: bool
    fallback_reason: str | None
    snapshot_sha256: str


def _normalize_path(path: str) -> str:
    return path.replace('\\', '/').lstrip('./')


def select_impacted_cases(
    changed_paths: list[str],
    mapping: ImpactMappingContract | None,
    all_case_keys: list[str],
    *,
    min_confidence: float = 0.8,
) -> SelectionSnapshot:
    """Map changed repository paths to test cases; fall back to full suite on any uncertainty."""
    all_sorted = tuple(sorted(set(all_case_keys)))
    if not changed_paths:
        return _full_fallback(all_sorted, 'empty_diff', 0.0)
    if mapping is None or not mapping.rules:
        return _full_fallback(all_sorted, 'missing_impact_mapping', 0.0)

    high_risk = tuple(DEFAULT_HIGH_RISK_PREFIXES) + tuple(mapping.high_risk_prefixes)
    valid_cases = set(all_sorted)
    selected_reasons: dict[str, list[str]] = {}
    mapped_files = 0

    for raw_path in changed_paths:
        path = _normalize_path(raw_path)
        if not path or '..' in path:
            return _full_fallback(all_sorted, 'unsafe_changed_path', 0.0)
        for risk_prefix in high_risk:
            if path.startswith(risk_prefix) or path == risk_prefix:
                return _full_fallback(all_sorted, f'high_risk_change:{risk_prefix}', 0.0)
        matched_any = False
        for rule in mapping.rules:
            prefix = _normalize_path(rule.path_prefix)
            if path == prefix or path.startswith(prefix):
                matched_any = True
                for case_key in rule.case_keys:
                    if case_key not in valid_cases:
                        return _full_fallback(all_sorted, f'mapping_drift:{case_key}', 0.0)
                    selected_reasons.setdefault(case_key, []).append(f'matched:{prefix}<-{path}')
        if matched_any:
            mapped_files += 1

    confidence = mapped_files / len(changed_paths)
    if confidence < min_confidence or not selected_reasons:
        return _full_fallback(all_sorted, f'low_confidence:{confidence:.2f}', confidence)

    selected = tuple(sorted(selected_reasons))
    reasons_frozen = {k: tuple(sorted(set(v))) for k, v in selected_reasons.items()}
    payload = {
        'selected_cases': list(selected),
        'reasons': {k: list(v) for k, v in reasons_frozen.items()},
        'confidence': round(confidence, 4),
        'fallback_triggered': False,
        'fallback_reason': None,
    }
    return SelectionSnapshot(
        selected_cases=selected,
        reasons=reasons_frozen,
        confidence=round(confidence, 4),
        fallback_triggered=False,
        fallback_reason=None,
        snapshot_sha256=digest(payload),
    )


def _full_fallback(all_cases: tuple[str, ...], reason: str, confidence: float) -> SelectionSnapshot:
    reasons = {k: (f'fallback:{reason}',) for k in all_cases}
    payload = {
        'selected_cases': list(all_cases),
        'reasons': {k: list(v) for k, v in reasons.items()},
        'confidence': round(confidence, 4),
        'fallback_triggered': True,
        'fallback_reason': reason,
    }
    return SelectionSnapshot(
        selected_cases=all_cases,
        reasons=reasons,
        confidence=round(confidence, 4),
        fallback_triggered=True,
        fallback_reason=reason,
        snapshot_sha256=digest(payload),
    )


def measure_false_negatives(snapshot: SelectionSnapshot, nightly_failed_cases: list[str]) -> dict[str, Any]:
    """Compare an impact selection snapshot against nightly full-suite failures."""
    selected = set(snapshot.selected_cases)
    failed = sorted(set(nightly_failed_cases))
    missed = [c for c in failed if c not in selected]
    caught = [c for c in failed if c in selected]
    return {
        'snapshot_sha256': snapshot.snapshot_sha256,
        'total_nightly_failures': len(failed),
        'caught_failures': caught,
        'missed_failures': missed,
        'false_negative_rate': (len(missed) / len(failed)) if failed else 0.0,
    }
