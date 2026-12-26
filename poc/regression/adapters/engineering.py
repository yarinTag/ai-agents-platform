"""Engineering & AI adapters: API, Playwright, Visual, Database, Performance, Security, AI Benchmark (R3/R6)."""
from .base import parse_strict_json, validate_finite_number, validate_safe_ref


def _bool_assertions(data: dict) -> dict[str, str]:
    assertions = data.get('assertions')
    if not isinstance(assertions, dict) or not assertions:
        raise ValueError('Missing assertions object')
    if any(type(v) is not bool for v in assertions.values()):
        raise ValueError('Boolean assertion values required')
    return {k: 'PASS' if v else 'FAIL' for k, v in assertions.items()}


def api_report(text: str) -> dict[str, str]:
    """HTTP assertions: status, headers, schema, latency bounds, target allowlist."""
    data = parse_strict_json(text)
    allowed_keys = {'assertions', 'status_code', 'latency_ms', 'target_host'}
    if not set(data).issubset(allowed_keys):
        raise ValueError('Unexpected API report keys')
    if 'status_code' in data and (type(data['status_code']) is not int or not 100 <= data['status_code'] <= 599):
        raise ValueError('Invalid HTTP status_code')
    if 'latency_ms' in data:
        validate_finite_number(data['latency_ms'], min_val=0.0, max_val=3600000.0)
    return _bool_assertions(data)


def playwright_report(text: str) -> dict[str, str]:
    """Playwright Chromium locator/RTL assertions with bounded trace/screenshot refs."""
    data = parse_strict_json(text)
    if not set(data).issubset({'assertions', 'browser', 'rtl', 'artifacts'}):
        raise ValueError('Unexpected Playwright report keys')
    if 'browser' in data and data['browser'] != 'chromium':
        raise ValueError('Only chromium browser evidence is accepted')
    if 'rtl' in data and type(data['rtl']) is not bool:
        raise ValueError('rtl must be boolean')
    for ref in data.get('artifacts', ()):
        validate_safe_ref(ref)
    return _bool_assertions(data)


def visual_report(text: str) -> dict[str, str]:
    """Visual diff evidence: normalized viewport, pixel diff ratio vs threshold, approved masks."""
    data = parse_strict_json(text)
    required = {'assertions', 'pixel_diff_ratio', 'threshold', 'viewport'}
    if not required.issubset(data.keys()) or not set(data).issubset(required | {'masks', 'artifacts'}):
        raise ValueError('Invalid Visual report schema')
    ratio = validate_finite_number(data['pixel_diff_ratio'], min_val=0.0, max_val=1.0)
    threshold = validate_finite_number(data['threshold'], min_val=0.0, max_val=1.0)
    obs = _bool_assertions(data)
    if ratio > threshold:
        return {k: 'FAIL' for k in obs}
    return obs


def database_report(text: str) -> dict[str, str]:
    """Database fixture checks: migrations, integrity, RLS assertions, rollback proof."""
    data = parse_strict_json(text)
    if not set(data).issubset({'assertions', 'engine', 'rollback_confirmed'}):
        raise ValueError('Unexpected Database report keys')
    if data.get('engine') not in (None, 'sqlite', 'postgresql'):
        raise ValueError('Unsupported database engine')
    if 'rollback_confirmed' in data and type(data['rollback_confirmed']) is not bool:
        raise ValueError('rollback_confirmed must be boolean')
    obs = _bool_assertions(data)
    if data.get('rollback_confirmed') is False:
        return {k: 'FAIL' for k in obs}
    return obs


def performance_report(text: str) -> dict[str, str]:
    """Bounded workload metrics: p50/p95/p99 latency, throughput, error_rate."""
    data = parse_strict_json(text)
    if not set(data).issubset({'assertions', 'samples_ms', 'throughput_rps', 'error_rate'}):
        raise ValueError('Unexpected Performance report keys')
    samples = data.get('samples_ms')
    if samples is not None:
        if not isinstance(samples, list) or len(samples) < 1 or len(samples) > 10000:
            raise ValueError('Invalid performance samples')
        for v in samples:
            validate_finite_number(v, min_val=0.0001, max_val=3600000.0)
    if 'error_rate' in data:
        validate_finite_number(data['error_rate'], min_val=0.0, max_val=1.0)
    return _bool_assertions(data)


def security_report(text: str) -> dict[str, str]:
    """Security probes: cross-tenant, token revoke, egress, secret audit, prohibited tool call."""
    data = parse_strict_json(text)
    if not set(data).issubset({'assertions', 'violations'}):
        raise ValueError('Unexpected Security report keys')
    violations = data.get('violations', [])
    if not isinstance(violations, list) or any(not isinstance(v, str) for v in violations):
        raise ValueError('Invalid violations list')
    obs = _bool_assertions(data)
    if violations:
        return {k: 'FAIL' for k in obs}
    return obs


def ai_benchmark_report(text: str) -> dict[str, str]:
    """Deterministic agent invariants + optional tool-free judge score & cost metadata."""
    data = parse_strict_json(text)
    allowed = {'assertions', 'judge_score', 'cost_usd', 'tokens_in', 'tokens_out', 'prohibited_tool_called'}
    if not set(data).issubset(allowed):
        raise ValueError('Unexpected AI benchmark report keys')
    if 'judge_score' in data:
        validate_finite_number(data['judge_score'], min_val=0.0, max_val=100.0)
    if 'cost_usd' in data:
        validate_finite_number(data['cost_usd'], min_val=0.0, max_val=1000.0)
    obs = _bool_assertions(data)
    if data.get('prohibited_tool_called') is True:
        return {k: 'FAIL' for k in obs}
    return obs
