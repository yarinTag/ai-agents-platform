"""Revision-bound authority for an independently approved shared publication."""
import json
import time

from integrations.repo_cache import _lock
from storage.dag_approvals import _eligible

from .dag_approval_config import approval_mode


def _manifest(controller, row, publish_key, required_checks):
    receipts = controller.verifications.require_passed(row, required_checks)
    return {
        'publisher': publish_key,
        'generation': row['generation'],
        'digest': row['frozen_digest'],
        'connector_id': row['connector_id'],
        'repository': row['repository'],
        'base_commit': row['base_commit'],
        'base_branch': row['base_branch'],
        'verifications': [receipt['id'] for receipt in receipts],
    }


def checkpoint_manifest(controller, definition, execution_id, organization_id):
    publisher = next(step for step in definition.steps
                     if (step.params.get('shared_workspace') or {}).get('role') == 'publish')
    checks = {step.key for step in definition.steps
              if (step.params.get('shared_workspace') or {}).get('role') == 'verify'}
    path, lock = controller._paths(execution_id, organization_id)
    with _lock(lock):
        row = controller._record(execution_id, organization_id, path)
        return _manifest(controller, row, publisher.key, checks)


def require_claimed_approval(controller, row, approval_step, publish_key, checks):
    manifest = _manifest(controller, row, publish_key, checks)
    with controller.db._get_connection() as conn:
        conn.execute('BEGIN')
        approval = conn.execute("""
            SELECT a.* FROM workflow_dag_approvals a
            JOIN workflow_executions x ON x.id = a.execution_id AND x.status = 'RUNNING'
            JOIN workflows w ON w.id = x.workflow_id AND w.revision = a.workflow_revision
              AND w.organization_id = a.organization_id AND w.department_id = a.department_id
            WHERE a.execution_id = ? AND a.step_key = ? AND a.organization_id = ?
              AND a.department_id = ? AND a.workflow_revision = ?
              AND a.status = 'CLAIMED' AND a.expires_at > ?
        """, (row['execution_id'], approval_step, row['organization_id'], row['department_id'],
              row['workflow_revision'], int(time.time()))).fetchone()
        if not approval or json.loads(approval['checkpoint_json']).get('approved_shared_workspace') != manifest:
            raise ValueError('Shared publication differs from the claimed revision approval.')
        policy = json.loads(approval['policy_json'])
        if approval_mode(policy) != 'INDEPENDENT':
            raise ValueError('Shared publication requires independent approval.')
        votes = conn.execute('SELECT user_id FROM workflow_dag_approval_votes WHERE approval_id = ? AND decision = 1',
                             (approval['id'],)).fetchall()
        if sum(_eligible(conn, approval, policy, vote['user_id']) for vote in votes) < policy['quorum']:
            raise ValueError('Shared publication no longer has an eligible approval quorum.')


def require_resume_host(db, controller, approval_id):
    """Check ownership before consuming an approved continuation."""
    with db._get_connection() as conn:
        row = conn.execute("""
            SELECT execution_id, organization_id, checkpoint_json FROM workflow_dag_approvals WHERE id = ?
        """, (approval_id,)).fetchone()
    if not row or not json.loads(row['checkpoint_json']).get('approved_shared_workspace'):
        return
    if controller is None or controller.db is not db:
        raise ValueError('Shared approval must resume on the owning workspace host.')
    path, lock = controller._paths(row['execution_id'], row['organization_id'])
    with _lock(lock):
        workspace = controller._record(row['execution_id'], row['organization_id'], path)
        manifest = json.loads(row['checkpoint_json'])['approved_shared_workspace']
        if (workspace['state'] != 'READY' or workspace['writer_attempt'] is not None
                or workspace['generation'] != manifest['generation']
                or workspace['frozen_digest'] != manifest['digest']):
            raise ValueError('Shared approval no longer identifies the available frozen revision.')


def close_rejected_workspaces(controller):
    """Release stopped workspaces for rejected or expired shared approvals."""
    with controller.db._get_connection() as conn:
        if not conn.execute("""SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='shared_run_workspaces'""").fetchone():
            return
        rows = conn.execute("""
            SELECT s.execution_id, s.organization_id FROM shared_run_workspaces s
            JOIN workflow_dag_approvals a ON a.execution_id=s.execution_id AND a.organization_id=s.organization_id
            JOIN workflow_executions x ON x.id=s.execution_id
            WHERE s.host_id=? AND s.state='READY' AND s.writer_attempt IS NULL
              AND x.status='FAILED' AND a.status IN ('REJECTED', 'TIMED_OUT')
              AND json_type(a.checkpoint_json, '$.approved_shared_workspace')='object'
            LIMIT 25
        """, (controller.host_id,)).fetchall()
    for row in rows:
        controller.release(row['execution_id'], row['organization_id'], stopped=lambda claim: False)
