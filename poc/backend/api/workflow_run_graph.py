"""Project the dependency graph only from a revision captured for this run."""
import json

import yaml

from workflows.parser import WorkflowParser
from workflows.stages import group_steps_into_stages, isolate_approval_barriers
from .workflows_models import WorkflowRunGraph, WorkflowRunNode


def execution_graph(db, execution, organization_id, revision, context):
    if type(revision) is not int or revision < 1:
        return None
    captured = context.get('workflow_revision')
    if captured is not None and captured != revision:
        return None
    with db._get_connection() as conn:
        row = conn.execute(
            'SELECT snapshot_json FROM workflow_revisions WHERE workflow_id=? AND revision=?',
            (execution.workflow_id, revision),
        ).fetchone()
    if row is None:
        return None
    try:
        snapshot = json.loads(row['snapshot_json'])
        if (not isinstance(snapshot, dict) or snapshot.get('organization_id') != organization_id
                or snapshot.get('department_id') != execution.department_id
                or not isinstance(snapshot.get('definition_json'), str)):
            return None
        try:
            definition = WorkflowParser.from_json(snapshot['definition_json'])
        except (ValueError, TypeError):
            definition = WorkflowParser.from_yaml(snapshot['definition_json'])
        stages = list(isolate_approval_barriers(group_steps_into_stages(definition.steps)))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, yaml.YAMLError):
        return None
    if not stages:
        return None
    return WorkflowRunGraph(revision=revision, stages=[
        [WorkflowRunNode(key=step.key, depends_on=step.depends_on,
                         conditional_dependencies=list(definition.branch_plan.get(step.key, (None, {}))[1]) or None,
                         has_condition=True if step.condition is not None else None)
         for step in stage] for stage in stages
    ])
