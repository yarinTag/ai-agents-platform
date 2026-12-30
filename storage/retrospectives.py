"""Persistent Automated Retrospectives & Governed Proposal Store (Phase O1)."""
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
import uuid
from typing import Any

SOURCE_KINDS = ('PR_REVERT', 'PR_REVIEW', 'REGRESSION_FAILURE', 'WORKFLOW_FAILURE')
TARGET_KINDS = ('MEMORY', 'SKILL')
PROPOSAL_STATUSES = ('PROPOSED', 'APPROVED', 'REJECTED', 'EXPIRED')


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(obj: Any) -> str:
    return hashlib.sha256(_canonical(obj).encode('utf-8')).hexdigest()


def _table_exists(conn, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn, table_name: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table_name})').fetchall()}


def _decode_run(row) -> dict[str, Any]:
    item = dict(row)
    item['evidence_summary'] = json.loads(item.pop('evidence_summary_json'))
    item['analysis'] = json.loads(item.pop('analysis_json'))
    return item


def _decode_proposal(row) -> dict[str, Any]:
    item = dict(row)
    item['evidence_summary'] = json.loads(item.pop('evidence_summary_json'))
    item['proposed_diff'] = json.loads(item.pop('proposed_diff_json'))
    return item


def install_retrospectives(conn) -> None:
    """Idempotently install immutable retrospective runs and governed proposal tables."""
    conn.execute("""CREATE TABLE IF NOT EXISTS retrospective_runs (
        run_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        source_kind TEXT NOT NULL CHECK(source_kind IN ('PR_REVERT','PR_REVIEW','REGRESSION_FAILURE','WORKFLOW_FAILURE')),
        source_id TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        evidence_sha256 TEXT NOT NULL,
        evidence_summary_json TEXT NOT NULL,
        analysis_json TEXT NOT NULL,
        cost_usd REAL NOT NULL DEFAULT 0.0 CHECK(cost_usd >= 0.0),
        created_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS retrospective_proposals (
        proposal_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        source_kind TEXT NOT NULL CHECK(source_kind IN ('PR_REVERT','PR_REVIEW','REGRESSION_FAILURE','WORKFLOW_FAILURE')),
        source_id TEXT NOT NULL,
        fingerprint_sha256 TEXT NOT NULL,
        evidence_sha256 TEXT NOT NULL,
        evidence_summary_json TEXT NOT NULL,
        target_kind TEXT NOT NULL CHECK(target_kind IN ('MEMORY','SKILL')),
        target_ref TEXT,
        proposed_diff_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK(status IN ('PROPOSED','APPROVED','REJECTED','EXPIRED')),
        created_by TEXT NOT NULL,
        reviewed_by TEXT,
        review_note TEXT,
        promoted_memory_id TEXT,
        created_at TEXT NOT NULL,
        reviewed_at TEXT
    )""")
    for action in ('UPDATE', 'DELETE'):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS retrospective_runs_no_{action}
            BEFORE {action} ON retrospective_runs BEGIN
            SELECT RAISE(ABORT, 'immutable retrospective run'); END""")
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_retro_runs_scope '
        'ON retrospective_runs(organization_id, department_id, created_at DESC)'
    )
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_retro_proposals_scope '
        'ON retrospective_proposals(organization_id, department_id, status, created_at DESC)'
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_retro_proposals_dedup "
        "ON retrospective_proposals(organization_id, department_id, fingerprint_sha256) "
        "WHERE status='PROPOSED'"
    )


def create_retrospective_run(
    conn,
    *,
    org_id: str,
    dept_id: str,
    source_kind: str,
    source_id: str,
    actor_id: str,
    evidence_summary: dict[str, Any],
    analysis: dict[str, Any] | None = None,
    evidence_sha256: str | None = None,
    cost_usd: float = 0.0,
) -> dict[str, Any]:
    """Insert an immutable retrospective analysis run record."""
    install_retrospectives(conn)
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f'Unsupported source_kind: {source_kind}')
    clean_source_id = (source_id or '').strip()
    if not clean_source_id:
        raise ValueError('source_id is required.')
    if cost_usd < 0.0:
        raise ValueError('cost_usd must be non-negative.')
    if not isinstance(evidence_summary, dict):
        raise ValueError('evidence_summary must be a JSON object.')
    analysis_doc = analysis if isinstance(analysis, dict) else {}
    ev_sha = evidence_sha256 or _digest(evidence_summary)
    run_id = 'rrun_' + uuid.uuid4().hex[:12]
    now_iso = _utc_now().isoformat()
    conn.execute(
        """INSERT INTO retrospective_runs (
            run_id, organization_id, department_id, source_kind, source_id,
            actor_id, evidence_sha256, evidence_summary_json, analysis_json, cost_usd, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id, org_id, dept_id, source_kind, clean_source_id,
            actor_id, ev_sha, _canonical(evidence_summary), _canonical(analysis_doc), float(cost_usd), now_iso,
        ),
    )
    row = conn.execute(
        'SELECT * FROM retrospective_runs WHERE organization_id=? AND department_id=? AND run_id=?',
        (org_id, dept_id, run_id),
    ).fetchone()
    return _decode_run(row)


