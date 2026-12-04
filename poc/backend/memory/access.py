"""Current request authority for explicitly task-sourced project memory."""
from fastapi import HTTPException, Request

from ..security.resource_access import field

SOURCE_FIELDS = ('source_task_id', 'source_run_id')


def request_resources(request: Request):
    resources = getattr(request.state, 'access_resources', None)
    if resources is None:
        raise HTTPException(403, 'Authenticated project memory scope is required.')
    return resources


def has_declared_source(memory):
    return any(memory.get(key) is not None for key in SOURCE_FIELDS)


def visible_memory(resources, project_id, memory, *, include_quarantined=False):
    if memory.get('quarantined') and include_quarantined is not True:
        return False
    if memory.get('project_id') != project_id or not resources.allows('project', project_id):
        return False
    for key in SOURCE_FIELDS:
        identifier = memory.get(key)
        if identifier is None:
            continue
        if not isinstance(identifier, str) or not identifier:
            return False
        source = resources.get('task', identifier)
        if (not source or field(source, 'project_id') != project_id
                or not resources.allows('task', identifier)):
            return False
    return True


def require_memory(resources, project_id, memory, *, include_quarantined=False):
    if not memory or not visible_memory(resources, project_id, memory, include_quarantined=include_quarantined):
        raise HTTPException(404, 'Memory not found in the authorized project.')
