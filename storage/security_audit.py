"""Current owner joins for administrative audit reads and local support packages."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import hmac
import json
import secrets

from .postgres_identity import load_actor
from .postgres_installation import InstalledPostgres

# Join a reviewed resource source. Free-form details never establish authority.
_BINDINGS = (
    (('organization',), 'organizations r', 'r.id', 'r.id', 'NULL'),
    (('department',), 'departments r', 'r.id', 'r.organization_id', 'r.id'),
    (('agent',), 'agents r', 'r.id', 'r.organization_id', 'r.department_id'),
    (('workflow',), 'workflows r', 'r.id', 'r.organization_id', 'r.department_id'),
    (('execution', 'workflow_execution'), 'workflow_executions r JOIN workflows w '
     'ON w.id=r.workflow_id AND w.department_id=r.department_id', 'r.id', 'w.organization_id', 'r.department_id'),
    (('task', 'task_run'), 'task_runs r JOIN agents a ON a.id=r.agent_id AND a.organization_id=r.organization_id',
     'r.run_id', 'r.organization_id', 'a.department_id'),
    (('user',), 'users r', 'r.id', 'r.organization_id', 'NULL'),
    (('project',), 'projects r', 'r.id', 'r.organization_id', 'NULL'),
    (('connector', 'mcp_connector'), 'mcp_connectors r', 'r.id', 'r.organization_id', 'NULL'),
)


@contextmanager
def _transaction(db, org, user, department):
    if not user:
        raise PermissionError('Personal administrator required.')
    if isinstance(db, InstalledPostgres):
        with db.transaction(org) as cursor:
            if not load_actor(cursor, org, user, selected_department=department).admin:
                raise PermissionError('Administrator required.')
            yield cursor, True
    else:
        with db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute("""SELECT 1 FROM users u JOIN organizations o ON o.id=u.organization_id
                    WHERE u.id=? AND o.id=? AND u.status='ACTIVE' AND u.role='ORG_ADMIN'""",
                    (user, org)).fetchone():
                raise PermissionError('Administrator required.')
            if department is not None and not conn.execute(
                    'SELECT 1 FROM departments WHERE organization_id=? AND id=?', (org, department)).fetchone():
                raise PermissionError('Unknown department.')
            yield conn.cursor(), False
            conn.commit()


def _rows(cursor, postgres, org, department, filters, limit):
    marker = '%s' if postgres else '?'
    clauses, params = [], []
    for kinds, source, resource, tenant, dept in _BINDINGS:
        if department and dept == 'NULL':
            continue
        labels = ','.join("'" + kind + "'" for kind in kinds)
        conditions = [f'l.entity_type IN ({labels})', f'{tenant}={marker}']
        params.extend((org, org))  # Actor lookup, then resource owner.
        if postgres:
            conditions.append('l.organization_id=%s')
            params.append(org)
        if department:
            conditions.append(f'{dept}={marker}')
            params.append(department)
        if not postgres:
            conditions.append("""CASE WHEN l.details IS NULL THEN 1
                WHEN json_valid(l.details) AND length(l.details)<=65536 THEN
                json_type(l.details)='object'
                AND (json_type(l.details,'$.organization_id') IS NULL OR
                     json_extract(l.details,'$.organization_id')=?)
                AND (json_type(l.details,'$.department_id') IS NULL OR
                     json_extract(l.details,'$.department_id') IS NULL OR
                     json_extract(l.details,'$.department_id')=""" + dept + """)
                ELSE 0 END""")
            params.append(org)
        for field in ('actor', 'action', 'entity_type'):
            if filters.get(field) is not None:
                conditions.append(f'l.{field}={marker}')
                params.append(filters[field])
        clauses.append(f"""SELECT l.id AS id,l.action,l.entity_type,l.entity_id,l.timestamp AS timestamp,
            CASE WHEN EXISTS(SELECT 1 FROM users u WHERE u.id=l.actor AND u.organization_id={marker})
                 THEN l.actor ELSE 'system' END AS actor,
            l.correlation_id FROM {source} JOIN audit_logs l ON {resource}=l.entity_id
            WHERE """ + ' AND '.join(conditions))
    cursor.execute(' UNION ALL '.join(clauses) + f' ORDER BY timestamp DESC,id DESC LIMIT {marker}',
                   (*params, limit))
    return [dict(row) for row in cursor.fetchall()]


def _support(rows):
    # Fresh per download. Matching events correlate only inside this package.
    key = secrets.token_bytes(32)

    def alias(kind, value):
        return hmac.digest(key, (kind + '\0' + value).encode(), 'sha256').hex()[:24]

    records = []
    for row in rows:
        try:
            day = datetime.fromisoformat(str(row['timestamp'])).date().isoformat()
        except ValueError:
            day = None
        records.append(dict(day=day, resource_type=row['entity_type'],
                            resource=alias(row['entity_type'], row['entity_id']),
                            operation=alias('action', row['action']),
                            correlation=alias('trace', row['correlation_id']) if row['correlation_id'] else None))
    return {'format': 'security-audit.v1', 'records': records}


def read_security_audit(db, org, user, department, *, limit=100, export=False, **filters):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('Invalid audit limit.')
    with _transaction(db, org, user, department) as (cursor, postgres):
        rows = _rows(cursor, postgres, org, department, filters, limit)
        if not export:
            return rows
        bundle = _support(rows)
        record_export(db, cursor, postgres, org, user, department, bundle, len(rows))
        return bundle


def record_export(db, cursor, postgres, org, user, department, bundle, count, *, execution=None):
    sha = hashlib.sha256(json.dumps(bundle, separators=(',', ':')).encode()).hexdigest()
    kind, identifier = ('department', department) if department else ('organization', org)
    if execution:
        kind, identifier = 'execution', execution
    details = dict(organization_id=org, department_id=department, count=count, sha256=sha,
                   format=bundle['format'])
    if postgres:
        db._insert_audit(cursor, org, 'audit.support.export', user, kind, identifier, details)
    else:
        db.log_audit('audit.support.export', user, kind, identifier, details, connection=cursor.connection)
