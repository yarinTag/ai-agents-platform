"""Validate graph routes and record skipped work without assigning an agent task."""
import uuid
from datetime import datetime

from .branch_conditions import compile_condition, matches
from .stages import group_steps_into_stages


def plan_branches(steps, transitions):
    keys = {step.key for step in steps}
    incoming = {}
    seen = set()
    for edge in transitions:
        if not isinstance(edge, dict):
            raise ValueError('Workflow flow entries must be objects.')
        source, target = edge.get('from'), edge.get('to')
        if not isinstance(source, str) or not isinstance(target, str):
            if edge.get('condition') is not None:
                raise ValueError('Conditional flow entries require a source and target step.')
            continue
        pair = (source, target)
        if pair in seen and (edge.get('condition') is not None or source in incoming.get(target, {})):
            raise ValueError('Conditional flow entries must identify unique existing edges.')
        seen.add(pair)
        if edge.get('condition') is None:
            continue
        if source not in keys or target not in keys:
            raise ValueError('Conditional flow entries must identify unique existing edges.')
        incoming.setdefault(target, {})[source] = edge['condition']
    if not incoming and not any(step.condition is not None for step in steps):
        return {}
    ancestors = {}
    routes = {}
    for stage in group_steps_into_stages(steps):
        for step in stage:
            predecessors = set(step.depends_on)
            for parent in step.depends_on:
                predecessors.update(ancestors[parent])
            ancestors[step.key] = predecessors
            condition = compile_condition(step.condition, predecessors) if step.condition is not None else None
            edges = {parent: compile_condition(expr, predecessors) for parent, expr in incoming.get(step.key, {}).items()}
            routes[step.key] = (condition, edges)
    return routes


class BranchRouting:
    def __init__(self, plan, trigger, checkpoint):
        self.plan = plan
        self.trigger = trigger
        self.skipped = set(checkpoint.get('skipped_steps', ())) if checkpoint else set()

    def eligible(self, stage, outputs, db, execution_id):
        pending = [step for step in stage if step.key not in outputs and step.key not in self.skipped]
        if not self.plan and not self.skipped:
            return pending
        ready = []
        for step in pending:
            condition, edges = self.plan.get(step.key, (None, {}))
            if any(parent not in outputs for parent in step.depends_on if parent not in edges):
                reason = 'Required dependency did not run.'
            elif edges and not any(parent in outputs and matches(tree, self.trigger, outputs) for parent, tree in edges.items()):
                reason = 'No incoming condition matched.'
            elif condition is not None and not matches(condition, self.trigger, outputs):
                reason = 'Step condition did not match.'
            else:
                ready.append(step)
                continue
            self._skip(db, execution_id, step.key, reason)
        return ready

    def record_result(self, step, result, outputs):
        if (step.allow_failure and result.status == 'FAILED'
                and (step.type != 'script.run' or result.confirmed_script_failure)):
            self.skipped.add(step.key)
            return True
        outputs[result.step_key] = result.output or ''
        return result.status == 'COMPLETED'

    def _skip(self, db, execution_id, key, reason):
        with db._get_connection() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT status FROM workflow_executions WHERE id=?', (execution_id,)).fetchone()
            if row is not None and row['status'] == 'RUNNING':
                db.save_workflow_step_run({'id': 'step_skip_' + uuid.uuid4().hex, 'execution_id': execution_id,
                    'step_key': key, 'agent_id': None, 'status': 'SKIPPED', 'task_run_id': None,
                    'input_data': None, 'output_data': None, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0,
                    'started_at': None, 'completed_at': datetime.now().isoformat(), 'error_message': reason},
                    connection=connection)
                self.skipped.add(key)
            connection.commit()
