"""A read-only current transaction for a single repository authorization check."""
from contextlib import contextmanager, nullcontext
from functools import cache

from governance.store import capture_on_connection
from integrations.tool_definitions import ToolAccessError
from .agent_permissions import AgentPermissionsRepository
from .agents import AgentsRepository
from .connectors import ConnectorsRepository
from .department_permissions import DepartmentPermissionsRepository
from .departments import budget_on_connection, department_on_connection
from .users import UsersRepository
from .workflows import WorkflowsRepository


class RepositoryAuthorizationView:
    """Expose only reviewed getters, with memoization confined to one transaction."""

    def __init__(self, connection):
        self.connection = connection
        self._closed = False
        self._cached = []
        agents = AgentsRepository(self._get_connection, None, None)
        connectors = ConnectorsRepository(self._get_connection)
        workflows = WorkflowsRepository(self._get_connection)
        users = UsersRepository(self._get_connection)
        self.get_department = self._memo(lambda identifier: department_on_connection(connection, identifier))
        grants = DepartmentPermissionsRepository(self._get_connection, self.get_department)
        permissions = AgentPermissionsRepository(self._get_connection, agents.get_agent)
        # Use the original row mappings and policy algebra. Neither the cache
        # nor the view survives this authorization transaction.
        self.get_agent = self._memo(agents.get_agent)
        self.get_mcp_connector = self._memo(connectors.get_mcp_connector)
        self.get_mcp_tool = self._memo(connectors.get_mcp_tool)
        self.list_mcp_tools = self._memo(connectors.list_mcp_tools)
        self.get_workflow = self._memo(workflows.get_workflow)
        self.get_workflow_execution = self._memo(workflows.get_workflow_execution)
        self.get_user = self._memo(users.get_user)
        self.get_user_departments = self._memo(users.get_user_departments)
        self.get_department_mcp_access = self._memo(grants.get_department_mcp_access)
        self.check_department_mcp_permission = self._memo(grants.check_department_mcp_permission)
        self.get_agent_mcp_permissions = self._memo(permissions.get_agent_mcp_permissions)
        self.check_department_budget = self._memo(
            lambda identifier: budget_on_connection(connection, identifier))
        self.capture_capability_policies = self._memo(
            lambda org, department: capture_on_connection(connection, org, department))

    def _ensure_open(self):
        if self._closed:
            raise ToolAccessError('Repository authorization transaction has ended.')

    def _memo(self, getter):
        memoized = cache(getter)
        self._cached.append(memoized)

        def read(*args, **kwargs):
            self._ensure_open()
            return memoized(*args, **kwargs)

        return read

    def close(self):
        self._closed = True
        for getter in self._cached:
            getter.cache_clear()
        self._cached.clear()

    def _get_connection(self):
        self._ensure_open()
        return nullcontext(self.connection)

    def save_mcp_tool(self, *_args, **_kwargs):
        # Initial admission establishes repository tool metadata. If it no
        # longer exists during a current check, do not mutate it while reading.
        raise ToolAccessError('Current repository operation metadata is missing.')


@contextmanager
def repository_authorization(db):
    """Fresh source-authorized SQLite read transaction; no external effects."""
    with db._get_connection() as conn:
        conn.execute('PRAGMA query_only = ON')
        conn.execute('BEGIN')
        view = RepositoryAuthorizationView(conn)
        try:
            yield view
        finally:
            view.close()
            conn.rollback()
