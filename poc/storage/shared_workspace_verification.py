"""Durable verification reservations and exact-generation receipt queries."""
from .shared_workspace import _LIVE


class WorkspaceVerifications:
    def __init__(self, db):
        self.db = db

    def reserve(self, row, step_key, attempt, agent_id):
        with self.db._get_connection() as conn:
            cursor = conn.execute(f"""
                INSERT INTO shared_workspace_verifications
                    (execution_id, generation, base_commit, frozen_digest, step_key, attempt, state)
                SELECT execution_id, generation, base_commit, frozen_digest, ?, ?, 'PENDING'
                FROM shared_run_workspaces
                WHERE execution_id = ? AND organization_id = ? AND host_id = ?
                  AND generation = ? AND frozen_digest = ?
                  AND state = 'READY' AND writer_attempt IS NULL AND {_LIVE}
                  AND EXISTS (
                      SELECT 1 FROM workflow_step_runs s JOIN task_runs t ON t.run_id = s.task_run_id
                      WHERE s.execution_id = shared_run_workspaces.execution_id
                        AND s.step_key = ? AND s.task_run_id = ? AND s.agent_id = ?
                        AND s.agent_id = t.agent_id AND t.organization_id = shared_run_workspaces.organization_id
                        AND s.status = 'RUNNING' AND LOWER(t.status) = 'running'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM shared_workspace_verifications v
                      WHERE v.execution_id = shared_run_workspaces.execution_id AND v.state = 'PENDING'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM shared_workspace_publications p
                      WHERE p.execution_id = shared_run_workspaces.execution_id
                  )
                ON CONFLICT (execution_id, attempt) DO NOTHING
            """, (step_key, attempt, row['execution_id'], row['organization_id'], row['host_id'],
                  row['generation'], row['frozen_digest'], step_key, attempt, agent_id))
            if cursor.rowcount != 1:
                raise ValueError('Shared verification attempt or revision is no longer admissible.')
            return cursor.lastrowid

    def conclude(self, row, receipt_id, exit_code, log_excerpt=None):
        state = 'ABORTED' if exit_code is None else ('PASSED' if exit_code == 0 else 'FAILED')
        with self.db._get_connection() as conn:
            cursor = conn.execute(f"""
                UPDATE shared_workspace_verifications
                SET state = ?, exit_code = ?, log_excerpt = ?
                WHERE id = ? AND execution_id = ? AND generation = ? AND frozen_digest = ?
                  AND state = 'PENDING' AND EXISTS (
                      SELECT 1 FROM shared_run_workspaces
                      WHERE execution_id = ? AND organization_id = ? AND host_id = ?
                      AND (? = 'ABORTED' OR (state = 'READY' AND generation = ? AND
                          frozen_digest = ? AND writer_attempt IS NULL AND {_LIVE} AND EXISTS (
                              SELECT 1 FROM workflow_step_runs s JOIN task_runs t ON t.run_id = s.task_run_id
                              WHERE s.execution_id = shared_run_workspaces.execution_id
                                AND s.step_key = shared_workspace_verifications.step_key
                                AND s.task_run_id = shared_workspace_verifications.attempt
                                AND s.status = 'RUNNING' AND s.agent_id = t.agent_id
                                AND t.organization_id = shared_run_workspaces.organization_id
                                AND LOWER(t.status) IN ('running', 'completed', 'failed')
                          )))
                  )
            """, (state, exit_code, log_excerpt, receipt_id, row['execution_id'], row['generation'],
                  row['frozen_digest'], row['execution_id'], row['organization_id'], row['host_id'],
                  state, row['generation'], row['frozen_digest']))
            if cursor.rowcount != 1:
                raise ValueError('Shared verification receipt cannot be settled against this revision.')

    def pending(self, row):
        with self.db._get_connection() as conn:
            return [dict(receipt) for receipt in conn.execute("""
                SELECT v.* FROM shared_workspace_verifications v JOIN shared_run_workspaces w
                ON w.execution_id = v.execution_id
                WHERE w.execution_id = ? AND w.organization_id = ? AND w.host_id = ?
                  AND v.state = 'PENDING'
            """, (row['execution_id'], row['organization_id'], row['host_id']))]

    def require_passed(self, row, required_steps):
        if not required_steps or row['state'] != 'READY' or not row['frozen_digest']:
            raise ValueError('Shared publication requires an active frozen revision and required checks.')
        with self.db._get_connection() as conn:
            receipts = conn.execute(f"""
                SELECT v.* FROM shared_workspace_verifications v JOIN shared_run_workspaces
                ON shared_run_workspaces.execution_id = v.execution_id
                WHERE v.execution_id = ? AND organization_id = ? AND host_id = ?
                  AND shared_run_workspaces.state = 'READY'
                  AND shared_run_workspaces.writer_attempt IS NULL AND {_LIVE}
                  AND v.generation = shared_run_workspaces.generation AND v.generation = ?
                  AND v.frozen_digest = shared_run_workspaces.frozen_digest AND v.frozen_digest = ?
                  AND v.base_commit = shared_run_workspaces.base_commit
                ORDER BY v.id
            """, (row['execution_id'], row['organization_id'], row['host_id'],
                  row['generation'], row['frozen_digest'])).fetchall()
        latest = {receipt['step_key']: receipt for receipt in receipts}
        if any(key not in latest or latest[key]['state'] != 'PASSED' for key in required_steps):
            raise ValueError('Shared publication is missing passed checks for the exact frozen revision.')
        return [dict(latest[key]) for key in sorted(required_steps)]
