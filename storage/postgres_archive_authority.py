"""Concrete same-transaction current authority for metadata-only archive views."""
from dataclasses import dataclass

from .postgres_identity import load_actor
from .postgres_policy_view import PostgresPolicyView


def denied():
    raise PermissionError('Resource unavailable in current authorized scope.')


class ResourceReader(PostgresPolicyView):
    KEYS = {'task_runs': 'run_id'}
    COLUMNS = {**PostgresPolicyView.COLUMNS,
        'task_runs': 'run_id organization_id agent_id project_id parent_task_id root_task_id',
        'workflow_executions': 'id organization_id workflow_id department_id',
        'channel_ingress_events': 'id organization_id connector_id',
        'hosted_model_requests': 'id organization_id department_id execution_id task_id',
        'agent_conversations': 'id organization_id agent_id project_id task_id',
    }

    def task_row(self, identifier):
        return self.row('task_runs', identifier)

    def require_agent(self, actor, identifier, *, historical=False):
        agent = self.row('agents', identifier)
        if agent is None:
            if historical and actor.admin:
                return
            denied()
        actor.require(agent['department_id'], 1)

    def require_project(self, actor, identifier):
        if identifier is not None:
            if self.row('projects', identifier) is None:
                denied()
            actor.require(None, 1)

    def task_resources(self, actor, task):
        self.require_agent(actor, task['agent_id'])
        self.require_project(actor, task['project_id'])

    def require_execution(self, actor, identifier):
        execution = self.row('workflow_executions', identifier)
        if execution is None:
            denied()
        workflow = self.row('workflows', execution['workflow_id'])
        if workflow is None:
            denied()
        actor.require(execution['department_id'], 1)
        actor.require(workflow['department_id'], 1)
        self.cursor.execute('SELECT agent_id,task_run_id FROM workflow_step_runs '
            'WHERE organization_id=%s AND execution_id=%s ORDER BY id LIMIT 1001 FOR SHARE',
            (self.organization_id, identifier))
        steps = self.cursor.fetchall()
        if len(steps) > 1000:
            denied()
        for step in steps:
            if step['agent_id']:
                self.require_agent(actor, step['agent_id'], historical=True)
            if step['task_run_id']:
                task = self.task_row(step['task_run_id'])
                if task is not None:
                    self.task_resources(actor, task)
                elif not actor.admin:
                    denied()

    def require_task(self, actor, identifier):
        task = self.task_row(identifier)
        if task is None:
            denied()
        self.task_resources(actor, task)
        pending, seen = [identifier], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if len(seen) > 256:
                denied()
            row = self.task_row(current)
            if row is None:
                if not actor.admin:
                    denied()
                continue
            self.task_resources(actor, row)
            pending.extend(row[key] for key in ('parent_task_id', 'root_task_id')
                           if row[key] is not None and row[key] not in seen)
        self.cursor.execute('SELECT DISTINCT execution_id FROM workflow_step_runs '
            'WHERE organization_id=%s AND task_run_id=ANY(%s) ORDER BY execution_id LIMIT 1001',
            (self.organization_id, sorted(seen)))
        executions = self.cursor.fetchall()
        if len(executions) > 1000:
            denied()
        for execution in executions:
            self.require_execution(actor, execution['execution_id'])

    def require_connector(self, actor, identifier):
        if self.row('mcp_connectors', identifier) is None:
            denied()
        if actor.admin:
            if actor.selected_department is not None:
                actor.require(actor.selected_department, 1)
            return
        for department in sorted(actor.departments):
            if actor.allows(department, 1) and self.get_department_mcp_access(department, identifier):
                return
        denied()


@dataclass(frozen=True)
class PostgresArchiveAuthority:
    """Bind authenticated ID, never caller role claims or archived approver IDs.

    Use bound methods as existing validator= arguments. Every invocation reloads
    current personal authority and current resources on the provided cursor.
    Outer store must have validated namespace/signature and retain locks until
    transaction exit. This does not authorize content exports or execution.
    """
    organization_id: str
    user_id: str
    selected_department: str | None = None

    def context(self, cursor, record):
        if record.get('organization_id') != self.organization_id:
            denied()
        actor = load_actor(cursor, self.organization_id, self.user_id,
                           selected_department=self.selected_department)
        return actor, ResourceReader(cursor, self.organization_id)

    def agent(self, cursor, record):
        actor, reader = self.context(cursor, record)
        reader.require_agent(actor, record['id'])

    def task(self, cursor, record):
        actor, reader = self.context(cursor, record)
        reader.require_task(actor, record['run_id'])

    def execution(self, cursor, record):
        actor, reader = self.context(cursor, record)
        reader.require_execution(actor, record['id'])

    def frozen_context(self, cursor, record):
        actor, reader = self.context(cursor, record)
        if not actor.admin:
            denied()
        reader.require_execution(actor, record['id'])

    def ingress(self, cursor, record):
        actor, reader = self.context(cursor, record)
        event = reader.row('channel_ingress_events', record['id'])
        if event is None:
            denied()
        reader.require_connector(actor, event['connector_id'])

    def budget(self, cursor, record):
        actor, reader = self.context(cursor, record)
        request = reader.row('hosted_model_requests', record['id'])
        if request is None:
            denied()
        actor.require(request['department_id'], 1)
        if reader.row('workflow_executions', request['execution_id']) is not None:
            reader.require_execution(actor, request['execution_id'])
        elif not actor.admin:
            denied()
        if reader.task_row(request['task_id']) is not None:
            reader.require_task(actor, request['task_id'])
        elif not actor.admin:
            denied()

    def conversation(self, cursor, record):
        actor, reader = self.context(cursor, record)
        conversation = reader.row('agent_conversations', record['id'])
        if conversation is None:
            denied()
        reader.require_agent(actor, conversation['agent_id'])
        reader.require_project(actor, conversation['project_id'])
        if conversation['task_id'] is not None:
            reader.require_task(actor, conversation['task_id'])
