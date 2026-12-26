"""Current connector availability for shared-workspace workflow authoring."""
from fastapi import HTTPException

from integrations.tool_definitions import ToolAccessError, resource_values
from integrations.tool_scopes import connector_authorized


def require_shared_workspace_target(db, definition, organization_id, department_id):
    config = definition.get('shared_workspace')
    if config is None:
        return
    message = 'SHARED_WORKSPACE_TARGET: select an approved GitHub repository and connector for the workflow department.'
    if not organization_id or not department_id:
        raise HTTPException(422, message)
    try:
        connector = connector_authorized(db, config['connector_id'], organization_id, department_id, None)
    except ToolAccessError:
        raise HTTPException(422, message) from None
    if connector.provider.lower() != 'github' or config['repository'] not in resource_values(
        connector.configuration or {}, 'repositories'
    ):
        raise HTTPException(422, message)
    read = db.check_department_mcp_permission(department_id, connector.id, 'clone_repository')
    write = db.check_department_mcp_permission(department_id, connector.id, 'open_pull_request')
    if not read.get('allowed') or not write.get('allowed') or '*' in (write.get('allowed_tools') or []):
        raise HTTPException(422, message)
