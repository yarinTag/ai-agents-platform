"""Resolve Direct request ownership and reserve against the shared model ledger."""
from dataclasses import dataclass, replace
import time

from .hosted_budget import reserve_on_connection


@dataclass(frozen=True)
class DirectBudgetContext:
    task_id: str
    agent_id: str
    organization_id: str
    department_id: str | None
    model: str
    provider: str
    credential_version: str
    execution_id: str = ''
    session_id: str | None = None


_LINEAGE = '''WITH RECURSIVE lineage(run_id) AS (
    VALUES (?)
    UNION SELECT t.parent_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
        WHERE t.parent_task_id IS NOT NULL
    UNION SELECT t.root_task_id FROM task_runs t JOIN lineage l ON t.run_id=l.run_id
        WHERE t.root_task_id IS NOT NULL)'''


def _authorize_resumed_budget_turn(conn, context, execution_id):
    # The host checked provider source authority before launching the tool-free worker.
    # Recheck the durable current claim without loading private connector credentials.
    from .workflow_agent_sessions import current_session_binding, current_session_claim
    owner = conn.execute('SELECT * FROM workflow_agent_sessions WHERE task_id=?', (context.task_id,)).fetchone()
    if (not owner or not context.session_id or owner['execution_id'] != execution_id
            or owner['session_id'] != context.session_id or owner['state'] != 'RESUMING'
            or owner['expires_at'] <= int(time.time()) or not current_session_binding(conn, owner)):
        raise ValueError('Direct model workflow has no resumed session authority.')
    claim = current_session_claim(conn, owner)
    if (not claim or claim['kind'] != 'MESSAGE' or not conn.execute('''SELECT 1 FROM workflow_agent_turns
            WHERE task_id=? AND turn=? AND finished_at IS NULL''', (context.task_id, owner['turns'])).fetchone()):
        raise ValueError('Direct model workflow has no active turn receipt.')


def reserve_direct(db, context, amount, pricing):
    """Validate live task/agent and workflow ownership under the reservation lock."""
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        task = conn.execute('''SELECT t.agent_id,t.organization_id,t.status,
            a.organization_id AS agent_org,a.department_id FROM task_runs t
            JOIN agents a ON a.id=t.agent_id WHERE t.run_id=?''', (context.task_id,)).fetchone()
        if (not task or task['status'] != 'running' or task['agent_id'] != context.agent_id
                or task['organization_id'] != context.organization_id or task['agent_org'] != context.organization_id
                or task['department_id'] != context.department_id):
            raise ValueError('Direct model task authority changed.')
        credential = conn.execute('''SELECT version FROM organization_provider_credentials
            WHERE organization_id=? AND provider=?''', (context.organization_id, context.provider)).fetchone()
        if not credential or str(credential['version']) != context.credential_version:
            raise ValueError('Organization model credential changed.')
        invalid = conn.execute(_LINEAGE + ''' SELECT 1 FROM lineage l
            LEFT JOIN task_runs t ON t.run_id=l.run_id
            WHERE t.run_id IS NULL OR t.organization_id IS NULL OR t.organization_id<>? LIMIT 1''',
            (context.task_id, context.organization_id)).fetchone()
        if invalid:
            raise ValueError('Direct model task lineage is invalid.')
        origins = conn.execute(_LINEAGE + ''' SELECT e.id,e.status,e.department_id,
            w.organization_id,w.department_id AS workflow_department,s.status AS step_status,
            s.agent_id AS step_agent,t.agent_id AS task_agent FROM lineage l
            JOIN task_runs t ON t.run_id=l.run_id
            JOIN workflow_step_runs s ON s.task_run_id=l.run_id
            JOIN workflow_executions e ON e.id=s.execution_id JOIN workflows w ON w.id=e.workflow_id''',
            (context.task_id,)).fetchall()
        if len(origins) > 1:
            raise ValueError('Direct model task has ambiguous workflow ownership.')
        if origins:
            origin = origins[0]
            if (origin['status'] not in ('RUNNING', 'WAITING_INPUT') or origin['organization_id'] != context.organization_id
                    or origin['department_id'] != origin['workflow_department']
                    or origin['step_agent'] != origin['task_agent'] or origin['step_status'] != origin['status']
                    or (context.department_id is not None and context.department_id != origin['department_id'])):
                raise ValueError('Direct model workflow authority changed.')
            if origin['status'] == 'WAITING_INPUT':
                _authorize_resumed_budget_turn(conn, context, origin['id'])
            context = replace(context, department_id=origin['department_id'], execution_id=origin['id'])
        elif context.task_id.startswith(('wf_task_', 'pg_task_')):
            raise ValueError('Direct model workflow ownership is missing.')
        else:
            context = replace(context, execution_id='direct_personal:' + context.task_id)
        if context.department_id is None:
            return None
        if amount is None:
            raise ValueError('Configure input and output model prices to enforce the department budget.')
        if conn.execute('''SELECT 1 FROM hosted_model_requests WHERE task_id=?
            AND state IN ('RESERVED','UNKNOWN') LIMIT 1''', (context.task_id,)).fetchone():
            raise ValueError('A previous model request has an unresolved charge.')
        return reserve_on_connection(conn, context, amount, pricing)
