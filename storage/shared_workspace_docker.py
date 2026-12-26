"""Durable create-before-start fencing for shared workspace Docker resources."""
import hashlib
import re

_ID = re.compile(r'[0-9a-f]{64}')
_NAME = re.compile(r'(?:repo_sbx_|shared_verify_|sdkworker_|sdkrelay_|sdknet_)[0-9a-f]{24}')
OWNER_LABEL = 'platform.shared-workspace-attempt'

SCHEMA_COLUMNS = 'execution_id generation attempt kind name owner_label state docker_id'


def install_docker_journal(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_workspace_docker (
            execution_id TEXT NOT NULL REFERENCES shared_run_workspaces(execution_id),
            generation INTEGER NOT NULL,
            attempt TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('container', 'network')),
            name TEXT NOT NULL,
            owner_label TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('CREATING', 'CREATED', 'REMOVED')),
            docker_id TEXT,
            PRIMARY KEY (execution_id, generation, attempt, name),
            CHECK ((state = 'CREATING') = (docker_id IS NULL))
        )
    """)


class WorkspaceDockerJournal:
    def __init__(self, db, claim):
        self.db = db
        self.execution_id = claim.execution_id
        self.organization_id = claim.organization_id
        self.generation = claim.generation
        self.attempt = claim.attempt
        self.receipt_id = getattr(claim, 'receipt_id', None)
        data = '\0'.join((self.organization_id, self.execution_id, str(self.generation), self.attempt))
        self.owner_label = hashlib.sha256(data.encode()).hexdigest()

    def plan(self, kind, name):
        if kind not in ('container', 'network') or not _NAME.fullmatch(name):
            raise ValueError('Invalid shared Docker resource identity.')
        with self.db._get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO shared_workspace_docker
                    (execution_id, generation, attempt, kind, name, owner_label, state)
                SELECT w.execution_id, w.generation, ?, ?, ?, ?, 'CREATING'
                FROM shared_run_workspaces w
                JOIN workflow_executions x ON x.id=w.execution_id AND x.status='RUNNING'
                WHERE w.execution_id=? AND w.organization_id=? AND w.generation=? AND w.state='READY'
                  AND ((? IS NULL AND w.writer_attempt=?) OR
                    (? IS NOT NULL AND w.writer_attempt IS NULL AND EXISTS (
                        SELECT 1 FROM shared_workspace_verifications v
                        WHERE v.id=? AND v.execution_id=w.execution_id AND v.generation=w.generation
                          AND v.attempt=? AND v.frozen_digest=w.frozen_digest AND v.state='PENDING'
                    )))
                ON CONFLICT (execution_id, generation, attempt, name) DO NOTHING
            """, (self.attempt, kind, name, self.owner_label, self.execution_id, self.organization_id,
                  self.generation, self.receipt_id, self.attempt, self.receipt_id,
                  self.receipt_id, self.attempt))
            if cursor.rowcount != 1:
                raise ValueError('Shared Docker creation has no current unclaimed attempt.')
        return ['--label', f'{OWNER_LABEL}={self.owner_label}']

    def created(self, name, docker_id):
        if not _ID.fullmatch(docker_id):
            raise ValueError('Docker did not return its exact shared resource identity.')
        self._change(name, 'CREATING', 'CREATED', docker_id)

    def removed(self, name, docker_id):
        if not _ID.fullmatch(docker_id):
            raise ValueError('Invalid shared Docker removal identity.')
        self._change(name, 'CREATED', 'REMOVED', docker_id)

    def _change(self, name, previous, following, docker_id):
        with self.db._get_connection() as conn:
            cursor = conn.execute("""
                UPDATE shared_workspace_docker SET state=?, docker_id=?
                WHERE execution_id=? AND generation=? AND attempt=? AND name=?
                  AND owner_label=? AND state=? AND (docker_id IS NULL OR docker_id=?)
            """, (following, docker_id, self.execution_id, self.generation, self.attempt,
                  name, self.owner_label, previous, docker_id))
            if cursor.rowcount != 1:
                raise ValueError('Shared Docker resource changed before evidence was recorded.')

    def pending(self):
        with self.db._get_connection() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT * FROM shared_workspace_docker
                WHERE execution_id=? AND generation=? AND attempt=? AND owner_label=? AND state<>'REMOVED'
                ORDER BY kind, name
            """, (self.execution_id, self.generation, self.attempt, self.owner_label))]
