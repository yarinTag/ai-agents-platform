"""Run admission, state-machine transition guards and rerun eligibility (R1/R2)."""
from dataclasses import dataclass
from typing import Any

from .definitions import RunRequest, digest
from .enums import ACTIVE_RUN_STATUSES, RunStatus, TERMINAL_RUN_STATUSES

ALLOWED_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset({RunStatus.PREPARING, RunStatus.CANCELLED, RunStatus.INFRA_ERROR}),
    RunStatus.PREPARING: frozenset({RunStatus.RUNNING, RunStatus.CANCELLING, RunStatus.INFRA_ERROR, RunStatus.RECOVERY_REQUIRED}),
    RunStatus.RUNNING: frozenset({RunStatus.FINALIZING, RunStatus.CANCELLING, RunStatus.INFRA_ERROR, RunStatus.RECOVERY_REQUIRED}),
    RunStatus.CANCELLING: frozenset({RunStatus.CANCELLED, RunStatus.RECOVERY_REQUIRED}),
    RunStatus.RECOVERY_REQUIRED: frozenset({RunStatus.FINALIZING, RunStatus.CANCELLED}),
    RunStatus.FINALIZING: frozenset({RunStatus.COMPLETED, RunStatus.RECOVERY_REQUIRED, RunStatus.INFRA_ERROR}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.INFRA_ERROR: frozenset(),
}


class TransitionError(ValueError):
    """Raised when an invalid lifecycle transition is attempted."""


@dataclass(frozen=True)
class AdmittedRun:
    run_id: str
    plan_id: str
    plan_sha256: str
    suite_id: str
    suite_revision: int
    environment_id: str
    environment_revision: int
    target_commit: str
    trigger_type: str
    selected_cases: tuple[str, ...]
    status: RunStatus
    dispatch_authorized: bool


def validate_transition(current: str | RunStatus, target: str | RunStatus) -> RunStatus:
    """Enforce the strict regression run lifecycle state machine."""
    cur = RunStatus(current)
    nxt = RunStatus(target)
    if cur == nxt:
        return nxt
    if nxt not in ALLOWED_TRANSITIONS[cur]:
        raise TransitionError(f'Illegal run transition: {cur.value} -> {nxt.value}')
    return nxt


def request_fingerprint(suite_id: str, request: RunRequest) -> str:
    """Deterministic idempotency fingerprint for a run admission request."""
    return digest({'suite_id': suite_id, 'request': request.model_dump(mode='json')})


def resolve_selection(all_cases: list[dict[str, Any]], requested: list[str] | None) -> tuple[str, ...]:
    """Validate selected case subset and include all transitive DAG dependencies."""
    by_key = {c['key']: c for c in all_cases}
    if requested is None:
        return tuple(c['key'] for c in all_cases)
    unknown = set(requested) - by_key.keys()
    if unknown:
        raise ValueError(f'Unknown selected cases: {sorted(unknown)}')
    resolved: set[str] = set()
    stack = list(requested)
    while stack:
        key = stack.pop()
        if key in resolved:
            continue
        resolved.add(key)
        for dep in by_key[key].get('depends_on', ()):
            if dep not in resolved:
                stack.append(dep)
    return tuple(c['key'] for c in all_cases if c['key'] in resolved)


def is_terminal(status: str | RunStatus) -> bool:
    return RunStatus(status) in TERMINAL_RUN_STATUSES


def is_active(status: str | RunStatus) -> bool:
    return RunStatus(status) in ACTIVE_RUN_STATUSES


def validate_rerun_source(run_record: dict[str, Any]) -> None:
    """Only terminal runs with intact plan digests are eligible for rerun."""
    status = RunStatus(run_record['status'])
    if status not in TERMINAL_RUN_STATUSES:
        raise TransitionError(f'Cannot rerun active run in state {status.value}')
    if not run_record.get('plan_sha256') or not run_record.get('target_commit'):
        raise ValueError('Run is missing immutable plan or target commit binding')
