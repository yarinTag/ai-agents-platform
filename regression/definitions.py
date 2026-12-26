"""Version one authoring contracts. No executable payloads or credentials."""
import hashlib
import json
from graphlib import TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Key = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$')]
Commit = Annotated[str, Field(pattern=r'^[0-9a-f]{40}$')]
Sha256 = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
Name = Annotated[str, Field(min_length=1, max_length=120, pattern=r'^[^\x00-\x1f]+$')]
IsoTimestamp = Annotated[str, Field(min_length=19, max_length=40, pattern=r'^\d{4}-\d{2}-\d{2}T[^\x00-\x1f]+$')]

AdapterLiteral = Literal[
    'json',
    'junit',
    'api',
    'playwright',
    'visual',
    'database',
    'performance',
    'security',
    'ai_benchmark',
]


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class Environment(Contract):
    name: Name
    profile: Key
    image_digest: str = Field(pattern=r'^sha256:[a-f0-9]{64}$')
    network: Literal['none', 'allowlist'] = 'none'
    allowed_targets: list[str] = Field(default_factory=list, max_length=32)
    secret_refs: list[Key] = Field(default_factory=list, max_length=16)

    @model_validator(mode='after')
    def validate_name(self):
        if not self.name.strip():
            raise ValueError('Empty environment name')
        if self.network == 'none' and self.allowed_targets:
            raise ValueError('allowed_targets requires network=allowlist')
        if len(set(self.allowed_targets)) != len(self.allowed_targets):
            raise ValueError('Duplicate allowed target')
        if len(set(self.secret_refs)) != len(self.secret_refs):
            raise ValueError('Duplicate secret reference')
        return self


class Case(Contract):
    key: Key
    adapter: AdapterLiteral
    assertions: list[Key] = Field(min_length=1, max_length=100)
    tags: list[Key] = Field(default_factory=list, max_length=16)
    depends_on: list[Key] = Field(default_factory=list, max_length=64)
    timeout_seconds: int = Field(default=300, ge=1, le=3600)
    max_retries: int = Field(default=0, ge=0, le=3)

    @model_validator(mode='after')
    def unique(self):
        for values in (self.assertions, self.tags, self.depends_on):
            if len(set(values)) != len(values):
                raise ValueError('Duplicate case metadata')
        return self


class AIGateRules(Contract):
    minimum_score: float = Field(default=85.0, ge=0.0, le=100.0)
    minimum_sample_size: int = Field(default=20, ge=1, le=1000)
    maximum_score_drop: float = Field(default=5.0, ge=0.0, le=100.0)
    maximum_cost_increase: float = Field(default=0.15, ge=0.0, le=10.0)


class Gate(Contract):
    minimum_pass_rate: float = Field(default=1.0, ge=0, le=1)
    required_tags: list[Key] = Field(default_factory=lambda: ['critical', 'security'], max_length=16)
    maximum_flakes: int = Field(default=0, ge=0, le=128)
    maximum_p95_increase: float | None = Field(default=None, ge=0, le=10)
    maximum_security_failures: int = Field(default=0, ge=0, le=0)
    maximum_unresolved_attempts: int = Field(default=0, ge=0, le=0)
    require_confirmed_cleanup: bool = Field(default=True)
    ai: AIGateRules | None = None


class Suite(Contract):
    name: Name
    workflow_id: Key
    workflow_revision: int = Field(ge=1, le=2147483647)
    cases: list[Case] = Field(min_length=1, max_length=128)
    gate: Gate = Field(default_factory=Gate)
    max_parallelism: int = Field(default=4, ge=1, le=32)
    lock_key: Key | None = None

    @model_validator(mode='after')
    def graph(self):
        graph = {case.key: case.depends_on for case in self.cases}
        if not self.name.strip() or len(graph) != len(self.cases):
            raise ValueError('Blank name or duplicate case')
        if any(set(deps) - graph.keys() for deps in graph.values()):
            raise ValueError('Missing dependency')
        tuple(TopologicalSorter(graph).static_order())
        return self


class Preview(Contract):
    suite_revision: int = Field(ge=1, le=2147483647)
    environment_id: Key
    environment_revision: int = Field(ge=1, le=2147483647)
    target_commit: Commit


class RunRequest(Contract):
    plan_id: Key | None = None
    suite_revision: int | None = Field(default=None, ge=1, le=2147483647)
    environment_id: Key | None = None
    environment_revision: int | None = Field(default=None, ge=1, le=2147483647)
    target_commit: Commit | None = None
    trigger_type: Literal['MANUAL', 'CRON', 'GITHUB_PR', 'GITLAB_MR', 'WEBHOOK', 'RERUN'] = 'MANUAL'
    selected_cases: list[Key] | None = Field(default=None, max_length=128)
    baseline_id: Key | None = None

    @model_validator(mode='after')
    def validate_source(self):
        if self.plan_id is None:
            if not (self.suite_revision and self.environment_id and self.environment_revision and self.target_commit):
                raise ValueError('Either plan_id or full preview fields are required')
        if self.selected_cases is not None and len(set(self.selected_cases)) != len(self.selected_cases):
            raise ValueError('Duplicate selected case')
        return self


class BaselineContract(Contract):
    suite_revision: int = Field(ge=1, le=2147483647)
    environment_id: Key
    environment_revision: int = Field(ge=1, le=2147483647)
    source_run_id: Key
    target_commit: Commit
    cohort_sha256: Sha256
    notes: str = Field(default='', max_length=500)


class WaiverContract(Contract):
    rule_key: Key
    reason: Name
    expires_at: IsoTimestamp
    case_keys: list[Key] = Field(default_factory=list, max_length=64)

    @model_validator(mode='after')
    def validate_reason(self):
        if not self.reason.strip():
            raise ValueError('Waiver reason cannot be blank')
        if len(set(self.case_keys)) != len(self.case_keys):
            raise ValueError('Duplicate waived case key')
        return self


class ImpactRule(Contract):
    path_prefix: str = Field(min_length=1, max_length=256)
    case_keys: list[Key] = Field(min_length=1, max_length=128)

    @model_validator(mode='after')
    def validate_prefix(self):
        if '..' in self.path_prefix or self.path_prefix.startswith('/'):
            raise ValueError('Unsafe relative path prefix')
        if len(set(self.case_keys)) != len(self.case_keys):
            raise ValueError('Duplicate mapped case key')
        return self


class ImpactMappingContract(Contract):
    name: Name
    suite_id: Key
    repository: str = Field(min_length=1, max_length=200)
    rules: list[ImpactRule] = Field(min_length=1, max_length=256)
    high_risk_prefixes: list[str] = Field(default_factory=list, max_length=64)


class DatasetItem(Contract):
    item_id: Key
    prompt: str = Field(min_length=1, max_length=8192)
    expected_assertions: list[Key] = Field(min_length=1, max_length=64)
    prohibited_tools: list[Key] = Field(default_factory=list, max_length=32)
    allowed_tools: list[Key] = Field(default_factory=list, max_length=32)


class DatasetContract(Contract):
    name: Name
    rubric_sha256: Sha256
    items: list[DatasetItem] = Field(min_length=1, max_length=500)

    @model_validator(mode='after')
    def unique_items(self):
        ids = [item.item_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError('Duplicate dataset item_id')
        return self


class TriageRequest(Contract):
    case_key: Key
    role: Literal['failure_analyzer', 'fix_agent', 'review_agent'] = 'failure_analyzer'
    max_cycles: int = Field(default=2, ge=1, le=5)
    budget_cap_usd: float = Field(default=1.0, gt=0.0, le=25.0)
