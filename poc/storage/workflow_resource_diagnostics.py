"""Operator diagnostics and clean-terminal retirement for SQLite resource locks."""
import json
import time
import uuid
from datetime import datetime

from .workflow_interruption import RecoveryDenied, _snapshot as _interruption_snapshot
from .workflow_resource_locks import _release_terminal
from .workflow_resource_recovery import TASK_CLEANUP_CONFIRMED

_OWNED_CTE = """WITH RECURSIVE owned(run_id) AS (
    SELECT task_run_id FROM workflow_step_runs WHERE execution_id=? AND task_run_id IS NOT NULL
    UNION SELECT t.run_id FROM task_runs t JOIN owned o ON t.parent_task_id=o.run_id OR t.root_task_id=o.run_id
) """
_TERMINAL_EXEC = ('COMPLETED', 'FAILED', 'CANCELLED')
_UNRELEASED_WS_PRED = (
    "COALESCE(json_extract(CASE WHEN json_valid(workspace_json) "
    "THEN workspace_json ELSE '{}' END,'$.state'),'') <> 'RELEASED'"
)
_LIST_LIMIT = 100


def _rows(conn, sql, *args):
    return [dict(row) for row in conn.execute(sql, args)]


def _parse_workspace_state(raw):
    try:
        parsed = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return 'INVALID'
    return parsed.get('state') if isinstance(parsed, dict) else 'INVALID'


def _can_prepare_interruption(conn, execution_id):
    try:
        _interruption_snapshot(conn, execution_id)
        return True
    except RecoveryDenied:
        return False


