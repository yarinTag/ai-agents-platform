"""Opt-in live PostgreSQL domain ports aligned with the v5 RLS schema."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
import time
import uuid

from .configuration_snapshot import MigrationConflict, digest
from .hosted_budget import micros
from .postgres_identity import load_actor
from .workflow_history_spec import schema_document as v5_schema_document


class BudgetExceededError(ValueError):
    """Department monthly budget cannot cover the requested reservation."""


class LockConflictError(ValueError):
    """Another execution currently owns the department resource lock."""


class PostgresLivePorts:
    """Tenant-isolated, RLS-enforced live PostgreSQL ports on the v5 schema.

    Every mutation validates the v5 schema signature, sets `app.current_org_id`,
    and verifies current personal authority (`load_actor`) on the same cursor.
    """

    format_version = 5
    scope = 'workflow_capability_history'

    def __init__(self, connect, namespace):
        if (not isinstance(namespace, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,47}', namespace)
                or namespace == 'public' or namespace.startswith('pg_')):
            raise MigrationConflict('Dedicated PostgreSQL namespace required.')
        self.connect = connect
        self.namespace = namespace
        self._expected_signature = digest(v5_schema_document())

    @contextmanager
    def transaction(self, organization_id):
        from psycopg2 import sql
        if not isinstance(organization_id, str) or not organization_id.strip():
            raise MigrationConflict('Explicit current organization required.')
        with self.connect() as connection:
            if connection.autocommit:
                raise MigrationConflict('Atomic PostgreSQL transaction required.')
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(
                    sql.Identifier(self.namespace)))
                cursor.execute("SELECT set_config('app.current_org_id', %s, true)", (organization_id,))
                cursor.execute('SELECT version, signature FROM configuration_schema_version')
                versions = cursor.fetchall()
                if len(versions) != 1 or (versions[0]['version'], versions[0]['signature']) != (
                        self.format_version, self._expected_signature):
                    raise MigrationConflict('v5 PostgreSQL schema is not initialized.')
                yield cursor

    # --- Organizations, Departments, Users ---

    def list_departments(self, org_id, user_id, *, selected_department=None):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id, selected_department=selected_department)
            cursor.execute('SELECT * FROM departments WHERE organization_id = %s ORDER BY id', (org_id,))
            return [dict(r) for r in cursor.fetchall() if actor.allows(r['id'], 1)]

    def get_department(self, org_id, user_id, department_id):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 1)
            cursor.execute(
                'SELECT * FROM departments WHERE organization_id = %s AND id = %s',
                (org_id, department_id),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_users(self, org_id, user_id):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            if not actor.admin:
                raise PermissionError('Organization admin required to list users.')
            cursor.execute(
                """SELECT id, organization_id, email, full_name, role, status, created_at, updated_at
                   FROM users WHERE organization_id = %s ORDER BY id""",
                (org_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    # --- Agents ---

    def list_agents(self, org_id, user_id, *, department_id=None):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id, selected_department=department_id)
            cursor.execute('SELECT * FROM agents WHERE organization_id = %s ORDER BY id', (org_id,))
            rows = [dict(r) for r in cursor.fetchall()]
            return [r for r in rows if actor.allows(r.get('department_id'), 1)]

    def save_agent(self, org_id, user_id, *, agent_id, name, department_id,
                   description='', system_prompt='', model='default'):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 3)
            now = datetime.now(timezone.utc).isoformat()
            cursor.execute(
                """INSERT INTO agents (id, name, description, system_prompt, model,
                                       organization_id, department_id, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (organization_id, id) DO UPDATE SET
                       name = EXCLUDED.name, description = EXCLUDED.description,
                       system_prompt = EXCLUDED.system_prompt, model = EXCLUDED.model,
                       department_id = EXCLUDED.department_id, updated_at = EXCLUDED.updated_at
                   RETURNING *""",
                (agent_id, name, description, system_prompt, model, org_id, department_id, now, now),
            )
            return dict(cursor.fetchone())

    # --- Workflows, Executions, Resource Locks ---

    def list_workflows(self, org_id, user_id, *, department_id=None):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id, selected_department=department_id)
            cursor.execute('SELECT * FROM workflows WHERE organization_id = %s ORDER BY id', (org_id,))
            return [dict(r) for r in cursor.fetchall() if actor.allows(r.get('department_id'), 1)]

    def create_execution(self, org_id, user_id, *, execution_id, workflow_id,
                         trigger_type='MANUAL', trigger_payload=None, status='QUEUED'):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            cursor.execute(
                'SELECT id, department_id, revision FROM workflows WHERE organization_id = %s AND id = %s FOR SHARE',
                (org_id, workflow_id),
            )
            wf = cursor.fetchone()
            if wf is None:
                raise MigrationConflict('Workflow not found.')
            actor.require(wf['department_id'], 2)
            now = datetime.now(timezone.utc).isoformat()
            payload_str = json.dumps(trigger_payload) if trigger_payload is not None else None
            cursor.execute(
                """INSERT INTO workflow_executions
                   (organization_id, id, workflow_id, trigger_type, trigger_payload,
                    status, department_id, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                (org_id, execution_id, workflow_id, trigger_type, payload_str,
                 status, wf['department_id'], now),
            )
            return dict(cursor.fetchone())

    def claim_resource_lock(self, org_id, user_id, *, department_id, resource_key,
                            execution_id, pre_dispatch_seconds=60, now=None):
        """Atomically claim a department resource lock with PostgreSQL conflict fencing."""
        now = time.time() if now is None else now
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 2)
            until = now + pre_dispatch_seconds
            cursor.execute(
                """INSERT INTO workflow_resource_locks
                   (organization_id, department_id, resource_key, execution_id, paused_clean, pre_dispatch_until)
                   VALUES (%s, %s, %s, %s, 0, %s)
                   ON CONFLICT (organization_id, department_id, resource_key) DO NOTHING
                   RETURNING *""",
                (org_id, department_id, resource_key, execution_id, until),
            )
            inserted = cursor.fetchone()
            if inserted is not None:
                return dict(inserted)
            cursor.execute(
                """SELECT organization_id, department_id, resource_key, execution_id,
                          paused_clean, pre_dispatch_until
                   FROM workflow_resource_locks
                   WHERE organization_id = %s AND department_id = %s AND resource_key = %s""",
                (org_id, department_id, resource_key),
            )
            existing = cursor.fetchone()
            if existing is not None and existing['execution_id'] == execution_id:
                return dict(existing)
            raise LockConflictError('Resource lock is already owned by another execution.')

    def release_resource_lock(self, org_id, user_id, *, department_id, resource_key, execution_id):
        """Release a resource lock owned by execution_id and record an audit entry."""
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 2)
            cursor.execute(
                """DELETE FROM workflow_resource_locks
                   WHERE organization_id = %s AND department_id = %s
                     AND resource_key = %s AND execution_id = %s""",
                (org_id, department_id, resource_key, execution_id),
            )
            if cursor.rowcount != 1:
                return False
            self._insert_audit(
                cursor, org_id, 'workflow.resource_lock.released', user_id,
                'workflow_execution', execution_id,
                {'department_id': department_id, 'resource_key': resource_key},
            )
            return True

    # --- Concurrent-Safe Department Budget Reservations ---

    def reserve_department_budget(self, org_id, user_id, *, department_id, execution_id,
                                  task_id, model, reserved_usd, pricing=None, now=None):
        """Atomically reserve model spend serialized per (org, department) without lock-upgrade deadlock."""
        now_dt = now or datetime.now(timezone.utc)
        month_prefix = now_dt.strftime('%Y-%m') + '%'
        req_micros = micros(reserved_usd)
        with self.transaction(org_id) as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('dept-budget:' || %s || ':' || %s, 0))",
                (org_id, department_id),
            )
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 2)
            cursor.execute(
                """SELECT id, monthly_budget_usd, budget_action
                   FROM departments WHERE organization_id = %s AND id = %s""",
                (org_id, department_id),
            )
            dept = cursor.fetchone()
            if dept is None:
                raise MigrationConflict('Department not found.')
            limit_usd = dept['monthly_budget_usd']
            if limit_usd is not None and limit_usd > 0:
                limit_micros = micros(limit_usd)
                cursor.execute(
                    """SELECT COALESCE(SUM(
                           CASE WHEN state = 'SETTLED' THEN COALESCE(charged_micros, 0)
                                ELSE reserved_micros END
                       ), 0) AS committed_micros
                       FROM hosted_model_requests
                       WHERE organization_id = %s AND department_id = %s AND created_at LIKE %s""",
                    (org_id, department_id, month_prefix),
                )
                committed = int(cursor.fetchone()['committed_micros'])
                if committed + req_micros > limit_micros:
                    raise BudgetExceededError('Department monthly budget exceeded.')
            req_id = 'pgreq_' + uuid.uuid4().hex
            cursor.execute(
                """INSERT INTO hosted_model_requests
                   (id, organization_id, department_id, execution_id, task_id, model,
                    state, pricing_json, usage_json, created_at, reserved_micros, charged_micros)
                   VALUES (%s, %s, %s, %s, %s, %s, 'RESERVED', %s, NULL, %s, %s, NULL)
                   RETURNING *""",
                (req_id, org_id, department_id, execution_id, task_id, model,
                 json.dumps(pricing or {}, sort_keys=True), now_dt.isoformat(), req_micros),
            )
            return dict(cursor.fetchone())

    def settle_department_budget(self, org_id, user_id, *, request_id, state,
                                 charged_usd=None, usage=None):
        """Settle a RESERVED budget entry to SETTLED or UNKNOWN."""
        if state not in ('SETTLED', 'UNKNOWN'):
            raise ValueError('Settlement state must be SETTLED or UNKNOWN.')
        charged_micros = micros(charged_usd) if (state == 'SETTLED' and charged_usd is not None) else None
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            cursor.execute(
                """SELECT id, department_id, state FROM hosted_model_requests
                   WHERE organization_id = %s AND id = %s FOR UPDATE""",
                (org_id, request_id),
            )
            row = cursor.fetchone()
            if row is None or row['state'] != 'RESERVED':
                raise MigrationConflict('Budget reservation not found or already settled.')
            actor.require(row['department_id'], 2)
            cursor.execute(
                """UPDATE hosted_model_requests
                   SET state = %s, charged_micros = %s, usage_json = %s
                   WHERE organization_id = %s AND id = %s RETURNING *""",
                (state, charged_micros, json.dumps(usage) if usage is not None else None,
                 org_id, request_id),
            )
            return dict(cursor.fetchone())

    # --- Audit ---

    def _insert_audit(self, cursor, org_id, action, actor_id, entity_type, entity_id, details):
        cursor.execute(
            """INSERT INTO audit_logs
               (organization_id, id, action, actor, entity_type, entity_id, details, timestamp)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (org_id, uuid.uuid4().hex, action, actor_id, entity_type, entity_id,
             json.dumps(details, sort_keys=True), datetime.now(timezone.utc).isoformat()),
        )

    def list_audit_logs(self, org_id, user_id, *, limit=50):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            if not actor.admin:
                raise PermissionError('Organization admin required to list audit logs.')
            cursor.execute(
                """SELECT * FROM audit_logs WHERE organization_id = %s
                   ORDER BY timestamp DESC, id DESC LIMIT %s""",
                (org_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]
