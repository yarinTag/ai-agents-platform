"""Real workflow/person binding fixtures; no inference, workers or service fakes."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from integrations.tool_scopes import prepare_execution_context
from runtime.models import AgentRun, TaskStatus
from workflows.parser import WorkflowDefinition, WorkflowStepDefinition
from poc.tests.test_access_policy import access_lab
from poc.tests.test_memory_source_access import memories


def step_record(db, execution_id, task_id, agent_id, *, identifier='reader-step'):
    fields = ('input_data', 'output_data', 'started_at', 'completed_at', 'error_message')
    db.save_workflow_step_run({**{key: None for key in fields}, 'id': identifier,
        'execution_id': execution_id, 'step_key': 'read', 'agent_id': agent_id,
        'status': 'RUNNING', 'task_run_id': task_id,
        'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0})


@pytest.fixture
def context_case(memories):
    db = memories.db
    agent_id = 'atlas_engineering_agent'
    db.save_task_run(AgentRun(run_id='reader', agent_id=agent_id, project_id='shared',
        prompt='Read current project context', status=TaskStatus.RUNNING,
        created_at=datetime.now(), organization_id='atlas'))
    workflow = db.get_workflow('atlas_engineering_workflow')
    execution = db.create_workflow_execution('context-execution', workflow.id, 'MANUAL',
        department_id='atlas_engineering')
    step = WorkflowStepDefinition(key='read', name='Read', agent_id=agent_id, prompt_template='Question')
    definition = WorkflowDefinition(id=workflow.id, name='Read-only context', steps=[step])
    prepare_execution_context(db, execution, workflow, definition,
        {'sub': memories.actors['atlas', 'OPERATOR'].id, 'org_id': 'atlas'})
    step_record(db, execution.id, 'reader', agent_id)
    for identifier in ('visible-source', 'restricted-source'):
        run = db.get_task_run(identifier)
        run.prompt = 'database connection protocol'
        run.result = identifier + '-private-result database connection protocol'
        db.save_task_run(run)
    root = Path(db.get_project('shared').working_directory)
    root.mkdir()
    (root / 'README.md').write_text('# Database connection protocol\nCurrent private documentation.', encoding='utf-8')
    return SimpleNamespace(**vars(memories), agent_id=agent_id, workflow=workflow,
        execution=execution, definition=definition, step=step, root=root)
