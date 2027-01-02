"""PostgreSQL pilot queue. Never infer execution success from lease acquisition."""
from contextlib import contextmanager
from datetime import datetime, timezone

from .postgres_identity import load_actor
from .runner_postgres import PostgresRunnerJournal, RunnerConflict
from .runner_submissions import _response, _require, current_input


def _journal(cursor):
    @contextmanager
    def same_transaction():
        yield cursor.connection
    return PostgresRunnerJournal(same_transaction)


def claim_next(store, *, installation, lease_seconds=30):
    """Trusted controller only. Return a private owner record, never an HTTP projection."""
    org = store.config.organization_id
    with store.transaction(org) as cursor:
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
        from .runner_reviews import expire_reviews
        expire_reviews(cursor,store)
        cursor.execute("""SELECT a.attempt_id,a.revision FROM sandbox_runner_attempts a
            JOIN sandbox_runner_queue q USING (organization_id,attempt_id,execution_id)
            WHERE a.organization_id=%s AND a.installation_id=%s AND a.recovery_epoch=%s
            AND a.submission_task_id=q.task_id AND a.state='Requested' AND NOT a.revoked
            AND a.operation_state='IDLE' AND a.lease_until<=EXTRACT(EPOCH FROM clock_timestamp())
            AND a.deadline_at>EXTRACT(EPOCH FROM clock_timestamp())
            ORDER BY a.deadline_at,a.attempt_id LIMIT 64 FOR UPDATE OF a SKIP LOCKED""",
            (org, installation, store.config.recovery_epoch))
        journal = _journal(cursor)
        for item in cursor.fetchall():
            try:
                return journal.claim(org, item['attempt_id'], item['revision'], lease_seconds)
            except (PermissionError, RunnerConflict):
                # Revalidate on a later poll. A stale grant must not block unrelated work.
                continue
        return None


def read_claimed_input(store, *, attempt_id, token, owner_epoch):
    org = store.config.organization_id
    with store.transaction(org) as cursor:
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
        journal = _journal(cursor)
        row, installation = journal.locked_attempt(cursor, org, attempt_id)
        _require(row.get('submission_task_id') and row['recovery_epoch'] == store.config.recovery_epoch)
        journal.check_owner(cursor, row, installation, token, owner_epoch)
        return current_input(cursor, row)


def operation(store, actor, identifier, *, task, cancel=False):
    """Resolve only the original submitter's own pilot work, under current authority."""
    org = actor.organization_id
    with store.transaction(org) as cursor:
        cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
        current = load_actor(cursor, org, actor.user_id, selected_department=actor.selected_department)
        cursor.execute("""SELECT * FROM sandbox_runner_submissions WHERE organization_id=%s
            AND execution_id=%s AND initiator_id=%s AND recovery_epoch=%s FOR UPDATE""",
            (org, identifier, actor.user_id, store.config.recovery_epoch))
        submission = cursor.fetchone()
        _require(submission and (submission['kind'] == 'task') == task)
        current.require(submission['department_id'], 2 if cancel else 1)
        result = _response(cursor, submission)
        if not cancel or result['status'] in ('CANCELLED','CANCELLING'):
            return result
        _require(result['status'] in ('QUEUED','RUNNING','WAITING_APPROVAL'))
        _cancel(cursor, store, submission)
        return _response(cursor, submission)


def _cancel(cursor, store, item):
    org, execution = item['organization_id'], item['execution_id']
    now = datetime.now(timezone.utc).isoformat()
    cursor.execute("""SELECT q.*,t.status FROM sandbox_runner_queue q JOIN task_runs t
        ON q.organization_id=t.organization_id AND q.task_id=t.run_id
        WHERE q.organization_id=%s AND q.execution_id=%s ORDER BY q.task_id FOR UPDATE""", (org, execution))
    rows = cursor.fetchall()
    _require(rows)
    outstanding = False
    journal = _journal(cursor)
    for task in rows:
        if task['status'] in ('COMPLETED','FAILED','CANCELLED'):
            continue
        attempt = task['attempt_id']
        undispatched = not attempt
        if attempt:
            row, _ = journal.locked_attempt(cursor, org, attempt)
            _require(row['submission_task_id'] == task['task_id'] and row['execution_id'] == execution)
            cursor.execute("""SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s
                            AND attempt_id=%s LIMIT 1""", (org,attempt))
            undispatched = (row['state'] == 'Requested' and row['operation_state'] == 'IDLE'
                            and not row['owner_epoch'] and row['resources_json'] == '[]' and not cursor.fetchone())
            if not row['revoked']:
                journal.revoke(org, attempt)
        if undispatched:
            cursor.execute("""UPDATE hosted_model_requests SET state='SETTLED',charged_micros=0
                WHERE organization_id=%s AND id=%s AND task_id=%s AND execution_id=%s AND state='RESERVED'""",
                (org,task['budget_id'],task['task_id'],execution))
            _require(cursor.rowcount == 1)
        else:
            outstanding = True
        state = 'CANCELLED' if undispatched else 'CANCELLING'
        ended = now if undispatched else None
        cursor.execute("""UPDATE task_runs SET status=%s,ended_at=%s
            WHERE organization_id=%s AND run_id=%s""", (state,ended,org,task['task_id']))
        if item['workflow_id']:
            cursor.execute("""UPDATE workflow_step_runs SET status=%s,completed_at=%s WHERE organization_id=%s
                AND execution_id=%s AND task_run_id=%s""", (state,ended,org,execution,task['task_id']))
            _require(cursor.rowcount == 1)
    if item['workflow_id']:
        cursor.execute("""UPDATE sandbox_runner_reviews SET state='CANCELLED'
            WHERE organization_id=%s AND execution_id=%s AND state='WAITING_APPROVAL'""",(org,execution))
        cursor.execute("""UPDATE workflow_step_runs SET status='CANCELLED',completed_at=%s
            WHERE organization_id=%s AND execution_id=%s AND task_run_id IS NULL
            AND status IN ('PENDING','WAITING_APPROVAL')""",(now,org,execution))
        cursor.execute("""UPDATE workflow_executions SET status=%s,completed_at=%s
            WHERE organization_id=%s AND id=%s""",
            ('CANCELLING' if outstanding else 'CANCELLED',None if outstanding else now,org,execution))
    store._insert_audit(cursor,org,'runner.cancel',item['initiator_id'],
                        'execution' if item['workflow_id'] else 'task',execution,
                        {'department_id':item['department_id'],'pending':outstanding})
