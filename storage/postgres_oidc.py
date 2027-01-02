"""PostgreSQL installation identity, keyed by the active v5 decision and tenant."""
import re
import time

from .postgres_identity import load_actor
from .postgres_installation import InstalledPostgres
from .records import Department, Organization, User


class PostgresIdentityStore(InstalledPostgres):
    def scoped_resource(self, user_id, kind, identifier):
        org = self.config.organization_id
        if kind == 'organization':
            return self.get_organization(org) if identifier == org else None
        if kind == 'department':
            try:
                return self.get_department(org, user_id, identifier)
            except PermissionError:
                return None
        if kind == 'task':
            with self.transaction(org) as cursor:
                actor = load_actor(cursor, org, user_id)
                cursor.execute("""SELECT t.run_id,t.organization_id,t.agent_id,s.department_id
                    FROM sandbox_runner_submissions s JOIN task_runs t
                      ON t.organization_id=s.organization_id AND t.run_id=s.execution_id
                    JOIN agents a ON a.id=t.agent_id AND a.organization_id=t.organization_id
                      AND a.department_id=s.department_id
                    WHERE s.organization_id=%s AND s.execution_id=%s AND s.initiator_id=%s
                    AND s.kind='task' AND s.recovery_epoch=%s""", (org,identifier,user_id,self.config.recovery_epoch))
                row = cursor.fetchone()
                return dict(row) if row and actor.allows(row['department_id']) else None
        if kind == 'execution':
            from .execution_support import execution_scope
            with self.transaction(org) as cursor:
                actor = load_actor(cursor, org, user_id)
                if not actor.admin:
                    cursor.execute("""SELECT department_id FROM sandbox_runner_submissions
                        WHERE organization_id=%s AND initiator_id=%s AND execution_id=%s
                        AND workflow_id IS NOT NULL AND recovery_epoch=%s""",
                        (org,user_id,identifier,self.config.recovery_epoch))
                    item = cursor.fetchone()
                    if not item or not actor.allows(item['department_id']):
                        return None
                try:
                    run, _ = execution_scope(cursor, True, org, None, identifier)
                except PermissionError:
                    return None
                return dict(run)
        table = {'agent': 'agents', 'workflow': 'workflows'}.get(kind)
        if not table:
            return None
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, user_id)
            from types import SimpleNamespace
            columns = 'id,organization_id,department_id' + (',definition_json' if kind == 'workflow' else '')
            cursor.execute(f'SELECT {columns} FROM {table} WHERE organization_id=%s AND id=%s',
                           (org, identifier))
            row = cursor.fetchone()
            return SimpleNamespace(**row) if row and actor.allows(row['department_id']) else None

    def activate_identity(self, cfg, *, actor, ticket, previous, recovery=False):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', ticket):
            raise ValueError('Reviewed change required.')
        org = cfg.organization_id
        with self.transaction(org) as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('oidc:' || current_schema() || %s,0))",
                           (org,))
            if not load_actor(cursor, org, actor).admin:
                raise PermissionError('Personal installation administrator required.')
            cursor.execute("""CREATE TABLE IF NOT EXISTS oidc_installation (
                organization_id TEXT PRIMARY KEY REFERENCES organizations(id),
                installation_id TEXT NOT NULL, revision BIGINT NOT NULL, digest TEXT NOT NULL,
                activated BIGINT NOT NULL, expires BIGINT, epoch BIGINT NOT NULL)""")
            cursor.execute("""CREATE TABLE IF NOT EXISTS oidc_used_states (
                organization_id TEXT NOT NULL REFERENCES organizations(id), digest TEXT NOT NULL,
                expires BIGINT NOT NULL, PRIMARY KEY(organization_id,digest))""")
            for table in ('oidc_installation', 'oidc_used_states'):
                cursor.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
                cursor.execute(f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY')
                cursor.execute("""SELECT 1 FROM pg_policies WHERE schemaname=current_schema()
                    AND tablename=%s AND policyname='oidc_scope'""", (table,))
                if not cursor.fetchone():
                    cursor.execute(f"""CREATE POLICY oidc_scope ON {table}
                        USING (organization_id=NULLIF(current_setting('app.current_org_id',true),''))
                        WITH CHECK (organization_id=NULLIF(current_setting('app.current_org_id',true),''))""")
            cursor.execute('SELECT * FROM oidc_installation WHERE organization_id=%s FOR UPDATE', (org,))
            prior = cursor.fetchone()
            if ((not prior and (recovery or previous != 'initial')) or
                    (prior and (previous != prior['digest'] or cfg.revision <= prior['revision']
                                or cfg.installation_id != prior['installation_id']))):
                raise ValueError('Unexpected installation revision.')
            ids = list(cfg.subjects.values())
            cursor.execute("""SELECT id,role,status FROM users WHERE organization_id=%s AND id=ANY(%s)
                              ORDER BY id FOR SHARE""", (org, ids))
            users = cursor.fetchall()
            if (len(users) != len(ids) or (recovery and len(ids) != 1)
                    or not any(u['role'] == 'ORG_ADMIN' and u['status'] == 'ACTIVE' for u in users)):
                raise ValueError('Expected current accounts and an active administrator.')
            now = int(time.time())
            expires = now + 900 if recovery else None
            cursor.execute("""INSERT INTO oidc_installation
                (organization_id,installation_id,revision,digest,activated,expires,epoch)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(organization_id) DO UPDATE SET
                revision=excluded.revision, digest=excluded.digest, activated=excluded.activated,
                expires=excluded.expires, epoch=excluded.epoch""",
                (org, cfg.installation_id, cfg.revision, cfg.digest(), now, expires, self.config.recovery_epoch))
            action = 'recovery' if recovery else 'rotate' if prior else 'bootstrap'
            result = dict(action=action, revision=cfg.revision, digest=cfg.digest(), expires=expires)
            self._insert_audit(cursor, org, 'oidc.' + action, actor, 'organization', org,
                               {**result, 'previous': previous, 'ticket': ticket})
            return result

    def check_identity(self, cfg, *, state=None):
        org = cfg.organization_id
        with self.transaction(org) as cursor:
            cursor.execute('SELECT * FROM oidc_installation WHERE organization_id=%s FOR SHARE', (org,))
            row = cursor.fetchone()
            now = int(time.time())
            if (not row or row['digest'] != cfg.digest() or row['epoch'] != self.config.recovery_epoch
                    or row['revision'] != cfg.revision or row['installation_id'] != cfg.installation_id
                    or row['activated'] > now or (row['expires'] is not None and row['expires'] <= now)):
                raise ValueError('Stale installation identity.')
            if state:
                digest, expiry = state
                cursor.execute('DELETE FROM oidc_used_states WHERE organization_id=%s AND expires<%s',
                               (org, now - 3600))
                cursor.execute("""INSERT INTO oidc_used_states VALUES (%s,%s,%s)
                               ON CONFLICT DO NOTHING RETURNING digest""", (org, digest, expiry))
                if not cursor.fetchone():
                    raise ValueError('Already consumed.')
            return row['expires']

    def get_user(self, user_id):
        org = self.config.organization_id
        with self.transaction(org) as cursor:
            cursor.execute("""SELECT id,organization_id,full_name,email,role,status FROM users
                WHERE organization_id=%s AND id=%s""", (org, user_id))
            row = cursor.fetchone()
            return User(**row) if row else None

    def get_organization(self, organization_id):
        with self.transaction(organization_id) as cursor:
            cursor.execute('SELECT id,name,slug,domain FROM organizations WHERE organization_id=%s AND id=%s',
                           (organization_id, organization_id))
            row = cursor.fetchone()
            return Organization(**row) if row else None

    def get_user_departments(self, user_id):
        org = self.config.organization_id
        with self.transaction(org) as cursor:
            actor = load_actor(cursor, org, user_id)
            cursor.execute("""SELECT d.id AS department_id,d.organization_id,d.name,m.role AS department_role
                FROM departments d JOIN department_members m ON m.organization_id=d.organization_id
                AND m.department_id=d.id WHERE d.organization_id=%s AND m.user_id=%s""", (org, user_id))
            return [dict(row) for row in cursor.fetchall() if actor.allows(row['department_id'])]

    def session_departments(self, org, user_id):
        return [Department(id=row['id'], organization_id=org, name=row['name'])
                for row in self.list_departments(org, user_id)]

    def audit_login(self, cfg, user_id):
        with self.transaction(cfg.organization_id) as cursor:
            load_actor(cursor, cfg.organization_id, user_id)
            self._insert_audit(cursor, cfg.organization_id, 'oidc.login', user_id, 'organization',
                               cfg.organization_id, {'revision': cfg.revision, 'installation': cfg.installation_id})
