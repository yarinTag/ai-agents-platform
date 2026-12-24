"""Opt-in live PostgreSQL domain ports aligned with the v5 RLS schema."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import re
import time
import uuid

from .configuration_snapshot import MigrationConflict, digest
from .hosted_budget import micros, unbooked_micros
from .postgres_identity import load_actor
from .workflow_history_spec import schema_document as v5_schema_document

_DEFAULT_MONTHLY_BUDGET_USD = 100.0
_VALID_TRIGGERS = {'MANUAL', 'WEBHOOK', 'CRON', 'CHANNEL'}
_VALID_CREATE_STATUSES = {'QUEUED', 'RUNNING', 'PENDING'}
_TERMINAL_EXEC_STATUSES = ('COMPLETED', 'FAILED', 'CANCELLED')
_TERMINAL_STEP_STATUSES = ('COMPLETED', 'FAILED', 'CANCELLED', 'SKIPPED')


class BudgetExceededError(ValueError):
    """Department monthly budget cannot cover the requested reservation."""


class LockConflictError(ValueError):
    """Another execution currently owns the department resource lock."""


def _validate_exact_id(value, label):
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > 200 or any(ord(ch) < 32 for ch in value)):
        raise ValueError(f'{label} must be a non-empty exact identifier.')
    return value


def _utc_now(now=None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


class PostgresLivePorts:
    """Tenant-isolated, RLS-enforced live PostgreSQL ports on the v5 schema.

    Every mutation validates the v5 schema signature, sets `app.current_org_id`,
    checks current personal authority (`load_actor`) on the same cursor, and
    refuses to mutate archive-held records in `operational_recovery_holds`.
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
        if (not isinstance(organization_id, str) or not organization_id
                or organization_id != organization_id.strip()
                or any(ord(ch) < 32 for ch in organization_id)):
            raise MigrationConflict('Explicit exact organization_id required.')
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

    @staticmethod
    def _ensure_not_held(cursor, org_id, source_table, keys):
        cursor.execute(
            """SELECT 1 FROM operational_recovery_holds
               WHERE organization_id = %s AND source_table = %s AND record_key = %s
                 AND replay_allowed = FALSE FOR SHARE""",
            (org_id, source_table, digest(list(keys))),
        )
        if cursor.fetchone() is not None:
            raise MigrationConflict(f'Record in {source_table} is archive-held and cannot be mutated.')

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
        _validate_exact_id(agent_id, 'agent_id')
        _validate_exact_id(department_id, 'department_id')
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 3)
            self._ensure_not_held(cursor, org_id, 'agents', [agent_id])
            cursor.execute(
                'SELECT department_id FROM agents WHERE organization_id = %s AND id = %s FOR UPDATE',
                (org_id, agent_id),
            )
            existing = cursor.fetchone()
            if existing is not None:
                existing_dept = existing['department_id']
                actor.require(existing_dept, 3)
                if existing_dept != department_id:
                    raise PermissionError('Transferring an agent across departments is not allowed.')
            now = datetime.now(timezone.utc).isoformat()
            cursor.execute(
                """INSERT INTO agents (id, name, description, system_prompt, model,
                                       organization_id, department_id, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (organization_id, id) DO UPDATE SET
                       name = EXCLUDED.name, description = EXCLUDED.description,
                       system_prompt = EXCLUDED.system_prompt, model = EXCLUDED.model,
                       updated_at = EXCLUDED.updated_at
                   WHERE agents.department_id = EXCLUDED.department_id
                   RETURNING *""",
                (agent_id, name, description, system_prompt, model, org_id, department_id, now, now),
            )
            saved_row = cursor.fetchone()
            if saved_row is None:
                raise PermissionError('Transferring an agent across departments is not allowed.')
            saved = dict(saved_row)
            self._insert_audit(
                cursor, org_id, 'agent.saved', user_id, 'agent', agent_id,
                {'department_id': department_id, 'updated': existing is not None},
            )
            return saved

    # --- Workflows, Executions, Resource Locks ---

    def list_workflows(self, org_id, user_id, *, department_id=None):
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id, selected_department=department_id)
            cursor.execute('SELECT * FROM workflows WHERE organization_id = %s ORDER BY id', (org_id,))
            return [dict(r) for r in cursor.fetchall() if actor.allows(r.get('department_id'), 1)]

    def create_execution(self, org_id, user_id, *, execution_id, workflow_id,
                         trigger_type='MANUAL', trigger_payload=None, status='QUEUED'):
        _validate_exact_id(execution_id, 'execution_id')
        _validate_exact_id(workflow_id, 'workflow_id')
        if trigger_type not in _VALID_TRIGGERS:
            raise ValueError('Unsupported workflow trigger_type.')
        if status not in _VALID_CREATE_STATUSES:
            raise ValueError('Unsupported initial execution status.')
        payload_str = (
            json.dumps(trigger_payload, allow_nan=False) if trigger_payload is not None else None
        )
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
        _validate_exact_id(department_id, 'department_id')
        _validate_exact_id(resource_key, 'resource_key')
        _validate_exact_id(execution_id, 'execution_id')
        if (isinstance(pre_dispatch_seconds, bool)
                or not isinstance(pre_dispatch_seconds, (int, float))
                or not math.isfinite(pre_dispatch_seconds)
                or pre_dispatch_seconds <= 0):
            raise ValueError('pre_dispatch_seconds must be a finite positive number.')
        now = time.time() if now is None else now
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 2)
            self._ensure_not_held(cursor, org_id, 'workflow_executions', [execution_id])
            cursor.execute(
                """SELECT id, department_id, status FROM workflow_executions
                   WHERE organization_id = %s AND id = %s FOR SHARE""",
                (org_id, execution_id),
            )
            execution = cursor.fetchone()
            if (execution is None or execution['department_id'] != department_id
                    or execution['status'] != 'RUNNING'):
                raise LockConflictError('Execution must be RUNNING in the requested department to claim a lock.')
            until = now + pre_dispatch_seconds
            cursor.execute(
                """INSERT INTO workflow_resource_locks
                   (organization_id, department_id, resource_key, execution_id, paused_clean, pre_dispatch_until)
                   VALUES (%s, %s, %s, %s, 0, %s)
                   ON CONFLICT DO NOTHING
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
            if (existing is not None and existing['execution_id'] == execution_id
                    and existing['paused_clean'] == 0
                    and (existing['pre_dispatch_until'] is None or existing['pre_dispatch_until'] > now)):
                return dict(existing)
            raise LockConflictError('Resource lock is owned by another execution or execution already holds a lock.')

    def release_resource_lock(self, org_id, user_id, *, department_id, resource_key, execution_id):
        """Release a terminal paused_clean resource lock once steps, tasks, and workspaces settle."""
        _validate_exact_id(department_id, 'department_id')
        _validate_exact_id(resource_key, 'resource_key')
        _validate_exact_id(execution_id, 'execution_id')
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 3)
            self._ensure_not_held(cursor, org_id, 'workflow_resource_locks', [department_id, resource_key])
            cursor.execute(
                """DELETE FROM workflow_resource_locks l
                   WHERE l.organization_id = %s AND l.department_id = %s
                     AND l.resource_key = %s AND l.execution_id = %s
                     AND l.paused_clean = 1
                     AND EXISTS (
                         SELECT 1 FROM workflow_executions x
                         WHERE x.organization_id = l.organization_id AND x.id = l.execution_id
                           AND x.status IN ('COMPLETED','FAILED','CANCELLED')
                     )
                     AND NOT EXISTS (
                         SELECT 1 FROM workflow_step_runs s
                         WHERE s.organization_id = l.organization_id AND s.execution_id = l.execution_id
                           AND s.status NOT IN ('COMPLETED','FAILED','CANCELLED','SKIPPED')
                     )
                     AND NOT EXISTS (
                         SELECT 1 FROM workflow_repo_workspaces r
                         WHERE r.organization_id = l.organization_id AND r.execution_id = l.execution_id
                           AND (
                               r.workspace_json IS NULL
                               OR NOT pg_input_is_valid(r.workspace_json, 'jsonb')
                               OR jsonb_typeof(r.workspace_json::jsonb) <> 'object'
                               OR COALESCE(r.workspace_json::jsonb ->> 'state', '') <> 'RELEASED'
                           )
                     )
                     AND NOT EXISTS (
                         WITH RECURSIVE owned(run_id) AS (
                             SELECT s.task_run_id FROM workflow_step_runs s
                             WHERE s.organization_id = l.organization_id AND s.execution_id = l.execution_id
                               AND s.task_run_id IS NOT NULL
                             UNION
                             SELECT t2.run_id FROM task_runs t2
                             JOIN owned o ON t2.parent_task_id = o.run_id OR t2.root_task_id = o.run_id
                             WHERE t2.organization_id = l.organization_id
                         )
                         SELECT 1 FROM owned o
                         LEFT JOIN task_runs t ON t.organization_id = l.organization_id AND t.run_id = o.run_id
                         WHERE t.run_id IS NULL
                            OR LOWER(t.status) NOT IN ('completed','failed','cancelled')
                            OR NOT (
                                t.events IS NOT NULL
                                AND pg_input_is_valid(t.events, 'jsonb')
                                AND jsonb_typeof(t.events::jsonb) = 'array'
                                AND EXISTS (
                                    SELECT 1 FROM jsonb_array_elements(t.events::jsonb) ev
                                    WHERE jsonb_typeof(ev) = 'object'
                                      AND ev ->> 'type' = 'workflow_task_cleanup_confirmed'
                                      AND ev ->> 'task_id' = t.run_id
                                      AND ev ->> 'status' = LOWER(t.status)
                                      AND ev ->> 'created_at' = t.created_at
                                      AND ev ? 'started_at'
                                      AND ev ->> 'started_at' IS NOT DISTINCT FROM t.started_at
                                      AND ev ->> 'ended_at' = t.ended_at
                                )
                            )
                     )""",
                (org_id, department_id, resource_key, execution_id),
            )
            if cursor.rowcount != 1:
                return False
            self._insert_audit(
                cursor, org_id, 'workflow.resource_lock.retired', user_id,
                'workflow_execution', execution_id,
                {'department_id': department_id, 'resource_key': resource_key},
            )
            return True

    # --- Concurrent-Safe Department Budget Reservations ---

    def reserve_department_budget(self, org_id, user_id, *, department_id, execution_id,
                                  task_id, model, reserved_usd, pricing=None, now=None):
        """Atomically reserve model spend matching SQLite hosted_budget fail-closed semantics."""
        _validate_exact_id(department_id, 'department_id')
        _validate_exact_id(execution_id, 'execution_id')
        _validate_exact_id(task_id, 'task_id')
        now_dt = _utc_now(now)
        month_prefix = now_dt.strftime('%Y-%m') + '%'
        req_micros = micros(reserved_usd)
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            actor.require(department_id, 2)
            cursor.execute(
                """SELECT pg_advisory_xact_lock(
                       hashtextextended('dept-budget:' || current_schema() || ':' || %s || ':' || %s, 0)
                   )""",
                (org_id, department_id),
            )
            cursor.execute(
                """SELECT id, department_id FROM workflow_executions
                   WHERE organization_id = %s AND id = %s FOR SHARE""",
                (org_id, execution_id),
            )
            execution = cursor.fetchone()
            if execution is None or execution['department_id'] != department_id:
                raise MigrationConflict('Execution does not belong to the requested department.')
            cursor.execute(
                """SELECT id, monthly_budget_usd, budget_action
                   FROM departments WHERE organization_id = %s AND id = %s""",
                (org_id, department_id),
            )
            dept = cursor.fetchone()
            if dept is None:
                raise MigrationConflict('Department not found.')
            raw_limit = dept['monthly_budget_usd']
            limit_usd = _DEFAULT_MONTHLY_BUDGET_USD if raw_limit is None else float(raw_limit)
            if limit_usd <= 0:
                if req_micros > 0:
                    raise BudgetExceededError('Department monthly budget does not allow positive spend.')
                limit_micros = 0
            else:
                limit_micros = micros(limit_usd)

            cursor.execute(
                """SELECT COALESCE(SUM(total_cost_usd), 0) AS total
                   FROM workflow_executions
                   WHERE organization_id = %s AND department_id = %s AND created_at LIKE %s""",
                (org_id, department_id, month_prefix),
            )
            workflow_usd = float(cursor.fetchone()['total'])
            cursor.execute(
                """SELECT COALESCE(SUM(cost_usd), 0) AS total
                   FROM workflow_builder_jobs
                   WHERE organization_id = %s AND department_id = %s
                     AND created_at LIKE %s AND cost_source = 'API_KEY'""",
                (org_id, department_id, month_prefix),
            )
            builder_usd = float(cursor.fetchone()['total'])
            cursor.execute(
                """SELECT r.execution_id,
                          SUM(COALESCE(r.charged_micros, 0)) AS ledger,
                          COALESCE(e.total_cost_usd, 0) AS booked,
                          e.created_at AS execution_created
                   FROM hosted_model_requests r
                   LEFT JOIN workflow_executions e
                     ON e.organization_id = r.organization_id AND e.id = r.execution_id
                   WHERE r.organization_id = %s AND r.department_id = %s AND r.created_at LIKE %s
                   GROUP BY r.execution_id, e.total_cost_usd, e.created_at""",
                (org_id, department_id, month_prefix),
            )
            outstanding = unbooked_micros(cursor.fetchall(), month_prefix)
            booked_micros = micros(workflow_usd + builder_usd) + outstanding
            cursor.execute(
                """SELECT COALESCE(SUM(reserved_micros), 0) AS held
                   FROM hosted_model_requests
                   WHERE organization_id = %s AND department_id = %s
                     AND created_at LIKE %s AND state IN ('RESERVED', 'UNKNOWN')""",
                (org_id, department_id, month_prefix),
            )
            held_micros = int(cursor.fetchone()['held'])
            if booked_micros + held_micros + req_micros >= limit_micros:
                raise BudgetExceededError('Department monthly budget exceeded.')

            req_id = 'pgreq_' + uuid.uuid4().hex
            cursor.execute(
                """INSERT INTO hosted_model_requests
                   (id, organization_id, department_id, execution_id, task_id, model,
                    state, pricing_json, usage_json, created_at, reserved_micros, charged_micros)
                   VALUES (%s, %s, %s, %s, %s, %s, 'RESERVED', %s, NULL, %s, %s, NULL)
                   RETURNING *""",
                (req_id, org_id, department_id, execution_id, task_id, model,
                 json.dumps(pricing or {}, sort_keys=True, allow_nan=False), now_dt.isoformat(), req_micros),
            )
            return dict(cursor.fetchone())

    def settle_department_budget(self, org_id, user_id, *, request_id, state,
                                 charged_usd=None, usage=None):
        """Settle a RESERVED budget entry to SETTLED (requires charged_usd) or UNKNOWN (no charged_usd)."""
        _validate_exact_id(request_id, 'request_id')
        if state not in ('SETTLED', 'UNKNOWN'):
            raise ValueError('Settlement state must be SETTLED or UNKNOWN.')
        if state == 'SETTLED' and charged_usd is None:
            raise ValueError('SETTLED budget entries require an explicit charged_usd amount.')
        if state == 'UNKNOWN' and charged_usd is not None:
            raise ValueError('UNKNOWN budget entries must not supply charged_usd.')
        charged_micros = micros(charged_usd) if state == 'SETTLED' else None
        usage_str = json.dumps(usage, allow_nan=False) if usage is not None else None
        with self.transaction(org_id) as cursor:
            actor = load_actor(cursor, org_id, user_id)
            self._ensure_not_held(cursor, org_id, 'hosted_model_requests', [request_id])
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
                (state, charged_micros, usage_str, org_id, request_id),
            )
            return dict(cursor.fetchone())

    # --- Audit ---

    def _insert_audit(self, cursor, org_id, action, actor_id, entity_type, entity_id, details):
        cursor.execute(
            """INSERT INTO audit_logs
               (organization_id, id, action, actor, entity_type, entity_id, details, timestamp)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (org_id, uuid.uuid4().hex, action, actor_id, entity_type, entity_id,
             json.dumps(details, sort_keys=True, allow_nan=False), datetime.now(timezone.utc).isoformat()),
        )

    def list_audit_logs(self, org_id, user_id, *, limit=50):
        if type(limit) is not int or limit < 1 or limit > 500:
            raise ValueError('limit must be an integer between 1 and 500.')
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