def _inspect_lock_row(conn, lock, now):
    execution_id = lock['execution_id']
    exec_row = conn.execute(
        """SELECT x.id, x.workflow_id, x.status, x.trigger_type, x.started_at, x.completed_at,
                  x.error_message, x.department_id, w.name AS workflow_name, w.revision AS workflow_revision
           FROM workflow_executions x
           LEFT JOIN workflows w ON w.id = x.workflow_id
           WHERE x.id = ?""",
        (execution_id,),
    ).fetchone()
    exec_info = dict(exec_row) if exec_row else {
        'id': execution_id, 'workflow_id': None, 'status': 'MISSING', 'trigger_type': None,
        'started_at': None, 'completed_at': None, 'error_message': None,
        'department_id': lock['department_id'], 'workflow_name': None, 'workflow_revision': None,
    }
    queued_count = int(conn.execute(
        """SELECT COUNT(*) AS cnt
           FROM workflow_webhook_dispatches d
           JOIN workflow_executions x ON x.id = d.execution_id AND x.status = 'QUEUED'
           WHERE d.organization_id = ? AND d.department_id = ? AND d.resource_key = ?""",
        (lock['organization_id'], lock['department_id'], lock['resource_key']),
    ).fetchone()['cnt'])
    queued = _rows(
        conn,
        """SELECT d.execution_id, d.workflow_id, d.workflow_revision, d.ready_at, d.next_offer_at
           FROM workflow_webhook_dispatches d
           JOIN workflow_executions x ON x.id = d.execution_id AND x.status = 'QUEUED'
           WHERE d.organization_id = ? AND d.department_id = ? AND d.resource_key = ?
           ORDER BY d.ready_at, d.execution_id LIMIT 20""",
        lock['organization_id'], lock['department_id'], lock['resource_key'],
    )
    active_steps = _rows(
        conn,
        """SELECT id, step_key, status FROM workflow_step_runs
           WHERE execution_id = ? AND status NOT IN ('COMPLETED','FAILED','CANCELLED','SKIPPED')
           ORDER BY id LIMIT 20""",
        execution_id,
    )
    unconfirmed_tasks = _rows(
        conn,
        _OWNED_CTE + """SELECT o.run_id, COALESCE(t.status, 'missing') AS status
           FROM owned o LEFT JOIN task_runs t ON t.run_id = o.run_id
           WHERE t.run_id IS NULL OR LOWER(t.status) NOT IN ('completed','failed','cancelled')
              OR NOT """ + TASK_CLEANUP_CONFIRMED + " ORDER BY o.run_id LIMIT 20",
        execution_id,
    )
    workspaces = _rows(
        conn,
        'SELECT task_id, workspace_json FROM workflow_repo_workspaces '
        f'WHERE execution_id = ? AND {_UNRELEASED_WS_PRED} ORDER BY task_id LIMIT 20',
        execution_id,
    )
    unreleased_workspaces = [
        {'task_id': row['task_id'], 'state': _parse_workspace_state(row['workspace_json'])}
        for row in workspaces
    ]
    active_tool_calls = _rows(
        conn,
        _OWNED_CTE + """SELECT id, tool_id, status FROM mcp_tool_calls
           WHERE (task_id IN owned OR run_id IN owned OR run_id = ? OR task_id = ?)
             AND (status NOT IN ('COMPLETED','FAILED') OR completed_at IS NULL)
           ORDER BY id LIMIT 20""",
        execution_id, execution_id, execution_id,
    )
    open_approvals = _rows(
        conn,
        'SELECT id, status FROM workflow_approvals WHERE execution_id = ? ORDER BY id LIMIT 10',
        execution_id,
    ) + _rows(
        conn,
        "SELECT id, status FROM workflow_dag_approvals WHERE execution_id = ? AND status <> 'CLAIMED' ORDER BY id LIMIT 10",
        execution_id,
    )
    open_sessions = _rows(
        conn,
        """SELECT id, state FROM workflow_agent_sessions
           WHERE execution_id = ? AND state NOT IN ('CLOSED','REVOKED','EXPIRED')
           ORDER BY id LIMIT 10""",
        execution_id,
    )
    unknown_billing = _rows(
        conn,
        _OWNED_CTE + """SELECT id, model, state, reserved_micros FROM hosted_model_requests
           WHERE (execution_id = ? OR task_id IN owned) AND state IN ('RESERVED','UNKNOWN')
           ORDER BY id LIMIT 20""",
        execution_id, execution_id,
    )

    status = exec_info['status']
    pre_until = lock['pre_dispatch_until']
    paused_clean = bool(lock['paused_clean'])
    can_retire_clean_terminal = (
        status in _TERMINAL_EXEC and paused_clean
        and not active_steps and not unconfirmed_tasks and not unreleased_workspaces
    )
    if status in _TERMINAL_EXEC:
        ownership_state = 'terminal_ready_to_retire' if can_retire_clean_terminal else 'terminal_awaiting_cleanup'
    elif pre_until is not None and pre_until <= now:
        ownership_state = 'pre_dispatch_expired'
    elif pre_until is not None:
        ownership_state = 'pre_dispatch'
    elif paused_clean and status == 'WAITING_APPROVAL':
        ownership_state = 'paused_clean'
    elif pre_until is None and not paused_clean and status in ('RUNNING', 'CANCELLING') and not exec_info['completed_at']:
        ownership_state = 'active_interruption_candidate'
    else:
        ownership_state = 'active'

    can_prepare_recovery = (
        ownership_state == 'active_interruption_candidate'
        and _can_prepare_interruption(conn, execution_id)
    )

    missing_evidence = []
    if active_steps:
        missing_evidence.append('active_step_run')
    if unconfirmed_tasks:
        missing_evidence.append('unconfirmed_task_cleanup')
    if unreleased_workspaces:
        missing_evidence.append('unreleased_repo_workspace')
    if active_tool_calls:
        missing_evidence.append('active_tool_call')
    if open_approvals:
        missing_evidence.append('open_approval')
    if open_sessions:
        missing_evidence.append('open_agent_session')
    if ownership_state == 'active_interruption_candidate':
        missing_evidence.append('independent_interruption_receipt_required')
    if unknown_billing:
        missing_evidence.append('unknown_billing_reservation_preserved')

    return {
        'execution_id': execution_id,
        'organization_id': lock['organization_id'],
        'department_id': lock['department_id'],
        'resource_key': lock['resource_key'],
        'workflow_id': exec_info['workflow_id'],
        'workflow_name': exec_info['workflow_name'],
        'workflow_revision': exec_info['workflow_revision'],
        'current_workflow_revision': exec_info['workflow_revision'],
        'execution_status': status,
        'trigger_type': exec_info['trigger_type'],
        'started_at': exec_info['started_at'],
        'completed_at': exec_info['completed_at'],
        'paused_clean': paused_clean,
        'pre_dispatch_until': pre_until,
        'ownership_state': ownership_state,
        'queued_webhooks': queued,
        'queued_webhook_count': queued_count,
        'blockers': {
            'active_steps': active_steps,
            'unconfirmed_tasks': unconfirmed_tasks,
            'unreleased_workspaces': unreleased_workspaces,
            'active_tool_calls': active_tool_calls,
            'open_approvals': open_approvals,
            'open_sessions': open_sessions,
            'unknown_billing_reservations': unknown_billing,
        },
        'missing_evidence': missing_evidence,
        'can_retire_clean_terminal': can_retire_clean_terminal,
        'can_prepare_recovery': can_prepare_recovery,
    }


