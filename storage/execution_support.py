"""Customer-generated execution diagnostics. Never include payloads, names, or credentials."""
import hashlib
import hmac
import json
import secrets

from .security_audit import _transaction, record_export

_STATES = frozenset('PENDING QUEUED RUNNING COMPLETED FAILED CANCELLED CANCELLING WAITING_APPROVAL '
                    'SKIPPED INTERRUPTED PAUSED BLOCKED RELEASED PROMOTED PUBLISHED_PROMOTION_BLOCKED '
                    'CLAIMED UNSETTLED NOT_SENT CONFIRMED UNKNOWN'.split())


def _state(value):
    return value if value in _STATES else 'OTHER'


def _require(ok):
    if not ok:
        raise PermissionError('Execution evidence unavailable for this scope.')


def _bounded(cursor):
    rows = cursor.fetchmany(101)
    _require(len(rows) <= 100)
    return rows


def execution_scope(cursor, postgres, org, department, execution):
    def select(query, values):
        cursor.execute(query.replace('?', '%s') if postgres else query, values)
    select("""SELECT x.id,x.workflow_id,x.department_id,x.status FROM workflow_executions x
        JOIN workflows w ON w.id=x.workflow_id AND w.department_id=x.department_id
        WHERE w.organization_id=? AND x.id=?""", (org, execution))
    run = cursor.fetchone()
    _require(run and run['department_id'] and (not department or run['department_id'] == department))
    select("""SELECT s.id,s.step_key,s.status,s.agent_id,s.task_run_id,
        a.organization_id AS owner,a.department_id AS department,t.organization_id AS task_owner,
        t.agent_id AS worker,t.project_id,p.organization_id AS project_owner
        FROM workflow_step_runs s LEFT JOIN agents a ON a.id=s.agent_id
        LEFT JOIN task_runs t ON t.run_id=s.task_run_id
        LEFT JOIN projects p ON p.id=t.project_id
        WHERE s.execution_id=? ORDER BY s.id LIMIT 101""", (execution,))
    steps = _bounded(cursor)
    for s in steps:
        if s['agent_id'] is not None:
            _require(s['owner'] == org and s['department'] == run['department_id'])
        if s['task_run_id'] is not None:
            _require(s['agent_id'] and s['task_owner'] == org and s['worker'] == s['agent_id']
                     and (s['project_id'] is None or s['project_owner'] == org))
    return run, steps


def _runner(cursor, org, execution, steps, alias, installation):
    from runner.models import RunnerPlan, OwnedResource
    cursor.execute("""SELECT tablename FROM pg_tables WHERE schemaname=current_schema()
                      AND tablename IN ('sandbox_runner_attempts','agent_artifact_manifests')""")
    names = {r['tablename'] for r in cursor.fetchall()}
    if 'sandbox_runner_attempts' not in names:
        return None
    cursor.execute("""SELECT attempt_id,plan_json,plan_sha256,state,revoked,operation_state,resources_json
                      FROM sandbox_runner_attempts WHERE organization_id=%s AND execution_id=%s
                      AND installation_id=%s ORDER BY attempt_id LIMIT 101""", (org, execution, installation))
    attempts = []
    for row in _bounded(cursor):
        identifier = row['attempt_id']
        try:
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            resources = [OwnedResource.model_validate(r) for r in json.loads(row['resources_json'])]
        except (ValueError, TypeError, RecursionError):
            raise PermissionError('Invalid runner evidence.') from None
        _require(plan.fingerprint() == row['plan_sha256'] and plan.attempt.organization_id == org
                 and plan.attempt.attempt_id == identifier and any(s['agent_id'] == plan.agent_id for s in steps))
        _require(row['state'] in ('Requested','Preparing','Ready','Running','Stopping','Released','CleanupFailed')
                 and row['operation_state'] in ('IDLE','STARTED','UNKNOWN'))
        jobs = [alias('job', r.uid) for r in resources if r.kind == 'Job']
        _require(len(jobs) <= 1)
        artifacts = None
        if 'agent_artifact_manifests' in names:
            cursor.execute("""SELECT m.snapshot_id,m.domain_id,m.environment_id,
                q.snapshot_id IS NOT NULL AS quarantined, p.snapshot_id IS NOT NULL AS promoted
                FROM agent_artifact_manifests m
                LEFT JOIN agent_artifact_quarantine q USING (organization_id,snapshot_id)
                LEFT JOIN agent_artifact_promotions p USING (organization_id,snapshot_id)
                WHERE m.organization_id=%s AND m.attempt_id=%s ORDER BY m.snapshot_id LIMIT 101""",
                (org, identifier))
            artifacts = []
            for item in _bounded(cursor):
                _require(item['domain_id'] == plan.domain_id and item['environment_id'] == plan.environment_id)
                artifacts.append(dict(snapshot=alias('snapshot', item['snapshot_id']),
                                      promoted=item['promoted'], quarantined=item['quarantined']))
        cursor.execute("""SELECT operation,state FROM sandbox_runner_cleanup
                          WHERE organization_id=%s AND attempt_id=%s ORDER BY cleanup_id LIMIT 101""",
                       (org, identifier))
        cleanup = []
        for entry in _bounded(cursor):
            _require(entry['operation'] in ('Stop', 'Delete') and entry['state'] in
                     ('STARTED', 'NOT_DISPATCHED', 'UNKNOWN', 'REQUEST_ACCEPTED'))
            cleanup.append(dict(operation=entry['operation'], state=entry['state']))
        attempts.append(dict(attempt=alias('attempt', identifier), agent=alias('agent', plan.agent_id),
                             lifecycle=row['state'], operation=row['operation_state'], revoked=row['revoked'],
                             job=jobs[0] if jobs else None, artifacts=artifacts, cleanup=cleanup))
    return attempts