def create_proposal(
    conn,
    *,
    run_id: str,
    org_id: str,
    dept_id: str,
    source_kind: str,
    source_id: str,
    fingerprint_sha256: str,
    evidence_sha256: str,
    evidence_summary: dict[str, Any],
    target_kind: str,
    proposed_diff: dict[str, Any],
    created_by: str,
    target_ref: str | None = None,
) -> dict[str, Any]:
    """Create a PROPOSED retrospective proposal, deduplicating active PROPOSED fingerprints."""
    install_retrospectives(conn)
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f'Unsupported source_kind: {source_kind}')
    if target_kind not in TARGET_KINDS:
        raise ValueError(f'Unsupported target_kind: {target_kind}')
    if not fingerprint_sha256 or not evidence_sha256:
        raise ValueError('fingerprint_sha256 and evidence_sha256 are required.')
    if not isinstance(evidence_summary, dict) or not isinstance(proposed_diff, dict):
        raise ValueError('evidence_summary and proposed_diff must be JSON objects.')

    run_row = conn.execute(
        'SELECT 1 FROM retrospective_runs WHERE organization_id=? AND department_id=? AND run_id=?',
        (org_id, dept_id, run_id),
    ).fetchone()
    if not run_row:
        raise LookupError('Retrospective run not found in this department.')

    existing = find_proposal_by_fingerprint(
        conn, org_id=org_id, dept_id=dept_id,
        fingerprint_sha256=fingerprint_sha256, statuses=('PROPOSED',),
    )
    if existing:
        return {**existing, 'deduplicated': True}

    proposal_id = 'rprop_' + uuid.uuid4().hex[:12]
    now_iso = _utc_now().isoformat()
    clean_ref = target_ref.strip() if isinstance(target_ref, str) and target_ref.strip() else None
    try:
        conn.execute(
            """INSERT INTO retrospective_proposals (
                proposal_id, run_id, organization_id, department_id, source_kind, source_id,
                fingerprint_sha256, evidence_sha256, evidence_summary_json, target_kind,
                target_ref, proposed_diff_json, status, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PROPOSED', ?, ?)""",
            (
                proposal_id, run_id, org_id, dept_id, source_kind, source_id.strip(),
                fingerprint_sha256, evidence_sha256, _canonical(evidence_summary), target_kind,
                clean_ref, _canonical(proposed_diff), created_by, now_iso,
            ),
        )
    except sqlite3.IntegrityError:
        existing = find_proposal_by_fingerprint(
            conn, org_id=org_id, dept_id=dept_id,
            fingerprint_sha256=fingerprint_sha256, statuses=('PROPOSED',),
        )
        if existing is not None:
            return {**existing, 'deduplicated': True}
        raise
    created = get_proposal(conn, org_id=org_id, dept_id=dept_id, proposal_id=proposal_id)
    return {**created, 'deduplicated': False}


def find_proposal_by_fingerprint(
    conn, *, org_id: str, dept_id: str, fingerprint_sha256: str,
    statuses: tuple[str, ...] = ('PROPOSED', 'APPROVED', 'REJECTED'),
) -> dict[str, Any] | None:
    """Return an existing proposal matching (org_id, dept_id, fingerprint_sha256) in statuses."""
    install_retrospectives(conn)
    if not statuses:
        return None
    placeholders = ', '.join('?' for _ in statuses)
    row = conn.execute(
        f"""SELECT * FROM retrospective_proposals
            WHERE organization_id=? AND department_id=? AND fingerprint_sha256=?
              AND status IN ({placeholders})
            ORDER BY CASE status WHEN 'PROPOSED' THEN 0 WHEN 'APPROVED' THEN 1 ELSE 2 END,
                     created_at DESC, rowid DESC LIMIT 1""",
        (org_id, dept_id, fingerprint_sha256, *statuses),
    ).fetchone()
    return _decode_proposal(row) if row else None


