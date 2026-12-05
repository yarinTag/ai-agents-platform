"""Current request authority for explicitly task-sourced project memory."""
from fastapi import HTTPException, Request

from governance.memory_access import SOURCE_FIELDS, has_declared_source, visible_memory


def request_resources(request: Request):
    resources = getattr(request.state, 'access_resources', None)
    if resources is None:
        raise HTTPException(403, 'Authenticated project memory scope is required.')
    return resources


def require_memory(resources, project_id, memory, *, include_quarantined=False):
    if not memory or not visible_memory(resources, project_id, memory, include_quarantined=include_quarantined):
        raise HTTPException(404, 'Memory not found in the authorized project.')
