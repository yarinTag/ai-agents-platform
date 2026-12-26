"""Pluggable bounded adapter registry for AI Regression Platform."""
from typing import Callable

from .base import MAX_BYTES
from .engineering import (
    ai_benchmark_report,
    api_report,
    database_report,
    performance_report,
    playwright_report,
    security_report,
    visual_report,
)
from .json_junit import json_report, junit_report

ADAPTER_READERS: dict[str, Callable[[str], dict[str, str]]] = {
    'json': json_report,
    'junit': junit_report,
    'api': api_report,
    'playwright': playwright_report,
    'visual': visual_report,
    'database': database_report,
    'performance': performance_report,
    'security': security_report,
    'ai_benchmark': ai_benchmark_report,
}

__all__ = ['ADAPTER_READERS', 'MAX_BYTES', 'json_report', 'junit_report']
