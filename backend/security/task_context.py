"""Authenticated HTTP capture and current standalone task read authority."""
from starlette.requests import Request
from fastapi import HTTPException

from storage.task_read_contexts import validate_context
from .identity import load_actor
from .resource_access import Resources


def bind_task_context(db, request, run):
    actor = load_actor(request, db)
    if actor.organization_id != run.organization_id:
        raise PermissionError('Task organization differs from its authenticated scope.')
    context = {'version': 1, 'task_id': run.run_id, 'agent_id': run.agent_id,
        'project_id': run.project_id, 'organization_id': actor.organization_id,
        'initiator_id': actor.user_id, 'department_id': actor.selected_department}

    def authorize():
        current = load_actor(request, db)
        resources = Resources(current)
        return (current.user_id == actor.user_id and current.organization_id == actor.organization_id
            and current.selected_department == actor.selected_department
            and resources.allows('agent', run.agent_id, 2)
            and (run.project_id is None or resources.allows('project', run.project_id)))

    db.bind_task_read_context(context, authorize=authorize)


def require_task_principal(db, request, task_id, *, agent_id=None, project_id=None, level=2):
    """A chat prompt cannot reuse another principal or silently widen its scope."""
    actor = load_actor(request, db)
    resources = Resources(actor)
    task = resources.require('task', task_id, level)
    if ((agent_id is not None and task.agent_id != agent_id)
            or task.project_id != project_id or task.organization_id not in (None, actor.organization_id)):
        raise HTTPException(409, 'The task scope differs; start a new task or chat session.')
    try:
        bindings = db.get_task_read_contexts(task_id)
        origins = db.get_task_workflow_contexts(task_id)
        if len(bindings) + len(origins) > 1:
            raise ValueError('Ambiguous task identity.')
        if not bindings and not origins:
            raise ValueError('Historical task has no trusted initiating identity.')
        if bindings:
            context = bindings[0]
            root = db.get_task_run(context['task_id'])
            if (not root or root.parent_task_id or root.root_task_id
                    or any(getattr(root, key) != context[key]
                           for key in ('agent_id', 'project_id', 'organization_id'))
                    or context['organization_id'] != actor.organization_id
                    or context['project_id'] != task.project_id
                    or context['initiator_id'] != actor.user_id
                    or context['department_id'] != actor.selected_department
                    or not resources.allows('agent', root.agent_id, level)):
                raise ValueError('Task principal or scope changed.')
        elif origins:
            from integrations.tool_scopes import execution_context, require_initiator
            origin = origins[0]
            execution = db.get_workflow_execution(origin['workflow_execution_id'])
            workflow = db.get_workflow(origin['workflow_id'])
            if (not execution or not workflow or execution.status != 'RUNNING'
                    or execution.trigger_type == 'PLAYGROUND' or execution.workflow_id != workflow.id
                    or workflow.organization_id != actor.organization_id
                    or execution.department_id != workflow.department_id):
                raise ValueError('Workflow no longer owns an active task.')
            context = execution_context(db, execution.id)
            if context is None:
                raise ValueError('Workflow task has no trusted initiating identity.')
            if (not isinstance(context, dict) or context.get('initiator_id') != actor.user_id
                    or context.get('organization_id') != actor.organization_id
                    or context.get('department_id') != workflow.department_id
                    or actor.selected_department not in (None, workflow.department_id)
                    or type(context.get('workflow_revision')) is not int
                    or not 1 <= context['workflow_revision'] <= workflow.revision):
                raise ValueError('Workflow principal or scope changed.')
            if actor.user_id:
                require_initiator(db, actor.user_id, actor.organization_id, workflow.department_id)
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, 'The task identity differs; start a new task or chat session.') from None
    return task


def standalone_scope(db, task, context):
    validate_context(context)
    root = db.get_task_run(context['task_id'])
    if (not root or root.parent_task_id or root.root_task_id
            or any(getattr(root, key) != context[key]
                   for key in ('agent_id', 'project_id', 'organization_id'))
            or task.organization_id != context['organization_id']
            or task.project_id != context['project_id']):
        return 'DENIED', None
    if context['initiator_id'] is None:
        return 'LEGACY', None
    headers = []
    if context['department_id']:
        headers = [(b'x-department-id', context['department_id'].encode())]
    request = Request({'type': 'http', 'method': 'GET', 'path': '/runtime-context',
        'headers': headers, 'query_string': b''})
    request.state.user = {'sub': context['initiator_id'], 'org_id': context['organization_id']}
    resources = Resources(load_actor(request, db))
    if (not resources.allows('agent', root.agent_id, 2)
            or not resources.allows('agent', task.agent_id, 2)
            or not resources.allows('task', task.run_id)
            or not resources.allows('project', task.project_id)):
        return 'DENIED', None
    return 'PERSONAL', resources
