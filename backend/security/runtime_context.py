"""Current read authority derived only from a persisted server execution binding."""
import json

from starlette.requests import Request
from governance.memory_access import has_declared_source, visible_memory
from governance.context_files import file_current
from integrations.tool_scopes import execution_context, require_initiator
from orchestration.context_reads import reference
from .identity import load_actor
from .resource_access import Resources
from .task_context import standalone_scope


class RuntimeProjectReads:
    """No JWT/model identity input, cached actor, or service-to-personal fallback."""

    def __init__(self, db, task_id, agent_id, project_id):
        self.db, self.task_id, self.agent_id, self.project_id = db, task_id, agent_id, project_id
        self._binding = None
        self._initialized = False
        self._scope()
        self._initialized = True

    def _scope(self):
        try:
            return self._load_scope()
        except Exception:
            return 'DENIED', None

    def _load_scope(self):
        db = self.db
        task, agent, project = db.get_task_run(self.task_id), db.get_agent(self.agent_id), db.get_project(self.project_id)
        if (not task or not agent or not project or task.agent_id != agent.id
                or task.project_id != project.id or not agent.organization_id
                or task.organization_id != agent.organization_id or project.organization_id != agent.organization_id
                or str(getattr(task.status, 'value', task.status)) not in ('running', 'waiting_input')):
            return 'DENIED', None
        origins = db.get_task_workflow_contexts(task.run_id)
        standalone = db.get_task_read_contexts(task.run_id)
        if len(origins) + len(standalone) > 1:
            return 'DENIED', None
        origin = origins[0] if origins else None
        context = execution_context(db, origin['workflow_execution_id']) if origin else None
        if context is not None and not isinstance(context, dict):
            return 'DENIED', None
        binding = json.dumps({'standalone': standalone, 'origin': origin, 'context': {
            key: context.get(key) for key in ('initiator_id', 'organization_id', 'department_id',
                                             'workflow_revision', 'governance', 'read_context_only')
        } if context is not None else None}, sort_keys=True)
        if self._initialized and self._binding != binding:
            return 'DENIED', None
        if not self._initialized:
            self._binding = binding
        if not origin:
            return standalone_scope(db, task, standalone[0]) if standalone else ('LEGACY', None)
        execution = db.get_workflow_execution(origin['workflow_execution_id'])
        workflow = db.get_workflow(origin['workflow_id'])
        if (not execution or not workflow or execution.status != 'RUNNING'
                or execution.trigger_type == 'PLAYGROUND' or execution.workflow_id != workflow.id
                or workflow.organization_id != agent.organization_id
                or execution.department_id != workflow.department_id
                or agent.department_id not in (None, workflow.department_id)):
            return 'DENIED', None
        if context is None:
            return 'LEGACY', None
        if (context.get('organization_id') != workflow.organization_id
                or context.get('department_id') != workflow.department_id
                or type(context.get('workflow_revision')) is not int
                or context['workflow_revision'] < 1 or context['workflow_revision'] > workflow.revision):
            return 'DENIED', None
        initiator = context.get('initiator_id')
        if initiator is None:
            return 'LEGACY', None
        if not isinstance(initiator, str) or not initiator:
            return 'DENIED', None
        require_initiator(db, initiator, workflow.organization_id, workflow.department_id)
        request = Request({'type': 'http', 'method': 'GET', 'path': '/runtime-context',
            'headers': [(b'x-department-id', workflow.department_id.encode())], 'query_string': b''})
        request.state.user = {'sub': initiator, 'org_id': workflow.organization_id}
        resources = Resources(load_actor(request, db))
        if not resources.allows('task', task.run_id) or not resources.allows('project', project.id):
            return 'DENIED', None
        return 'PERSONAL', resources

    @property
    def personal(self):
        return self._scope()[0] == 'PERSONAL'

    def allows_project(self, project_id):
        return project_id == self.project_id and self._scope()[0] != 'DENIED'

    def memory_visible(self, project_id, memory):
        if project_id != self.project_id or memory.get('project_id') != project_id or memory.get('quarantined'):
            return False
        mode, resources = self._scope()
        if mode == 'LEGACY':
            return not has_declared_source(memory)
        return mode == 'PERSONAL' and visible_memory(resources, project_id, memory)

    def allows_task(self, project_id, task_id):
        mode, resources = self._scope()
        if mode != 'PERSONAL' or project_id != self.project_id or task_id == self.task_id:
            return False
        task = resources.get('task', task_id)
        return bool(task and task.project_id == project_id and resources.allows('task', task_id))

    def allows_reference(self, project_id, source):
        if not isinstance(source, dict) or project_id != self.project_id:
            return False
        kind, identifier = source.get('kind'), source.get('id')
        if kind == 'memory':
            row = self.db.get_project_memory(identifier)
            return bool(row and self.memory_visible(project_id, row) and reference(kind, row) == source)
        if kind == 'task':
            row = self.db.get_task_run(identifier)
            return bool(row and self.allows_task(project_id, identifier) and reference(kind, row) == source)
        if kind == 'project' and identifier == project_id:
            row = self.db.get_project(identifier)
            return bool(row and self.personal and self.allows_project(project_id) and reference(kind, row) == source)
        if kind == 'file' and identifier == project_id:
            row = self.db.get_project(identifier)
            return bool(row and self.personal and self.allows_project(project_id) and file_current(row, source))
        return False


def runtime_project_reads(db):
    return lambda task_id, agent_id, project_id: RuntimeProjectReads(db, task_id, agent_id, project_id)
