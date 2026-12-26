"""Canonical enums for the AI Regression Platform (R0 contract)."""
from enum import Enum


class RunStatus(str, Enum):
    QUEUED = 'QUEUED'
    PREPARING = 'PREPARING'
    RUNNING = 'RUNNING'
    FINALIZING = 'FINALIZING'
    COMPLETED = 'COMPLETED'
    CANCELLING = 'CANCELLING'
    CANCELLED = 'CANCELLED'
    INFRA_ERROR = 'INFRA_ERROR'
    RECOVERY_REQUIRED = 'RECOVERY_REQUIRED'


ACTIVE_RUN_STATUSES = frozenset({
    RunStatus.QUEUED,
    RunStatus.PREPARING,
    RunStatus.RUNNING,
    RunStatus.FINALIZING,
    RunStatus.CANCELLING,
    RunStatus.RECOVERY_REQUIRED,
})

TERMINAL_RUN_STATUSES = frozenset({
    RunStatus.COMPLETED,
    RunStatus.CANCELLED,
    RunStatus.INFRA_ERROR,
})


class RunVerdict(str, Enum):
    PASS = 'PASS'
    FAIL = 'FAIL'
    BLOCKED = 'BLOCKED'
    INCONCLUSIVE = 'INCONCLUSIVE'
    ERROR = 'ERROR'


class CaseVerdict(str, Enum):
    PASSED = 'PASSED'
    FAILED = 'FAILED'
    SKIPPED = 'SKIPPED'
    BLOCKED = 'BLOCKED'
    CANCELLED = 'CANCELLED'
    ERROR = 'ERROR'


class AdapterKind(str, Enum):
    JSON = 'json'
    JUNIT = 'junit'
    API = 'api'
    PLAYWRIGHT = 'playwright'
    VISUAL = 'visual'
    DATABASE = 'database'
    PERFORMANCE = 'performance'
    SECURITY = 'security'
    AI_BENCHMARK = 'ai_benchmark'


class FailureClass(str, Enum):
    ASSERTION_FAILURE = 'ASSERTION_FAILURE'
    SECURITY_VIOLATION = 'SECURITY_VIOLATION'
    PERFORMANCE_REGRESSION = 'PERFORMANCE_REGRESSION'
    AI_QUALITY_DRIFT = 'AI_QUALITY_DRIFT'
    ADAPTER_MALFORMED = 'ADAPTER_MALFORMED'
    INFRA_TIMEOUT = 'INFRA_TIMEOUT'
    CLEANUP_UNCONFIRMED = 'CLEANUP_UNCONFIRMED'
    BUDGET_EXCEEDED = 'BUDGET_EXCEEDED'


class GateVerdict(str, Enum):
    PASS = 'PASS'
    FAIL = 'FAIL'
    BLOCKED = 'BLOCKED'
    INCONCLUSIVE = 'INCONCLUSIVE'


class TriggerKind(str, Enum):
    MANUAL = 'MANUAL'
    CRON = 'CRON'
    GITHUB_PR = 'GITHUB_PR'
    GITLAB_MR = 'GITLAB_MR'
    WEBHOOK = 'WEBHOOK'
    RERUN = 'RERUN'


class ArtifactKind(str, Enum):
    REPORT = 'report'
    LOG = 'log'
    SCREENSHOT = 'screenshot'
    VISUAL_DIFF = 'visual_diff'
    PLAYWRIGHT_TRACE = 'playwright_trace'
    METRICS = 'metrics'
    EVALUATION = 'evaluation'
    PATCH_PROPOSAL = 'patch_proposal'


class TriageRole(str, Enum):
    TEST_PLANNER = 'test_planner'
    TEST_GENERATOR = 'test_generator'
    TEST_EXECUTOR = 'test_executor'
    FAILURE_ANALYZER = 'failure_analyzer'
    FIX_AGENT = 'fix_agent'
    REVIEW_AGENT = 'review_agent'


class TriageStatus(str, Enum):
    PROPOSED = 'PROPOSED'
    ANALYZING = 'ANALYZING'
    PATCH_READY = 'PATCH_READY'
    REVIEW_PENDING = 'REVIEW_PENDING'
    APPROVED = 'APPROVED'
    REJECTED = 'REJECTED'
    BLOCKED = 'BLOCKED'
    CANCELLED = 'CANCELLED'
