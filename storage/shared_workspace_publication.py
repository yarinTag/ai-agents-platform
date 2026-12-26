"""Durable publication intent and remote effect receipts."""
from .shared_workspace import _LIVE


class WorkspacePublication:
    def __init__(self, db):
        self.db = db

    def get(self, execution_id, organization_id):
        with self.db._get_connection() as conn:
            row = conn.execute("""
                SELECT * FROM shared_workspace_publications WHERE execution_id = ? AND organization_id = ?
            """, (execution_id, organization_id)).fetchone()
            return dict(row) if row else None

    def reserve(self, row, *, step_key, publisher_agent_id, publisher_task_id, branch, candidate):
        """Persist the exact candidate before granting permission to dispatch."""
        with self.db._get_connection() as conn:
            cursor = conn.execute(f"""
                INSERT INTO shared_workspace_publications (
                    execution_id, organization_id, generation, frozen_digest, base_commit, base_branch,
                    connector_id, repository, step_key, publisher_agent_id, publisher_task_id, branch, commit_oid, tree_oid,
                    changed_files, state
                ) SELECT execution_id, organization_id, generation, frozen_digest, base_commit, base_branch,
                         connector_id, repository, ?, ?, ?, ?, ?, ?, ?, 'PREPARED'
                  FROM shared_run_workspaces
                  WHERE execution_id = ? AND organization_id = ? AND host_id = ?
                    AND state = 'READY' AND writer_attempt IS NULL AND {_LIVE}
                    AND generation = ? AND frozen_digest = ?
                    AND EXISTS (
                        SELECT 1 FROM workflow_step_runs s JOIN task_runs t ON t.run_id=s.task_run_id
                        WHERE s.execution_id=shared_run_workspaces.execution_id AND s.step_key=?
                          AND s.agent_id=? AND t.run_id=? AND s.status='RUNNING'
                          AND t.agent_id=s.agent_id AND t.organization_id=shared_run_workspaces.organization_id
                          AND LOWER(t.status)='running'
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM shared_workspace_verifications v
                        WHERE v.execution_id = shared_run_workspaces.execution_id AND v.state = 'PENDING'
                    )
                ON CONFLICT (execution_id) DO NOTHING
            """, (step_key, publisher_agent_id, publisher_task_id, branch, candidate.commit, candidate.tree, candidate.changed_files,
                  row['execution_id'], row['organization_id'], row['host_id'], row['generation'],
                  row['frozen_digest'], step_key, publisher_agent_id, publisher_task_id))
            if cursor.rowcount != 1:
                raise ValueError('Shared publication intent already exists or the revision is no longer active.')

    def _advance(self, intent, previous, following, *, live=False, number=None, url=None):
        run_guard = f"""AND EXISTS (
            SELECT 1 FROM shared_run_workspaces
            WHERE execution_id = shared_workspace_publications.execution_id
              AND organization_id = shared_workspace_publications.organization_id
              AND generation = shared_workspace_publications.generation
              AND frozen_digest = shared_workspace_publications.frozen_digest
              AND state = 'READY' AND writer_attempt IS NULL AND {_LIVE}
        ) AND EXISTS (
            SELECT 1 FROM workflow_step_runs s JOIN task_runs t ON t.run_id=s.task_run_id
            WHERE s.execution_id=shared_workspace_publications.execution_id
              AND s.step_key=shared_workspace_publications.step_key
              AND s.agent_id=shared_workspace_publications.publisher_agent_id
              AND t.run_id=shared_workspace_publications.publisher_task_id
              AND t.agent_id=s.agent_id AND t.organization_id=shared_workspace_publications.organization_id
              AND s.status='RUNNING' AND LOWER(t.status)='running'
        )""" if live else ''
        with self.db._get_connection() as conn:
            cursor = conn.execute(f"""
                UPDATE shared_workspace_publications
                SET state = ?, pull_request_number = ?, pull_request_url = ?, updated_at = CURRENT_TIMESTAMP
                WHERE execution_id = ? AND organization_id = ? AND generation = ? AND frozen_digest = ?
                  AND commit_oid = ? AND publisher_task_id = ? AND state = ? {run_guard}
            """, (following, number, url, intent['execution_id'], intent['organization_id'],
                  intent['generation'], intent['frozen_digest'], intent['commit_oid'], intent['publisher_task_id'], previous))
            if cursor.rowcount != 1:
                raise ValueError('Shared publication intent no longer permits this transition.')

    def start_push(self, intent):
        self._advance(intent, 'PREPARED', 'PUSH_IN_FLIGHT', live=True)

    def confirm_push(self, intent, observed_commit):
        if observed_commit != intent['commit_oid']:
            raise ValueError('Remote branch does not match the shared publication commit.')
        self._advance(intent, 'PUSH_IN_FLIGHT', 'PUSH_CONFIRMED')

    def start_pr(self, intent):
        self._advance(intent, 'PUSH_CONFIRMED', 'PR_IN_FLIGHT', live=True)

    def confirm_pr(self, intent, *, number, url):
        if type(number) is not int or number < 1 or url != f'https://github.com/{intent["repository"]}/pull/{number}':
            raise ValueError('Invalid shared publication pull request identity.')
        self._advance(intent, 'PR_IN_FLIGHT', 'PR_CONFIRMED', number=number, url=url)

    def complete_publisher(self, run, execution_id, result):
        """Publish task completion only while the exact confirmed attempt still runs."""
        with self.db._get_connection() as conn:
            cursor = conn.execute(f"""
                UPDATE task_runs SET status='completed', result=?, ended_at=CURRENT_TIMESTAMP
                WHERE run_id=? AND organization_id=? AND agent_id=? AND LOWER(status)='running'
                  AND EXISTS (
                      SELECT 1 FROM shared_workspace_publications p
                      JOIN shared_run_workspaces ON shared_run_workspaces.execution_id=p.execution_id
                      JOIN workflow_step_runs s ON s.execution_id=p.execution_id
                        AND s.step_key=p.step_key AND s.agent_id=p.publisher_agent_id
                        AND s.task_run_id=p.publisher_task_id AND s.status='RUNNING'
                      WHERE p.execution_id=? AND p.organization_id=task_runs.organization_id
                        AND p.publisher_task_id=task_runs.run_id AND p.publisher_agent_id=task_runs.agent_id
                        AND p.state='PR_CONFIRMED' AND shared_run_workspaces.state='READY'
                        AND p.generation=shared_run_workspaces.generation
                        AND p.frozen_digest=shared_run_workspaces.frozen_digest AND {_LIVE}
                  )
            """, (result, run.run_id, run.organization_id, run.agent_id, execution_id))
            if cursor.rowcount != 1:
                raise ValueError('Shared publisher stopped before its task could be marked completed.')
        return self.db.get_task_run(run.run_id)
