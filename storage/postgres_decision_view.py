"""Inactive current-policy inspection using the shared evaluator, never dispatch."""
from types import SimpleNamespace

from governance.policy import decide
from .execution_snapshot import json_value
from .postgres_identity import load_actor
from .postgres_policy_view import PostgresPolicyView


class PostgresDecisionView(PostgresPolicyView):
    """Same-cursor identity/grant adapter. Execution budget deliberately denies.

    This is not a production RuntimeAdapter/DatabaseManager or permission token.
    Caller holds organization first and keeps this transaction until inspection
    ends. Missing grant/tool/agent rows never become a wildcard permission.
    """
    COLUMNS = {**PostgresPolicyView.COLUMNS,
               'agents': PostgresPolicyView.COLUMNS['agents'] + ' mcp_permissions'}

    def get_department(self, identifier):
        row = self.row('departments', identifier)
        return SimpleNamespace(**row) if row else None

    def get_agent(self, identifier):
        row = self.row('agents', identifier)
        if row is None:
            return None
        permissions = json_value({'permissions': row['mcp_permissions'] or '[]'}, 'permissions', list)
        if any(not isinstance(x, str) or not x or x != x.strip() for x in permissions):
            raise PermissionError('Malformed current agent capability limits.')
        row['mcp_permissions'] = permissions
        return SimpleNamespace(**row)

    def get_agent_mcp_permissions(self, identifier):
        if self.row('agents', identifier) is None:
            return []
        self.cursor.execute('SELECT connector_id,tool_id FROM mcp_agent_permissions '
            'WHERE organization_id=%s AND agent_id=%s ORDER BY id LIMIT 1001 FOR SHARE',
            (self.organization_id, identifier))
        rows = self.cursor.fetchall()
        if len(rows) > 1000:
            raise PermissionError('Current agent capability limit exceeded.')
        return [dict(row) for row in rows]

    def list_mcp_tools(self, connector_id):
        if self.row('mcp_connectors', connector_id) is None:
            return []
        self.cursor.execute('SELECT id,connector_id,name FROM mcp_tools '
            'WHERE organization_id=%s AND connector_id=%s ORDER BY id LIMIT 1001 FOR SHARE',
            (self.organization_id, connector_id))
        rows = self.cursor.fetchall()
        if len(rows) > 1000:
            raise PermissionError('Current connector capability limit exceeded.')
        return [SimpleNamespace(**dict(row)) for row in rows]

    def check_department_mcp_permission(self, department_id, connector_id, tool_name=None):
        grant = self.get_department_mcp_access(department_id, connector_id)
        if grant is None or grant.organization_id not in (None, self.organization_id):
            return dict(allowed=False, allowed_tools=[], reason='CURRENT_DEPARTMENT_GRANT_REQUIRED')
        raw = grant.allowed_tools.strip() if grant.allowed_tools else ''
        if raw == '*':
            tools = ['*']
            allowed = True
        else:
            if raw.startswith('['):
                tools = json_value({'tools': raw}, 'tools', list)
            else:
                tools = [x.strip() for x in raw.split(',') if x.strip()]
            if any(not isinstance(x, str) or not x or x != x.strip() for x in tools):
                raise PermissionError('Malformed current department capability limits.')
            # A JSON list containing '*' is not the legacy raw wildcard grant.
            allowed = tool_name is None or tool_name in tools
        return dict(allowed=allowed, allowed_tools=tools,
                    reason='CURRENT_DEPARTMENT_GRANT' if allowed else 'CAPABILITY_NOT_GRANTED')

    def check_department_budget(self, department_id):
        # Never substitute an archived balance or approximate spend for the
        # missing production budget/reservation authority.
        return dict(allowed=False, reason='POSTGRES_EXECUTION_BUDGET_NOT_ADMITTED')


class PostgresCapabilityInspector:
    """Authenticated current metadata diagnostics; every result non_executable.

    Store must enforce initialized schema/tenant transactions. No callback,
    service identity or client role/snapshot can be supplied through this facade.
    """
    def __init__(self, store):
        self.store = store

    def inspect(self, org, department, connector, capability, resource, *, actor_id,
                agent_id=None, workflow_id=None, branch=None, purpose='authoring'):
        if purpose not in {'authoring', 'execution'}:
            raise ValueError('Known capability inspection purpose required.')
        with self.store.transaction(org) as cursor:
            actor = load_actor(cursor, org, actor_id, selected_department=department)
            actor.require(department, 1)
            view = PostgresDecisionView(cursor, org)
            result = decide(view, org, department, connector, capability, resource,
                user_id=actor.user_id, agent_id=agent_id, workflow_id=workflow_id,
                branch=branch, purpose=purpose, service=False)
            return {**result, 'non_executable': True}
