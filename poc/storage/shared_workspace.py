"""Opt-in SQLite ownership and compare-and-set transitions for run workspaces."""
from .shared_workspace_docker import SCHEMA_COLUMNS as DOCKER_COLUMNS, install_docker_journal
from .shared_workflow_runs import SCHEMA_COLUMNS as RUN_COLUMNS, install_shared_run_admissions

_SCHEMA_COLUMNS = {
    'shared_workspace_docker': DOCKER_COLUMNS,
    'shared_workflow_runs': RUN_COLUMNS,
    'shared_workspace_writer_attempts': 'execution_id attempt generation',
    'shared_run_workspaces': (
        'execution_id organization_id department_id workflow_id workflow_revision connector_id repository '
        'requested_ref host_id local_root editor_step editor_agent_id state base_commit base_branch generation writer_attempt '
        'frozen_digest frozen_files frozen_bytes updated_at'
    ),
    'shared_workspace_verifications': (
        'id execution_id generation base_commit frozen_digest step_key attempt state exit_code log_excerpt'
    ),
    'shared_workspace_publications': (
        'execution_id organization_id generation frozen_digest base_commit base_branch connector_id repository '
        'step_key publisher_agent_id publisher_task_id branch commit_oid tree_oid changed_files state pull_request_number '
        'pull_request_url updated_at'
    ),
}


def require_shared_workspace_schema(conn):
    """Read-only layout check for the opt-in feature."""
    for table, columns in _SCHEMA_COLUMNS.items():
        info = conn.execute(f'PRAGMA table_info({table})').fetchall()
        if [row[1] for row in info] != columns.split():
            raise ValueError('Install the shared workspace schema explicitly before enabling execution.')


