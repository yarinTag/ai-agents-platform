"""Opt-in SQLite registry. Every operation uses the caller's authority connection."""
import json
import uuid
from contextlib import contextmanager

from regression.definitions import (
    DatasetContract,
    Environment,
    ImpactMappingContract,
    Suite,
    canonical,
    digest,
)
from regression.planner import workflow_binding
from .regression_schema import install_schema
from .sqlite_cutover_guards import CONTROL_TABLE

LEVELS = {'MEMBER': 1, 'OPERATOR': 2, 'MANAGER': 3, 'ORG_ADMIN': 4}


class Unavailable(Exception):
    pass


class Conflict(Exception):
    pass


def install(db):
    """Explicit schema installation on an isolated, pre-cutover SQLite database."""
    require_local(db)
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        require_pre_cutover(conn)
        install_schema(conn)


def require_pre_cutover(conn):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (CONTROL_TABLE,)).fetchone():
        raise Unavailable()


def require_local(db):
    import os
    from persistence import DatabaseManager
    if (not isinstance(db, DatabaseManager) or 'PLATFORM_STORAGE_BACKEND_CONFIG' in os.environ
            or 'PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE' in os.environ):
        raise Unavailable()


@contextmanager
def session(actor, department, level, *, write=False):
    require_local(actor.db)
    if not actor.user_id or not actor.allows(department, level) or write and level < 2:
        raise PermissionError()
    scope = (actor.organization_id, department)
    with actor.db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        require_pre_cutover(conn)
        row = conn.execute("""SELECT u.role, m.role AS membership FROM users u
            JOIN departments d ON d.organization_id=u.organization_id
            LEFT JOIN department_members m ON m.user_id=u.id AND m.department_id=d.id
            WHERE u.organization_id=? AND d.id=? AND u.id=? AND u.status='ACTIVE'""",
            (*scope, actor.user_id)).fetchone()
        if not row or (row['role'] != 'ORG_ADMIN' and min(
                LEVELS.get(row['role'], 0), LEVELS.get(row['membership'], 0)) < level):
            raise PermissionError()
        if conn.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                AND name IN ('regression_revisions','regression_plans')""").fetchone()[0] != 2:
            raise Unavailable()
        yield Registry(conn, scope, actor.user_id, level if write else 1)


def _kind_for(definition) -> str:
    if isinstance(definition, Suite):
        return 'suite'
    if isinstance(definition, Environment):
        return 'environment'
    if isinstance(definition, DatasetContract):
        return 'dataset'
    if isinstance(definition, ImpactMappingContract):
        return 'impact_mapping'
    raise ValueError('Unsupported regression definition type')


class Registry:
    def __init__(self, conn, scope, user, write_level):
        self.conn, self.scope, self.user, self.write_level = conn, scope, user, write_level

    def _workflow(self, suite, target=None):
        row = self.conn.execute("""SELECT definition_json FROM workflows
            WHERE organization_id=? AND department_id=? AND id=? AND revision=? AND is_active=1""",
            (*self.scope, suite.workflow_id, suite.workflow_revision)).fetchone()
        if not row:
            raise Conflict()
        try:
            return workflow_binding(row[0], suite, target)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise Conflict() from exc

    def save(self, definition, identifier=None, expected=0):
        if self.write_level < 3:
            raise PermissionError()
        kind = _kind_for(definition)
        if identifier is None:
            if expected != 0:
                raise Conflict()
            identifier = uuid.uuid4().hex
        elif self.latest(kind, identifier)['revision'] != expected:
            raise Conflict()
        data = definition.model_dump(mode='json')
        if kind == 'suite':
            data['workflow_sha256'] = self._workflow(definition)
        self.conn.execute("""INSERT INTO regression_revisions
            (organization_id,department_id,kind,object_id,revision,schema_version,
             definition_json,definition_sha256,actor_id) VALUES (?,?,?,?,?,1,?,?,?)""",
            (*self.scope, kind, identifier, expected + 1, canonical(data), digest(data), self.user))
        return self.latest(kind, identifier)

    @staticmethod
    def decode(row):
        result = dict(row)
        data = json.loads(result.pop('definition_json'))
        if result['schema_version'] != 1 or digest(data) != result['definition_sha256']:
            raise Conflict()
        result['definition'] = data
        return result

    def latest(self, kind, identifier):
        row = self.conn.execute("""SELECT * FROM regression_revisions WHERE
            organization_id=? AND department_id=? AND kind=? AND object_id=?
            ORDER BY revision DESC LIMIT 1""", (*self.scope, kind, identifier)).fetchone()
        if not row:
            raise LookupError()
        return self.decode(row)

    def page(self, kind, identifier, limit, offset):
        args = (*self.scope, kind)
        if identifier:
            self.latest(kind, identifier)
            rows = self.conn.execute("""SELECT * FROM regression_revisions WHERE
                organization_id=? AND department_id=? AND kind=? AND object_id=?
                ORDER BY revision DESC LIMIT ? OFFSET ?""", (*args, identifier, limit, offset))
        else:
            rows = self.conn.execute("""SELECT * FROM regression_revisions r WHERE
                organization_id=? AND department_id=? AND kind=? AND revision=(
                    SELECT max(revision) FROM regression_revisions h WHERE
                    h.organization_id=r.organization_id AND h.department_id=r.department_id
                    AND h.kind=r.kind AND h.object_id=r.object_id)
                ORDER BY object_id LIMIT ? OFFSET ?""", (*args, limit, offset))
        return [self.decode(row) for row in rows]

    def preview(self, identifier, request):
        suite = self.latest('suite', identifier)
        env = self.latest('environment', request.environment_id)
        if suite['revision'] != request.suite_revision or env['revision'] != request.environment_revision:
            raise Conflict()
        data = suite['definition'].copy()
        binding = data.pop('workflow_sha256')
        definition = Suite.model_validate(data)
        if binding != self._workflow(definition, request.target_commit):
            raise Conflict()
        plan = dict(schema_version=1, organization_id=self.scope[0], department_id=self.scope[1],
                    initiator_id=self.user, suite_id=identifier, suite_sha256=suite['definition_sha256'],
                    environment_sha256=env['definition_sha256'], workflow_sha256=binding,
                    selection=[case.key for case in definition.cases], **request.model_dump())
        return {'plan': plan, 'plan_sha256': digest(plan), 'dispatch_authorized': False}

    def freeze(self, identifier, request, key):
        if self.write_level < 2:
            raise PermissionError()
        fingerprint = digest([identifier, request.model_dump()])
        params = (*self.scope, self.user, key)
        existing = self.conn.execute("""SELECT plan_id,request_sha256 FROM regression_plans
            WHERE organization_id=? AND department_id=? AND actor_id=? AND request_key=?""",
            params).fetchone()
        if existing:
            if existing['request_sha256'] != fingerprint:
                raise Conflict()
            return self.plan(existing['plan_id'])
        preview = self.preview(identifier, request)
        plan_id = uuid.uuid4().hex
        self.conn.execute("""INSERT INTO regression_plans
            (organization_id,department_id,actor_id,request_key,request_sha256,plan_id,plan_json,plan_sha256)
            VALUES (?,?,?,?,?,?,?,?)""", (*params, fingerprint, plan_id,
            canonical(preview['plan']), preview['plan_sha256']))
        return self.plan(plan_id)

    def plan(self, plan_id):
        row = self.conn.execute("""SELECT plan_json,plan_sha256,created_at FROM regression_plans
            WHERE organization_id=? AND department_id=? AND actor_id=? AND plan_id=?""",
            (*self.scope, self.user, plan_id)).fetchone()
        if not row:
            raise LookupError()
        data = json.loads(row['plan_json'])
        if digest(data) != row['plan_sha256'] or (
                data['organization_id'], data['department_id'], data['initiator_id']) != (*self.scope, self.user):
            raise Conflict()
        return dict(plan_id=plan_id, plan=data, plan_sha256=row['plan_sha256'],
                    created_at=row['created_at'], dispatch_authorized=False)