def list_resource_locks(db, organization_id, department_ids=None, *, now=None):
    """Return (diagnostics, truncated) for scoped resource locks in one read-only transaction."""
    now = time.time() if now is None else now
    where = 'organization_id = ?'
    params = [organization_id]
    if department_ids is not None:
        dept_list = sorted({d for d in department_ids if d})
        if not dept_list:
            return [], False
        placeholders = ','.join('?' for _ in dept_list)
        where += f' AND department_id IN ({placeholders})'
        params.extend(dept_list)
    with db._get_connection() as conn:
        conn.execute('PRAGMA query_only = ON')
        conn.execute('BEGIN')
        try:
            locks = _rows(
                conn,
                f"""SELECT organization_id, department_id, resource_key, execution_id, paused_clean, pre_dispatch_until
                    FROM workflow_resource_locks WHERE {where}
                    ORDER BY department_id, resource_key, execution_id LIMIT {_LIST_LIMIT + 1}""",
                *params,
            )
            truncated = len(locks) > _LIST_LIMIT
            return [_inspect_lock_row(conn, lock, now) for lock in locks[:_LIST_LIMIT]], truncated
        finally:
            conn.rollback()


def get_execution_resource_lock(db, execution_id, *, now=None):
    """Return resource-lock diagnostics for one execution, or None if not held."""
    now = time.time() if now is None else now
    with db._get_connection() as conn:
        conn.execute('PRAGMA query_only = ON')
        conn.execute('BEGIN')
        try:
            row = conn.execute(
                """SELECT organization_id, department_id, resource_key, execution_id, paused_clean, pre_dispatch_until
                   FROM workflow_resource_locks WHERE execution_id = ?""",
                (execution_id,),
            ).fetchone()
            if row is None:
                return None
            return _inspect_lock_row(conn, dict(row), now)
        finally:
            conn.rollback()


def retire_clean_terminal_owner(db, execution_id, actor_id):
    """Atomically release a terminal paused_clean lock once all cleanup receipts exist."""
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        lock = conn.execute(
            'SELECT organization_id, department_id, resource_key, paused_clean FROM workflow_resource_locks WHERE execution_id = ?',
            (execution_id,),
        ).fetchone()
        if lock is None or not lock['paused_clean']:
            return False
        if not _release_terminal(conn, execution_id, require_receipts=True):
            return False
        conn.execute(
            """INSERT INTO audit_logs(id, action, actor, entity_type, entity_id, details, timestamp)
               VALUES (?, 'workflow.resource_lock.retired', ?, 'workflow_execution', ?, ?, ?)""",
            (
                uuid.uuid4().hex,
                actor_id,
                execution_id,
                json.dumps({
                    'organization_id': lock['organization_id'],
                    'department_id': lock['department_id'],
                    'resource_key': lock['resource_key'],
                }, sort_keys=True),
                datetime.now().isoformat(),
            ),
        )
        conn.commit()
        return True