def get_retrospective_run(conn, *, org_id: str, dept_id: str, run_id: str) -> dict[str, Any] | None:
    """Fetch a single retrospective run scoped to organization and department."""
    install_retrospectives(conn)
    row = conn.execute(
        'SELECT * FROM retrospective_runs WHERE organization_id=? AND department_id=? AND run_id=?',
        (org_id, dept_id, run_id),
    ).fetchone()
    return _decode_run(row) if row else None


def get_proposal(conn, *, org_id: str, dept_id: str, proposal_id: str) -> dict[str, Any]:
    """Fetch a single retrospective proposal scoped to organization and department."""
    install_retrospectives(conn)
    row = conn.execute(
        'SELECT * FROM retrospective_proposals WHERE organization_id=? AND department_id=? AND proposal_id=?',
        (org_id, dept_id, proposal_id),
    ).fetchone()
    if not row:
        raise LookupError('Retrospective proposal not found in this department.')
    return _decode_proposal(row)


def list_proposals(
    conn,
    *,
    org_id: str,
    dept_id: str,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List retrospective proposals scoped to organization and department."""
    install_retrospectives(conn)
    if status is not None and status not in PROPOSAL_STATUSES:
        raise ValueError(f'Invalid status filter: {status}')
    clamped = max(1, min(int(limit), 200))
    if status is not None:
        rows = conn.execute(
            """SELECT * FROM retrospective_proposals
               WHERE organization_id=? AND department_id=? AND status=?
               ORDER BY created_at DESC, rowid DESC LIMIT ?""",
            (org_id, dept_id, status, clamped),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM retrospective_proposals
               WHERE organization_id=? AND department_id=?
               ORDER BY created_at DESC, rowid DESC LIMIT ?""",
            (org_id, dept_id, clamped),
        ).fetchall()
    return [_decode_proposal(r) for r in rows]


def _resolve_valid_project_id(conn, *, org_id: str, proposal: dict[str, Any]) -> str | None:
    candidate = proposal.get('target_ref')
    if not isinstance(candidate, str) or not candidate.strip():
        return None
    project_id = candidate.strip()
    if not _table_exists(conn, 'projects'):
        return None
    proj_cols = _table_columns(conn, 'projects')
    if 'organization_id' not in proj_cols:
        return None
    row = conn.execute(
        'SELECT 1 FROM projects WHERE id=? AND organization_id=?',
        (project_id, org_id),
    ).fetchone()
    return project_id if row else None


def _promote_proposal_target(
    conn,
    proposal: dict[str, Any],
    *,
    org_id: str,
    reviewer_id: str,
    now_iso: str,
) -> tuple[str | None, dict[str, Any]]:
    diff = proposal['proposed_diff']
    provenance = {
        'proposal_id': proposal['proposal_id'],
        'run_id': proposal['run_id'],
        'source_kind': proposal['source_kind'],
        'source_id': proposal['source_id'],
        'evidence_sha256': proposal['evidence_sha256'],
        'fingerprint_sha256': proposal['fingerprint_sha256'],
        'reviewed_by': reviewer_id,
        'reviewed_at': now_iso,
    }
    if proposal['target_kind'] != 'MEMORY' or not _table_exists(conn, 'project_memories'):
        return None, {
            'kind': proposal['target_kind'],
            'applied': False,
            'target_ref': proposal.get('target_ref'),
            'proposed_diff': diff,
            'provenance': provenance,
        }

    project_id = _resolve_valid_project_id(conn, org_id=org_id, proposal=proposal)
    if not project_id:
        return None, {
            'kind': 'MEMORY',
            'applied': False,
            'target_ref': proposal.get('target_ref'),
            'proposed_diff': diff,
            'provenance': provenance,
        }

    mem_id = 'mem_' + uuid.uuid4().hex[:12]
    category = str(diff.get('category') or 'LESSON').upper()
    if category not in ('ADR', 'CONVENTION', 'INSIGHT', 'LESSON'):
        category = 'LESSON'
    title = str(diff.get('title') or f"Retrospective {proposal['source_kind']}: {proposal['source_id']}")[:200]
    body = str(diff.get('content') or _canonical(diff))
    content = (
        f"{body}\n\n[Provenance] proposal={proposal['proposal_id']} "
        f"run={proposal['run_id']} source={proposal['source_kind']}:{proposal['source_id']} "
        f"evidence_sha256={proposal['evidence_sha256']}"
    )
    raw_tags = diff.get('tags') if isinstance(diff.get('tags'), list) else []
    tags = sorted({
        *(str(t) for t in raw_tags if isinstance(t, str) and t.strip()),
        'retrospective',
        proposal['source_kind'].lower(),
        f"proposal:{proposal['proposal_id']}",
    })

    mem_cols = _table_columns(conn, 'project_memories')
    insert_cols = ['id', 'project_id', 'category', 'title', 'content', 'tags', 'author_agent_id', 'created_at', 'updated_at']
    insert_vals: list[Any] = [mem_id, project_id, category, title, content, _canonical(tags), None, now_iso, now_iso]
    if 'source_run_id' in mem_cols:
        insert_cols.append('source_run_id')
        insert_vals.append(proposal['run_id'])
    if 'confidence' in mem_cols:
        insert_cols.append('confidence')
        insert_vals.append(1.0)
    placeholders = ', '.join('?' for _ in insert_cols)
    conn.execute(
        f"INSERT INTO project_memories ({', '.join(insert_cols)}) VALUES ({placeholders})",
        tuple(insert_vals),
    )
    return mem_id, {
        'kind': 'MEMORY',
        'applied': True,
        'promoted_memory_id': mem_id,
        'project_id': project_id,
        'provenance': provenance,
    }


