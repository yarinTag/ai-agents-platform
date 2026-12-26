"""Cursor-bound resource reads for the existing provider-neutral policy validator."""
from types import SimpleNamespace

from .department_permissions import github_default_access
from .records import DepartmentMCPAccess
from .execution_snapshot import json_value


class PostgresPolicyView:
    """Private transaction adapter, not a DatabaseManager or execution backend."""
    COLUMNS = {
        'organizations': 'id organization_id',
        'users': 'id organization_id role status',
        'agents': 'id organization_id department_id parent_id workflow_id',
        'workflows': 'id organization_id department_id revision',
        'projects': 'id organization_id',
        'departments': 'id organization_id',
        'mcp_connectors': 'id organization_id name provider status configuration created_at',
    }
    KEYS = {}

    def __init__(self, cursor, organization_id):
        self.cursor, self.organization_id = cursor, organization_id

    def capture_capability_policies(self, organization_id, department_id):
        """Explicit same-cursor port, not a SQLite-compatible SQL connection."""
        from .postgres_policy_capture import capture_policies
        return capture_policies(self, organization_id, department_id)

    def row(self, table, identifier):
        from psycopg2 import sql
        columns = self.COLUMNS[table].split()
        if not isinstance(identifier, str) or not identifier or identifier != identifier.strip():
            return None
        self.cursor.execute('SELECT 1 FROM pg_tables WHERE schemaname=current_schema() AND tablename=%s',
                            (table,))
        if not self.cursor.fetchone():
            return None
        self.cursor.execute(sql.SQL('SELECT {} FROM {} WHERE organization_id=%s AND {}=%s FOR SHARE').format(
            sql.SQL(',').join(map(sql.Identifier, columns)), sql.Identifier(table),
            sql.Identifier(self.KEYS.get(table, 'id'))),
            (self.organization_id, identifier))
        result = self.cursor.fetchone()
        return dict(result) if result else None

    def get_user(self, identifier):
        row = self.row('users', identifier)
        return SimpleNamespace(**row) if row else None

    def get_agent(self, identifier):
        row = self.row('agents', identifier)
        return SimpleNamespace(**row) if row else None

    def get_workflow(self, identifier):
        row = self.row('workflows', identifier)
        return SimpleNamespace(**row) if row else None

    def get_mcp_connector(self, identifier):
        row = self.row('mcp_connectors', identifier)
        if row is None:
            return None
        row['configuration'] = json_value({'configuration': row['configuration'] or '{}'},
                                          'configuration', dict)
        return SimpleNamespace(**row)

    def get_user_departments(self, identifier):
        self.cursor.execute('SELECT m.department_id,m.organization_id,m.role AS department_role '
            'FROM department_members m WHERE m.organization_id=%s AND m.user_id=%s '
            'ORDER BY m.department_id FOR SHARE', (self.organization_id, identifier))
        return [dict(row) for row in self.cursor.fetchall()]

    def get_department_mcp_access(self, department_id, connector_id):
        if self.row('departments', department_id) is None:
            return None
        self.cursor.execute('SELECT * FROM department_mcp_access WHERE organization_id=%s '
            'AND department_id=%s AND connector_id=%s FOR SHARE',
            (self.organization_id, department_id, connector_id))
        row = self.cursor.fetchone()
        if row:
            if row['is_active'] != 1:
                return None  # Inactive override suppresses inherited GitHub defaults.
            return DepartmentMCPAccess(**dict(row))
        connector = self.row('mcp_connectors', connector_id)
        if connector and connector['provider'].lower() == 'github' and connector['status'] == 'CONNECTED':
            json_value({'configuration': connector['configuration'] or '{}'}, 'configuration', dict)
            return github_default_access(connector, department_id, connector_id)
        return None
