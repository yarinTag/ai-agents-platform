"""Authenticated HTTP capture and current standalone task read authority."""
from starlette.requests import Request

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