def approve_proposal(
    conn,
    *,
    org_id: str,
    dept_id: str,
    proposal_id: str,
    reviewer_id: str,
    review_note: str | None = None,
) -> dict[str, Any]:
    """Atomically transition PROPOSED -> APPROVED and promote MEMORY when eligible."""
    proposal = get_proposal(conn, org_id=org_id, dept_id=dept_id, proposal_id=proposal_id)
    if proposal['status'] != 'PROPOSED':
        raise ValueError(f"Proposal is {proposal['status']} and cannot be approved.")
    if reviewer_id == proposal['created_by']:
        raise PermissionError('Separation of duties: proposal author cannot self-approve.')
    target_ref = proposal.get('target_ref')
    if proposal['target_kind'] == 'MEMORY' and isinstance(target_ref, str) and target_ref.strip():
        if not _resolve_valid_project_id(conn, org_id=org_id, proposal=proposal):
            raise LookupError('Target project not found in organization.')
    now_iso = _utc_now().isoformat()
    note = review_note.strip()[:500] if isinstance(review_note, str) and review_note.strip() else None
    cur = conn.execute(
        """UPDATE retrospective_proposals
           SET status='APPROVED', reviewed_by=?, review_note=?, reviewed_at=?
           WHERE organization_id=? AND department_id=? AND proposal_id=? AND status='PROPOSED'""",
        (reviewer_id, note, now_iso, org_id, dept_id, proposal_id),
    )
    if cur.rowcount != 1:
        raise ValueError('Proposal status changed concurrently; approval aborted.')
    promoted_memory_id, promotion = _promote_proposal_target(
        conn, proposal, org_id=org_id, reviewer_id=reviewer_id, now_iso=now_iso
    )
    if promoted_memory_id is not None:
        conn.execute(
            """UPDATE retrospective_proposals
               SET promoted_memory_id=?
               WHERE organization_id=? AND department_id=? AND proposal_id=?""",
            (promoted_memory_id, org_id, dept_id, proposal_id),
        )
    updated = get_proposal(conn, org_id=org_id, dept_id=dept_id, proposal_id=proposal_id)
    return {**updated, 'promotion': promotion}


def reject_proposal(
    conn,
    *,
    org_id: str,
    dept_id: str,
    proposal_id: str,
    reviewer_id: str,
    review_note: str | None = None,
) -> dict[str, Any]:
    """Atomically transition PROPOSED -> REJECTED."""
    proposal = get_proposal(conn, org_id=org_id, dept_id=dept_id, proposal_id=proposal_id)
    if proposal['status'] != 'PROPOSED':
        raise ValueError(f"Proposal is {proposal['status']} and cannot be rejected.")
    now_iso = _utc_now().isoformat()
    note = review_note.strip()[:500] if isinstance(review_note, str) and review_note.strip() else None
    cur = conn.execute(
        """UPDATE retrospective_proposals
           SET status='REJECTED', reviewed_by=?, review_note=?, reviewed_at=?
           WHERE organization_id=? AND department_id=? AND proposal_id=? AND status='PROPOSED'""",
        (reviewer_id, note, now_iso, org_id, dept_id, proposal_id),
    )
    if cur.rowcount != 1:
        raise ValueError('Proposal status changed concurrently; rejection aborted.')
    return get_proposal(conn, org_id=org_id, dept_id=dept_id, proposal_id=proposal_id)