def install_shared_workspace_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_run_workspaces (
            execution_id TEXT PRIMARY KEY,
            organization_id TEXT NOT NULL,
            department_id TEXT NOT NULL,
            workflow_id TEXT NOT NULL,
            workflow_revision INTEGER NOT NULL,
            connector_id TEXT NOT NULL,
            repository TEXT NOT NULL,
            requested_ref TEXT,
            host_id TEXT NOT NULL,
            local_root TEXT NOT NULL,
            editor_step TEXT NOT NULL,
            editor_agent_id TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('PROVISIONING', 'READY', 'FENCED', 'RELEASED')),
            base_commit TEXT,
            base_branch TEXT,
            generation INTEGER NOT NULL DEFAULT 0,
            writer_attempt TEXT,
            frozen_digest TEXT,
            frozen_files INTEGER,
            frozen_bytes INTEGER,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (state <> 'READY' OR (base_commit IS NOT NULL AND base_branch IS NOT NULL)),
            CHECK (writer_attempt IS NULL OR state IN ('READY', 'FENCED'))
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_workspace_writer_attempts (
            execution_id TEXT NOT NULL REFERENCES shared_run_workspaces(execution_id),
            attempt TEXT NOT NULL,
            generation INTEGER NOT NULL,
            PRIMARY KEY (execution_id, attempt),
            UNIQUE (execution_id, generation)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_workspace_verifications (
            id INTEGER PRIMARY KEY,
            execution_id TEXT NOT NULL REFERENCES shared_run_workspaces(execution_id),
            generation INTEGER NOT NULL,
            base_commit TEXT NOT NULL,
            frozen_digest TEXT NOT NULL,
            step_key TEXT NOT NULL,
            attempt TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('PENDING', 'PASSED', 'FAILED', 'ABORTED')),
            exit_code INTEGER,
            log_excerpt TEXT,
            UNIQUE (execution_id, attempt),
            CHECK ((state IN ('PASSED', 'FAILED')) = (exit_code IS NOT NULL)),
            CHECK (state <> 'PASSED' OR exit_code = 0),
            CHECK (state <> 'FAILED' OR exit_code <> 0)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shared_workspace_publications (
            execution_id TEXT PRIMARY KEY REFERENCES shared_run_workspaces(execution_id),
            organization_id TEXT NOT NULL,
            generation INTEGER NOT NULL,
            frozen_digest TEXT NOT NULL,
            base_commit TEXT NOT NULL,
            base_branch TEXT NOT NULL,
            connector_id TEXT NOT NULL,
            repository TEXT NOT NULL,
            step_key TEXT NOT NULL,
            publisher_agent_id TEXT NOT NULL,
            publisher_task_id TEXT NOT NULL,
            branch TEXT NOT NULL,
            commit_oid TEXT NOT NULL,
            tree_oid TEXT NOT NULL,
            changed_files INTEGER NOT NULL CHECK (changed_files > 0),
            state TEXT NOT NULL CHECK (state IN (
                'PREPARED', 'PUSH_IN_FLIGHT', 'PUSH_CONFIRMED', 'PR_IN_FLIGHT', 'PR_CONFIRMED'
            )),
            pull_request_number INTEGER,
            pull_request_url TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK ((state = 'PR_CONFIRMED') = (pull_request_number IS NOT NULL)),
            CHECK ((state = 'PR_CONFIRMED') = (pull_request_url IS NOT NULL))
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_shared_verification_step_generation
        ON shared_workspace_verifications(execution_id, generation, step_key, id)
    """)
    install_docker_journal(conn)
    install_shared_run_admissions(conn)
    require_shared_workspace_schema(conn)


_LIVE = """EXISTS (
    SELECT 1 FROM workflow_executions e JOIN workflows w ON w.id = e.workflow_id
    WHERE e.id = shared_run_workspaces.execution_id
      AND e.workflow_id = shared_run_workspaces.workflow_id
      AND e.trigger_type <> 'PLAYGROUND' AND e.status = 'RUNNING'
      AND e.department_id = shared_run_workspaces.department_id
      AND w.organization_id = shared_run_workspaces.organization_id
      AND w.department_id = shared_run_workspaces.department_id
      AND w.revision = shared_run_workspaces.workflow_revision
)"""

_LIVE_EDITOR = """EXISTS (
    SELECT 1 FROM workflow_step_runs s JOIN task_runs t ON t.run_id = s.task_run_id
    WHERE s.execution_id = shared_run_workspaces.execution_id
      AND s.step_key = shared_run_workspaces.editor_step AND s.task_run_id = ?
      AND s.agent_id = shared_run_workspaces.editor_agent_id
      AND s.agent_id = t.agent_id AND t.organization_id = shared_run_workspaces.organization_id
      AND s.status = 'RUNNING' AND LOWER(t.status) = 'running'
)"""


class SharedWorkspaceStore:
    def __init__(self, db):
        self.db = db

    def reserve(self, identity):
        with self.db._get_connection() as conn:
            conn.execute("""
                INSERT INTO shared_run_workspaces (
                    execution_id, organization_id, department_id, workflow_id, workflow_revision,
                    connector_id, repository, requested_ref, host_id, local_root, editor_step, editor_agent_id, state
                ) SELECT :execution_id, :organization_id, :department_id, :workflow_id, :workflow_revision,
                         :connector_id, :repository, :requested_ref, :host_id, :local_root, :editor_step, :editor_agent_id,
                         'PROVISIONING'
                FROM workflow_executions e JOIN workflows w ON w.id = e.workflow_id
                WHERE e.id = :execution_id AND e.workflow_id = :workflow_id AND e.status = 'RUNNING'
                  AND e.trigger_type <> 'PLAYGROUND' AND e.department_id = :department_id
                  AND w.organization_id = :organization_id AND w.department_id = :department_id
                  AND w.revision = :workflow_revision
                ON CONFLICT (execution_id) DO NOTHING
            """, identity)
            row = conn.execute('SELECT * FROM shared_run_workspaces WHERE execution_id = ?',
                               (identity['execution_id'],)).fetchone()
            if not row or any(row[name] != value for name, value in identity.items()):
                raise ValueError('Shared workspace ownership does not match a running execution.')
            return dict(row)

    def get(self, execution_id, organization_id):
        with self.db._get_connection() as conn:
            row = conn.execute('SELECT * FROM shared_run_workspaces WHERE execution_id = ? AND organization_id = ?',
                               (execution_id, organization_id)).fetchone()
            return dict(row) if row else None

    def _change(self, row, update, guard, values=(), guard_values=()):
        with self.db._get_connection() as conn:
            self._change_on_connection(conn, row, update, guard, values, guard_values)

    @staticmethod
    def _change_on_connection(conn, row, update, guard, values, guard_values):
        cursor = conn.execute(
            f"""UPDATE shared_run_workspaces SET {update}, updated_at = CURRENT_TIMESTAMP
                WHERE execution_id = ? AND organization_id = ? AND host_id = ? AND local_root = ?
                AND generation = ? AND {guard}""",
            (*values, row['execution_id'], row['organization_id'], row['host_id'],
             row['local_root'], row['generation'], *guard_values),
        )
        if cursor.rowcount != 1:
            raise ValueError('Shared workspace state or execution ownership changed.')

    def ready(self, row, commit, branch):
        self._change(row, "state = 'READY', base_commit = ?, base_branch = ?",
                     f"state = 'PROVISIONING' AND {_LIVE}", (commit, branch))

    def claim_writer(self, row, attempt):
        generation = row['generation'] + 1
        with self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            self._change_on_connection(conn, row, """writer_attempt = ?, generation = generation + 1,
                             frozen_digest = NULL, frozen_files = NULL, frozen_bytes = NULL""",
                     f"""state = 'READY' AND writer_attempt IS NULL AND {_LIVE} AND {_LIVE_EDITOR}
                         AND NOT EXISTS (
                             SELECT 1 FROM shared_workspace_verifications v
                             WHERE v.execution_id = shared_run_workspaces.execution_id AND v.state = 'PENDING'
                         ) AND NOT EXISTS (
                             SELECT 1 FROM shared_workspace_publications p
                             WHERE p.execution_id = shared_run_workspaces.execution_id
                         )""",
                     (attempt,), (attempt,))
            inserted = conn.execute("""
                INSERT INTO shared_workspace_writer_attempts (execution_id, attempt, generation)
                VALUES (?, ?, ?) ON CONFLICT (execution_id, attempt) DO NOTHING
            """, (row['execution_id'], attempt, generation))
            if inserted.rowcount != 1:
                raise ValueError('Shared writer attempt was already claimed.')
        return generation

    def fence(self, row):
        self._change(row, "state = 'FENCED'", "state IN ('PROVISIONING', 'READY', 'FENCED')")

    def settle_writer(self, row):
        self._change(row, 'writer_attempt = NULL',
                     "state IN ('READY', 'FENCED') AND writer_attempt IS NOT NULL")

    def freeze_writer(self, row, tree):
        self._change(row, """writer_attempt = NULL, frozen_digest = ?, frozen_files = ?,
                             frozen_bytes = ?""",
                     f"state = 'READY' AND writer_attempt = ? AND base_commit = ? AND {_LIVE}",
                     (tree.digest, tree.files, tree.size), (row['writer_attempt'], tree.base_commit))

    def released(self, row):
        self._change(row, "state = 'RELEASED'", "state = 'FENCED' AND writer_attempt IS NULL")
