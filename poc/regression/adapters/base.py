"""Common bounded parsing helpers for regression adapters (R3)."""
from dataclasses import dataclass, field
import json
from math import isfinite
from typing import Any

MAX_BYTES = 131072


@dataclass(frozen=True)
class ParsedOutput:
    observations: dict[str, str]
    metrics: dict[str, float] = field(default_factory=dict)
    artifact_refs: tuple[str, ...] = ()
    security_violations: tuple[str, ...] = ()


def unique_pairs(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Duplicate JSON key')
    return data


def parse_strict_json(text: str) -> dict[str, Any]:
    data = json.loads(text, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object')
    return data


def validate_finite_number(value: Any, *, min_val: float = 0.0, max_val: float = 1e9) -> float:
    if type(value) not in (int, float) or not isfinite(value) or not (min_val <= value <= max_val):
        raise ValueError('Invalid numeric metric')
    return float(value)


def validate_safe_ref(ref: Any) -> str:
    if not isinstance(ref, str) or not ref or len(ref) > 128 or '..' in ref or ref.startswith('/'):
        raise ValueError('Unsafe artifact reference')
    return ref
