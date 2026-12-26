"""Immutable run revisions and at-most-once judge dispatch claims."""
import json
import time
from uuid import uuid4

RUN_TIMEOUT_SECONDS = 180


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_evaluation_run_revisions (
        execution_id TEXT PRIMARY KEY REFERENCES workflow_executions(id) ON DELETE CASCADE,
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        department_id TEXT NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
        workflow_revision INTEGER NOT NULL, rubric_sha256 TEXT NOT NULL
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_eval_run_revision
        ON workflow_evaluation_run_revisions(workflow_id,workflow_revision,execution_id)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_online_evaluations (
        id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        execution_id TEXT NOT NULL REFERENCES workflow_evaluation_run_revisions(execution_id) ON DELETE CASCADE,
        workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
        department_id TEXT NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
        workflow_revision INTEGER NOT NULL, rubric_sha256 TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, requested_by TEXT NOT NULL,
        created_at INTEGER NOT NULL, finished_at INTEGER,
        state TEXT NOT NULL CHECK (state IN ('RUNNING','SCORED','FAILED')),
        score REAL CHECK (score BETWEEN 0 AND 100), scores_json TEXT, reason TEXT,
        UNIQUE (execution_id,rubric_sha256,provider,model),
        CHECK ((state='SCORED') = (score IS NOT NULL AND scores_json IS NOT NULL))
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_online_evaluations
        ON workflow_online_evaluations(organization_id,workflow_id,workflow_revision)""")


def bind_run_revision(db, execution, workflow, rubric, *, initiator_id=None):
    """Pin the actual loaded revision before any step of an eligible run."""
    if not rubric or not workflow.organization_id or not workflow.department_id:
        return
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute("""SELECT r.snapshot_json FROM workflow_revisions r
            JOIN workflow_executions e ON e.workflow_id=r.workflow_id
            WHERE e.id=? AND e.status='RUNNING' AND e.trigger_type<>'PLAYGROUND'
              AND e.department_id=? AND r.workflow_id=? AND r.revision=?""",
            (execution.id, workflow.department_id, workflow.id, workflow.revision)).fetchone()
        if row is None:
            return
        snapshot = json.loads(row['snapshot_json'])
        expected = (workflow.organization_id, workflow.department_id, workflow.definition_json)
        if tuple(snapshot.get(key) for key in ('organization_id', 'department_id', 'definition_json')) != expected:
            return
        if conn.execute('SELECT 1 FROM workflow_secrets WHERE workflow_id=? LIMIT 1', (workflow.id,)).fetchone():
            return
        inserted = conn.execute("""INSERT INTO workflow_evaluation_run_revisions (
            execution_id,organization_id,department_id,workflow_id,workflow_revision,rubric_sha256
        ) VALUES (?,?,?,?,?,?) ON CONFLICT(execution_id) DO NOTHING""",
            (execution.id, workflow.organization_id, workflow.department_id, workflow.id, workflow.revision,
             rubric.digest)).rowcount
        if inserted and initiator_id and rubric.samples_run(execution.id):
            from .workflow_evaluation_jobs import enroll
            enroll(conn, execution.id, workflow.organization_id, initiator_id)


def candidates(db, organization_id, workflow_id, revision, *, judge=None):
    judge = judge or {}
    with db._get_connection() as conn:
        return [dict(row) for row in conn.execute("""SELECT p.*,r.snapshot_json,
            CASE WHEN a.id IS NULL OR (a.state='FAILED' AND a.reason IN ('budget_unavailable','pre_dispatch_unavailable'))
                 THEN 0 ELSE 1 END AS already_recorded
            FROM workflow_evaluation_run_revisions p JOIN workflow_executions e ON e.id=p.execution_id
            JOIN workflow_revisions r ON r.workflow_id=p.workflow_id AND r.revision=p.workflow_revision
            LEFT JOIN workflow_online_evaluations a ON a.execution_id=p.execution_id AND a.rubric_sha256=p.rubric_sha256
                AND a.provider=? AND a.model=?
            WHERE p.organization_id=? AND p.workflow_id=? AND p.workflow_revision=?
              AND e.status='COMPLETED' AND e.trigger_type<>'PLAYGROUND' AND e.department_id=p.department_id
            ORDER BY e.completed_at DESC,e.id""",
            (judge.get('provider_id'), judge.get('model_id'), organization_id, workflow_id, revision))]


def expire(conn, organization_id, workflow_id, now):
    conn.execute("""UPDATE workflow_online_evaluations SET state='FAILED',reason='interrupted',finished_at=?
        WHERE organization_id=? AND workflow_id=? AND state='RUNNING' AND created_at<=?""",
        (now, organization_id, workflow_id, now - RUN_TIMEOUT_SECONDS))


def claim(db, pinned, selected, evidence_digest, user_id):
    identifier, now = 'judge_' + uuid4().hex, int(time.time())
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        expire(conn, pinned['organization_id'], pinned['workflow_id'], now)
        inserted = conn.execute("""INSERT INTO workflow_online_evaluations
            (id,organization_id,execution_id,workflow_id,department_id,workflow_revision,rubric_sha256,evidence_sha256,
             provider,model,requested_by,created_at,state)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'RUNNING')
            ON CONFLICT(execution_id,rubric_sha256,provider,model) DO UPDATE SET
                id=excluded.id,evidence_sha256=excluded.evidence_sha256,requested_by=excluded.requested_by,
                created_at=excluded.created_at,state='RUNNING',finished_at=NULL,reason=NULL
            WHERE workflow_online_evaluations.state='FAILED'
              AND workflow_online_evaluations.reason IN ('budget_unavailable','pre_dispatch_unavailable')""",
            (identifier, pinned['organization_id'], pinned['execution_id'], pinned['workflow_id'], pinned['department_id'],
             pinned['workflow_revision'], pinned['rubric_sha256'], evidence_digest,
             selected['provider_id'], selected['model_id'], user_id, now)).rowcount
        return identifier if inserted else None


def running(db, identifier):
    with db._get_connection() as conn:
        return bool(conn.execute("""SELECT 1 FROM workflow_online_evaluations
            WHERE id=? AND state='RUNNING' AND created_at>?""",
            (identifier, int(time.time()) - RUN_TIMEOUT_SECONDS)).fetchone())


def may_retry(db, pinned, selected):
    with db._get_connection() as conn:
        row = conn.execute("""SELECT state,reason,created_at FROM workflow_online_evaluations
            WHERE execution_id=? AND rubric_sha256=? AND provider=? AND model=?""",
            (pinned['execution_id'], pinned['rubric_sha256'], selected['provider_id'], selected['model_id'])).fetchone()
    return bool(row and (
        (row['state'] == 'RUNNING' and row['created_at'] > time.time() - RUN_TIMEOUT_SECONDS)
        or (row['state'] == 'FAILED' and row['reason'] in ('budget_unavailable', 'pre_dispatch_unavailable'))))


def finish(db, identifier, *, score=None, scores=None, reason=None, validate=None):
    now = int(time.time())
    with db._get_connection() as conn:
        valid = True
        if validate is not None:
            conn.execute('BEGIN IMMEDIATE')
            valid = validate()
            if not valid:
                score, scores, reason = None, None, 'authority_changed'
        updated = conn.execute("""UPDATE workflow_online_evaluations
            SET state=?,score=?,scores_json=?,reason=?,finished_at=?
            WHERE id=? AND state='RUNNING' AND created_at>?""",
            ('FAILED' if score is None else 'SCORED', score,
             json.dumps(scores, sort_keys=True) if scores is not None else None, reason, now, identifier,
             now - RUN_TIMEOUT_SECONDS)).rowcount == 1
        return updated and valid