def export_execution(db, org, user, department, execution):
    secret = secrets.token_bytes(32)

    def alias(kind, value):
        if value is None:
            return None
        return hmac.digest(secret, (kind + '\0' + value).encode(), 'sha256').hex()[:24]

    with _transaction(db, org, user, department) as (cursor, postgres):
        run, steps = execution_scope(cursor, postgres, org, department, execution)
        tables = set()
        if not postgres:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = {r['name'] for r in cursor.fetchall()}
        records = []
        for step in steps:
            task = step['task_run_id']
            item = dict(step=alias('step', step['id']), agent=alias('agent', step['agent_id']),
                        task=alias('task', task), result=_state(step['status']))
            if task and 'workspace_effects' in tables:
                cursor.execute("""SELECT operation_id,push,draft FROM workspace_effects
                    WHERE task_id=? AND execution_id=? AND step_key=?""", (task, execution, step['step_key']))
                effect = cursor.fetchone()
                if effect:
                    item['git'] = dict(operation=alias('git', effect['operation_id']),
                                       push=_state(effect['push']), draft=_state(effect['draft']))
            if task and 'workflow_domain_attempts' in tables:
                cursor.execute("""SELECT b.state,b.domain_id FROM workflow_domain_attempts b
                    JOIN agent_domains d ON d.domain_id=b.domain_id
                    WHERE b.step_run_id=? AND b.execution_id=? AND b.task_id=?
                    AND d.organization_id=? AND d.department_id=? AND d.agent_id=?""",
                    (step['id'], execution, task, org, run['department_id'], step['agent_id']))
                binding = cursor.fetchone()
                if binding:
                    item['domain'] = dict(resource=alias('domain', binding['domain_id']),
                                          state=_state(binding['state']))
            records.append(item)
        runner = None
        if postgres:
            cursor.execute("""SELECT installation_id FROM oidc_installation
                               WHERE organization_id=%s AND epoch=%s FOR SHARE""", (org, db.config.recovery_epoch))
            identity = cursor.fetchone()
            _require(identity)
            runner = _runner(cursor, org, execution, steps, alias, identity['installation_id'])
        package = dict(format='execution-support.v1', execution=alias('execution', execution),
                       workflow=alias('workflow', run['workflow_id']), result=_state(run['status']),
                       steps=records, runner=runner)
        record_export(db, cursor, postgres, org, user, run['department_id'], package, len(records),
                      execution=execution)
        return package
