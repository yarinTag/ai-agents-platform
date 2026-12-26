"""Normalize bounded reports. Only the trusted caller supplies exit and cleanup observations."""
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from .adapters import ADAPTER_READERS, MAX_BYTES, json_report, junit_report
from .definitions import digest
from .enums import FailureClass


@dataclass(frozen=True)
class Result:
    case_sha256: str
    verdict: str
    assertions: tuple[tuple[str, str], ...] = ()


def normalize(case, raw, *, exit_code, cleanup_confirmed, uncertain_effect=False):
    identity = digest(case.model_dump())
    if cleanup_confirmed is not True or uncertain_effect is not False:
        return Result(identity, 'BLOCKED')
    if type(exit_code) is not int or not 0 <= exit_code <= 125:
        return Result(identity, 'ERROR')
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        return Result(identity, 'ERROR')
    reader = ADAPTER_READERS.get(case.adapter)
    if reader is None:
        return Result(identity, 'ERROR')
    try:
        observations = reader(raw.decode('utf-8'))
        if set(observations) != set(case.assertions):
            return Result(identity, 'ERROR')
    except (ValueError, RecursionError, ET.ParseError, LookupError, OverflowError):
        return Result(identity, 'ERROR')
    states = set(observations.values())
    if 'ERROR' in states or exit_code and 'FAIL' not in states:
        verdict = 'ERROR'
    elif 'FAIL' in states:
        verdict = 'FAIL'
    elif 'SKIPPED' in states:
        verdict = 'SKIPPED'
    else:
        verdict = 'PASS'
    return Result(identity, verdict, tuple(sorted(observations.items())))


def classify_failure(case, result: Result, *, exit_code: int | None = None, timed_out: bool = False) -> FailureClass | None:
    """Deterministic failure classification for triage and quality gate reporting."""
    if result.verdict == 'PASS' or result.verdict == 'SKIPPED':
        return None
    if result.verdict == 'BLOCKED':
        return FailureClass.CLEANUP_UNCONFIRMED
    if timed_out:
        return FailureClass.INFRA_TIMEOUT
    if result.verdict == 'ERROR':
        return FailureClass.ADAPTER_MALFORMED
    if 'security' in getattr(case, 'tags', ()) or getattr(case, 'adapter', '') == 'security':
        return FailureClass.SECURITY_VIOLATION
    if getattr(case, 'adapter', '') == 'performance':
        return FailureClass.PERFORMANCE_REGRESSION
    if getattr(case, 'adapter', '') == 'ai_benchmark':
        return FailureClass.AI_QUALITY_DRIFT
    return FailureClass.ASSERTION_FAILURE


__all__ = ['MAX_BYTES', 'Result', 'json_report', 'junit_report', 'normalize', 'classify_failure']
