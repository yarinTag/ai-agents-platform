"""Deterministic failure fingerprinting and bounded 6-role agentic remediation (R7)."""
from dataclasses import dataclass
from typing import Any

from .definitions import digest
from .enums import TriageRole

PROTECTED_REGRESSION_PREFIXES = (
    'poc/regression/quality_gates.py',
    'poc/regression/definitions.py',
    'poc/tests/',
    'baselines/',
)


@dataclass(frozen=True)
class RoleAuthority:
    role: TriageRole
    read_only: bool
    can_open_draft_pr: bool
    can_merge: bool
    can_modify_gate_or_baseline: bool
    requires_manager_approval: bool


ROLE_AUTHORITY: dict[TriageRole, RoleAuthority] = {
    TriageRole.TEST_PLANNER: RoleAuthority(TriageRole.TEST_PLANNER, True, False, False, False, True),
    TriageRole.TEST_GENERATOR: RoleAuthority(TriageRole.TEST_GENERATOR, False, True, False, False, True),
    TriageRole.TEST_EXECUTOR: RoleAuthority(TriageRole.TEST_EXECUTOR, True, False, False, False, False),
    TriageRole.FAILURE_ANALYZER: RoleAuthority(TriageRole.FAILURE_ANALYZER, True, False, False, False, False),
    TriageRole.FIX_AGENT: RoleAuthority(TriageRole.FIX_AGENT, False, True, False, False, True),
    TriageRole.REVIEW_AGENT: RoleAuthority(TriageRole.REVIEW_AGENT, True, False, False, False, False),
}


def fingerprint_failure(
    *,
    case_key: str,
    case_sha256: str,
    failure_class: str,
    failed_assertions: list[str],
    stack_projection: str = '',
) -> str:
    """Deterministic failure fingerprint for clustering across runs and retries."""
    normalized_stack = ' '.join(stack_projection.strip().split())[:512]
    return digest({
        'case_key': case_key,
        'case_sha256': case_sha256,
        'failure_class': failure_class,
        'failed_assertions': sorted(set(failed_assertions)),
        'stack_projection': normalized_stack,
    })


def cluster_failures(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group failure records by deterministic fingerprint_sha256."""
    clusters: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        fp = rec['fingerprint_sha256']
        clusters.setdefault(fp, []).append(rec)
    return [
        {
            'fingerprint_sha256': fp,
            'count': len(items),
            'case_keys': sorted({i['case_key'] for i in items}),
            'sample': items[0],
        }
        for fp, items in sorted(clusters.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    ]


def validate_remediation_cycle(
    *,
    cycle_no: int,
    max_cycles: int,
    spent_usd: float,
    budget_cap_usd: float,
    prior_fingerprints: list[str],
    current_fingerprint: str,
) -> dict[str, Any]:
    """Enforce bounded remediation loops, budget ceiling and no-progress halt."""
    if cycle_no > max_cycles:
        return {'allowed': False, 'reason': 'max_cycles_exceeded'}
    if spent_usd >= budget_cap_usd:
        return {'allowed': False, 'reason': 'budget_cap_reached'}
    if prior_fingerprints and prior_fingerprints[-1] == current_fingerprint:
        return {'allowed': False, 'reason': 'no_progress_detected'}
    return {'allowed': True, 'reason': None}


def validate_patch_scope(touched_paths: list[str]) -> dict[str, Any]:
    """Flag any attempt to weaken tests, baselines or quality gates for independent manager approval."""
    protected = []
    for raw in touched_paths:
        norm = raw.replace('\\', '/').lstrip('./')
        if any(norm.startswith(prefix) for prefix in PROTECTED_REGRESSION_PREFIXES):
            protected.append(norm)
    return {
        'draft_pr_only': True,
        'protected_paths_touched': sorted(set(protected)),
        'requires_independent_manager_approval': bool(protected),
    }
