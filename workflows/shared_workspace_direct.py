"""Direct-provider inference with sandbox-only tools for a leased workspace."""
from dataclasses import dataclass
import tempfile
import time
from types import SimpleNamespace
from typing import Callable

from runtime.claude_hosted.policy import read_tools
from runtime.claude_hosted.shared_policy import SharedHostedBinding, shared_workspace
from runtime.models import TaskStatus
from storage.shared_workspace_docker import WorkspaceDockerJournal

from .parser import WorkflowParser
from .settings import settings_for_workflow
from .shared_workspace_command import SharedVerificationCommand


@dataclass
class DirectWorkspaceAttempt:
    task_id: str
    organization_id: str
    workspace: dict
    authorize: Callable
    returned: bool = False


class DirectWorkspaceDispatch:
    def __init__(self, controller, runtime, step, run, claim, prompt):
        self.controller, self.runtime = controller, runtime
        self.step, self.run, self.claim, self.prompt = step, run, claim, prompt
        self.role = step.params['shared_workspace']['role']
        self.deadline = time.monotonic() + min(max(step.timeout_seconds, 1), 1800)
        self.container = None
        self.attempt = None

    def authorize(self):
        db = self.controller.db
        current = db.get_task_run(self.run.run_id)
        execution = db.get_workflow_execution(self.claim.execution_id)
        if (time.monotonic() >= self.deadline or not current or current.status != TaskStatus.RUNNING
                or current.agent_id != self.run.agent_id or current.organization_id != self.claim.organization_id
                or not execution or execution.status != 'RUNNING'):
            raise ValueError('Shared Direct API task expired, stopped, or changed ownership.')
        workflow = db.get_workflow(execution.workflow_id)
        if not workflow or db.list_workflow_secrets(workflow.id):
            raise ValueError('Shared Direct API requires a workflow without mounted workflow secrets.')
        settings = settings_for_workflow(workflow)
        definition = WorkflowParser.from_json(workflow.definition_json)
        step = next((item for item in definition.steps if item.key == self.step.key), None)
        if not step or step.agent_id != current.agent_id:
            raise ValueError('Shared Direct API step authority changed.')
        context = SimpleNamespace(
            task_id=current.run_id, execution_id=execution.id, organization_id=self.claim.organization_id,
            workflow_id=workflow.id, department_id=execution.department_id, step_key=step.key, agent_id=current.agent_id,
            shared=SharedHostedBinding(self.role, self.claim.generation, getattr(self.claim, 'receipt_id', None)),
        )
        scoped = shared_workspace(db, context, definition, step, settings)
        agent = db.get_agent(current.agent_id)
        if not agent or scoped['worktree'] != str(self.claim.worktree):
            raise ValueError('Shared Direct API has no current agent or claimed mount.')
        tools = read_tools(agent, editing=self.role == 'edit')
        if self.attempt and tuple(self.attempt.workspace['tools']) != tools:
            raise ValueError('Shared Direct API agent grants changed.')
        return definition.shared_workspace.repository, settings.machine_size, tools

    def execute(self):
        repository, size, tools = self.authorize()
        self.container = SharedVerificationCommand(
            self.claim, ['sleep', '1860'], size, self.deadline, self.authorize,
            journal=WorkspaceDockerJournal(self.controller.db, self.claim),
            tool_container=True, writable=self.role == 'edit',
        )
        self.container.launch()
        try:
            with tempfile.TemporaryDirectory(prefix='direct-cwd-', dir=self.claim.worktree.parent) as cwd:
                self.attempt = DirectWorkspaceAttempt(self.run.run_id, self.claim.organization_id, {
                    'state': 'ACTIVE', 'mode': 'write' if self.role == 'edit' else 'read',
                    'worktree': str(self.claim.worktree), 'container': self.container.name,
                    'repository': repository, 'cwd': cwd, 'tools': tools,
                }, self.authorize)
                return self.runtime.execute_shared_workspace_task(self.attempt, self.prompt, direct=True)
        finally:
            self.container.close()

    def stopped(self, claim):
        return (self.container is not None and self.container.stopped(claim)
                and self.attempt is not None and self.attempt.returned)
