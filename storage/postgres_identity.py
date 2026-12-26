"""Personal current PostgreSQL identities; no JWT role or service/admin fallback."""
from dataclasses import dataclass
from types import MappingProxyType

from governance.policy import RANK


@dataclass(frozen=True)
class PostgresActor:
    organization_id: str
    user_id: str
    role: str
    departments: object
    selected_department: str | None = None

    @property
    def admin(self):
        return self.role == 'ORG_ADMIN'

    def allows(self, department_id=None, level=1):
        if department_id:
            return (self.selected_department in (None, department_id) and
                    self.departments.get(department_id, 0) >= level)
        return self.admin or (level == 1 and bool(self.departments))

    def require(self, department_id=None, level=1):
        if not self.allows(department_id, level):
            raise PermissionError('Current personal scope authority required.')


def load_actor(cursor, organization_id, user_id, *, selected_department=None):
    """Caller owns a signature-validated tenant transaction and retains all locks.

    The authenticated identity selects a user; current rows supply all authority.
    Never retain the returned actor across transactions as an authorization cache.
    Organization is locked first to serialize first policy/grant writes by the
    corresponding governed writer, including currently absent membership rows.
    """
    if not isinstance(user_id, str) or not user_id or user_id != user_id.strip():
        raise PermissionError('Current personal identity required.')
    if selected_department is not None and (not isinstance(selected_department, str) or
            not selected_department or selected_department != selected_department.strip()):
        raise PermissionError('Exact selected department required.')
    cursor.execute("SELECT current_setting('app.current_org_id',true) AS organization_id")
    if cursor.fetchone()['organization_id'] != organization_id:
        raise PermissionError('Current transaction scope required.')
    cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR SHARE',
                   (organization_id, organization_id))
    if not cursor.fetchone():
        raise PermissionError('Current organization unavailable.')
    cursor.execute('SELECT id,organization_id,role,status FROM users '
                   'WHERE organization_id=%s AND id=%s FOR SHARE', (organization_id, user_id))
    user = cursor.fetchone()
    if not user or user['status'] != 'ACTIVE' or user['role'] not in RANK:
        raise PermissionError('Current personal identity required.')
    cursor.execute('SELECT id FROM departments WHERE organization_id=%s ORDER BY id FOR SHARE',
                   (organization_id,))
    departments = {row['id']: 4 if user['role'] == 'ORG_ADMIN' else 0 for row in cursor.fetchall()}
    if user['role'] != 'ORG_ADMIN':
        cursor.execute('SELECT department_id,role FROM department_members '
                       'WHERE organization_id=%s AND user_id=%s ORDER BY department_id FOR SHARE',
                       (organization_id, user_id))
        for row in cursor.fetchall():
            if row['department_id'] in departments:
                departments[row['department_id']] = min(RANK[user['role']], RANK.get(row['role'], 0))
        departments = {key: value for key, value in departments.items() if value > 0}
    if selected_department is not None and selected_department not in departments:
        raise PermissionError('Selected department is unavailable.')
    return PostgresActor(organization_id, user_id, user['role'],
                         MappingProxyType(departments), selected_department)
