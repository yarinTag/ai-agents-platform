"""Bind a preview or run to a department workflow and compile DAG execution stages."""
from dataclasses import dataclass
from graphlib import TopologicalSorter
import json
from typing import Any

from workflows.parser import WorkflowParser
from workflows.script_config import script_configuration
from integrations.repo_workspace import workspace_configuration
from .admission import resolve_selection
from .definitions import Suite, digest


@dataclass(frozen=True)
class ExecutionStage:
    index: int
    case_keys: tuple[str, ...]


@dataclass(frozen=True)
class CompiledExecutionPlan:
    suite_id: str
    suite_revision: int
    workflow_id: str
    workflow_revision: int
    environment_id: str
    environment_revision: int
    target_commit: str
    image_digest: str
    lock_key: str
    max_parallelism: int
    selection_reason: str
    selected_cases: tuple[str, ...]
    stages: tuple[ExecutionStage, ...]
    plan_sha256: str


def workflow_binding(raw, suite, target=None):
    definition = WorkflowParser.from_json(raw)
    steps = {step.key: step for step in definition.steps}
    if len(steps) != len(definition.steps) or steps.keys() != {case.key for case in suite.cases}:
        raise ValueError('Suite must cover every workflow step exactly once')
    for case in suite.cases:
        step = steps[case.key]
        config = script_configuration(step)
        workspace = workspace_configuration(step)
        if (not config or config.success_exit_codes != [0] or not workspace
                or target is not None and workspace.ref != target
                or step.timeout_seconds != case.timeout_seconds
                or set(step.depends_on) != set(case.depends_on)):
            raise ValueError('Script target, timeout or dependencies differ')
    return digest(json.loads(raw))


def topological_stages(cases: list[dict[str, Any]], max_parallelism: int) -> tuple[ExecutionStage, ...]:
    """Partition selected cases into parallelizable topological waves bounded by max_parallelism."""
    graph = {c['key']: list(c.get('depends_on', ())) for c in cases}
    sorter = TopologicalSorter(graph)
    sorter.prepare()
    stages: list[ExecutionStage] = []
    idx = 0
    while sorter.is_active():
        ready = sorted(sorter.get_ready())
        for offset in range(0, len(ready), max_parallelism):
            batch = tuple(ready[offset:offset + max_parallelism])
            stages.append(ExecutionStage(index=idx, case_keys=batch))
            idx += 1
        sorter.done(*ready)
    return tuple(stages)


def compile_execution_plan(
    *,
    suite_id: str,
    suite_revision: int,
    suite: Suite,
    environment_id: str,
    environment_revision: int,
    image_digest: str,
    target_commit: str,
    selected_cases: list[str] | None = None,
    selection_reason: str = 'full',
) -> CompiledExecutionPlan:
    """Compile a frozen Suite + Environment into a deterministic, lock-scoped DAG plan."""
    case_dicts = [c.model_dump(mode='json') for c in suite.cases]
    resolved = resolve_selection(case_dicts, selected_cases)
    selected_set = set(resolved)
    filtered = [
        {**c, 'depends_on': [d for d in c['depends_on'] if d in selected_set]}
        for c in case_dicts if c['key'] in selected_set
    ]
    stages = topological_stages(filtered, suite.max_parallelism)
    lock_key = suite.lock_key or f'regression:{suite_id}:{environment_id}'
    payload = {
        'suite_id': suite_id,
        'suite_revision': suite_revision,
        'workflow_id': suite.workflow_id,
        'workflow_revision': suite.workflow_revision,
        'environment_id': environment_id,
        'environment_revision': environment_revision,
        'target_commit': target_commit,
        'image_digest': image_digest,
        'lock_key': lock_key,
        'max_parallelism': suite.max_parallelism,
        'selection_reason': selection_reason,
        'selected_cases': list(resolved),
        'stages': [list(s.case_keys) for s in stages],
    }
    return CompiledExecutionPlan(
        suite_id=suite_id,
        suite_revision=suite_revision,
        workflow_id=suite.workflow_id,
        workflow_revision=suite.workflow_revision,
        environment_id=environment_id,
        environment_revision=environment_revision,
        target_commit=target_commit,
        image_digest=image_digest,
        lock_key=lock_key,
        max_parallelism=suite.max_parallelism,
        selection_reason=selection_reason,
        selected_cases=resolved,
        stages=stages,
        plan_sha256=digest(payload),
    )
