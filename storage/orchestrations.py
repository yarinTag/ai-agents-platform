"""Cross-workflow orchestration definitions, immutable revisions, runs, stage links and webhook receipts."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from typing import Any
import uuid

RUN_STATUSES = (
    'REPORTED', 'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED',
    'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED',
)
_STATUS_CHECK_SQL = ','.join(f"'{s}'" for s in RUN_STATUSES)
_TERMINAL_STATUSES = frozenset({'COMPLETED', 'CANCELLED', 'ESCALATED'})
_DISALLOWED_STAGE_STATUSES = frozenset({'COMPLETED', 'CANCELLED', 'ESCALATED', 'WAITING_APPROVAL'})
VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    'REPORTED': frozenset({'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'TRIAGED': frozenset({'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'RCA_DONE': frozenset({'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'FIX_IN_PROGRESS': frozenset({'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'PR_OPENED': frozenset({'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'VERIFIED': frozenset({'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'WAITING_APPROVAL': frozenset({'REPORTED', 'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'COMPLETED': frozenset(), 'ESCALATED': frozenset(), 'CANCELLED': frozenset(),
}
_RESERVED_CONTEXT_KEYS = frozenset({
    'approved_by', 'approved_at', 'last_artifact_manifest_sha256',
    'pending_approval_stage_index', 'last_completed_by',
})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(obj: Any) -> str:
    return hashlib.sha256(_canonical(obj).encode('utf-8')).hexdigest()


def install_orchestrations(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS orchestration_definitions (
        definition_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        active_revision INTEGER NOT NULL DEFAULT 1 CHECK(active_revision > 0),
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','ARCHIVED')),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS orchestration_definition_revisions (
        definition_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision > 0),
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        stages_json TEXT NOT NULL,
        stages_sha256 TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(definition_id, revision)
    )""")
    conn.execute(f"""CREATE TABLE IF NOT EXISTS orchestration_runs (
        run_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        definition_id TEXT NOT NULL,
        definition_revision INTEGER NOT NULL,
        idempotency_key TEXT NOT NULL,
        source_provider TEXT NOT NULL DEFAULT 'manual',
        external_ticket_id TEXT,
        ticket_title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(status IN ({_STATUS_CHECK_SQL})),
        current_stage_index INTEGER NOT NULL DEFAULT 0 CHECK(current_stage_index >= 0),
        current_stage_name TEXT NOT NULL DEFAULT '',
        context_json TEXT NOT NULL DEFAULT '{{}}',
        escalation_reason TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(organization_id, department_id, idempotency_key)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS orchestration_stage_links (
        link_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        stage_index INTEGER NOT NULL CHECK(stage_index >= 0),
        stage_name TEXT NOT NULL,
        workflow_id TEXT,
        workflow_revision INTEGER,
        workflow_execution_id TEXT,
        artifact_manifest_sha256 TEXT,
        status TEXT NOT NULL,
        output_summary_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        completed_at TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ticketing_webhook_receipts (
        receipt_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        binding_id TEXT NOT NULL,
        provider TEXT NOT NULL,
        delivery_id TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        run_id TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(organization_id, department_id, provider, delivery_id)
    )""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_orch_runs_scope ON orchestration_runs(organization_id, department_id, created_at DESC)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_orch_links_run ON orchestration_stage_links(run_id, stage_index)')
    for action in ('UPDATE', 'DELETE'):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS orchestration_definition_revisions_no_{action}
            BEFORE {action} ON orchestration_definition_revisions BEGIN
            SELECT RAISE(ABORT, 'immutable orchestration definition revision'); END""")


def validate_stages(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(stages, list) or not stages or len(stages) > 20:
        raise ValueError('Orchestration stages must be a non-empty list of up to 20 entries.')
    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    prev_status: str | None = None
    for idx, raw in enumerate(stages):
        if not isinstance(raw, dict):
            raise ValueError(f'Stage {idx} must be an object.')
        name = str(raw.get('name') or '').strip()
        if not name or len(name) > 120:
            raise ValueError(f'Stage {idx} must have a non-empty name up to 120 chars.')
        low = name.lower()
        if low in seen_names:
            raise ValueError(f'Duplicate stage name: {name}.')
        seen_names.add(low)
        run_status = raw.get('run_status')
        if run_status is not None:
            run_status = str(run_status).strip().upper()
            if run_status not in RUN_STATUSES or run_status in _DISALLOWED_STAGE_STATUSES:
                raise ValueError(f'Invalid run_status for stage {name}: {run_status}.')
            if prev_status is not None and run_status not in VALID_TRANSITIONS.get(prev_status, frozenset()):
                raise ValueError(f'Invalid stage run_status transition: {prev_status} -> {run_status}.')
            prev_status = run_status
        wf_rev = raw.get('workflow_revision')
        if wf_rev is not None and (not isinstance(wf_rev, int) or wf_rev < 1):
            raise ValueError(f'Invalid workflow_revision for stage {name}.')
        normalized.append({
            'name': name,
            'workflow_id': str(raw['workflow_id']).strip() if raw.get('workflow_id') else None,
            'workflow_revision': wf_rev,
            'run_status': run_status,
            'requires_approval': bool(raw.get('requires_approval', False)),
            'ticket_state_id': str(raw['ticket_state_id']).strip() if raw.get('ticket_state_id') else None,
        })
    return normalized


def create_definition(
    conn, *, org_id: str, dept_id: str, name: str, stages: list[dict[str, Any]],
    actor_id: str, description: str = '',
) -> dict[str, Any]:
    install_orchestrations(conn)
    clean_name = (name or '').strip()
    if not clean_name:
        raise ValueError('Orchestration definition name is required.')
    norm_stages = validate_stages(stages)
    definition_id = 'orch_' + uuid.uuid4().hex[:12]
    now = _utc_now().isoformat()
    conn.execute(
        """INSERT INTO orchestration_definitions (
            definition_id, organization_id, department_id, name, description,
            active_revision, status, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 1, 'ACTIVE', ?, ?, ?)""",
        (definition_id, org_id, dept_id, clean_name[:120], (description or '').strip()[:500], actor_id, now, now),
    )
    conn.execute(
        """INSERT INTO orchestration_definition_revisions (
            definition_id, revision, organization_id, department_id,
            stages_json, stages_sha256, created_by, created_at
        ) VALUES (?, 1, ?, ?, ?, ?, ?, ?)""",
        (definition_id, org_id, dept_id, _canonical(norm_stages), _digest(norm_stages), actor_id, now),
    )
    return get_definition(conn, org_id=org_id, dept_id=dept_id, definition_id=definition_id)


def get_definition(
    conn, *, org_id: str, dept_id: str, definition_id: str, revision: int | None = None,
) -> dict[str, Any]:
    install_orchestrations(conn)
    row = conn.execute(
        'SELECT * FROM orchestration_definitions WHERE organization_id=? AND department_id=? AND definition_id=?',
        (org_id, dept_id, definition_id),
    ).fetchone()
    if not row:
        raise LookupError('Orchestration definition not found in this department.')
    target_rev = int(revision) if revision is not None else int(row['active_revision'])
    rev_row = conn.execute(
        """SELECT revision, stages_json, stages_sha256, created_by AS revision_created_by, created_at AS revision_created_at
           FROM orchestration_definition_revisions
           WHERE organization_id=? AND department_id=? AND definition_id=? AND revision=?""",
        (org_id, dept_id, definition_id, target_rev),
    ).fetchone()
    if not rev_row:
        raise LookupError(f'Orchestration definition revision {target_rev} not found.')
    return {
        **dict(row),
        'revision': int(rev_row['revision']),
        'stages': json.loads(rev_row['stages_json']),
        'stages_sha256': rev_row['stages_sha256'],
        'revision_created_by': rev_row['revision_created_by'],
        'revision_created_at': rev_row['revision_created_at'],
    }


def list_definitions(conn, *, org_id: str, dept_id: str) -> list[dict[str, Any]]:
    install_orchestrations(conn)
    rows = conn.execute(
        'SELECT definition_id FROM orchestration_definitions WHERE organization_id=? AND department_id=? ORDER BY created_at DESC',
        (org_id, dept_id),
    ).fetchall()
    return [get_definition(conn, org_id=org_id, dept_id=dept_id, definition_id=r['definition_id']) for r in rows]


def revise_definition(
    conn, *, org_id: str, dept_id: str, definition_id: str, expected_revision: int,
    stages: list[dict[str, Any]], actor_id: str, name: str | None = None, description: str | None = None,
) -> dict[str, Any]:
    """Atomically append a new immutable revision using CAS on expected_revision."""
    current = get_definition(conn, org_id=org_id, dept_id=dept_id, definition_id=definition_id)
    if int(current['active_revision']) != expected_revision:
        raise ValueError(f"Revision conflict: expected {expected_revision}, current active revision is {current['active_revision']}.")
    norm_stages = validate_stages(stages)
    new_rev = expected_revision + 1
    now = _utc_now().isoformat()
    new_name = name.strip()[:120] if name and name.strip() else current['name']
    new_desc = description.strip()[:500] if description is not None else current['description']
    cursor = conn.execute(
        """UPDATE orchestration_definitions
           SET active_revision=?, name=?, description=?, updated_at=?
           WHERE organization_id=? AND department_id=? AND definition_id=? AND active_revision=?""",
        (new_rev, new_name, new_desc, now, org_id, dept_id, definition_id, expected_revision),
    )
    if cursor.rowcount != 1:
        raise ValueError(f'Revision conflict: expected {expected_revision}.')
    conn.execute(
        """INSERT INTO orchestration_definition_revisions (
            definition_id, revision, organization_id, department_id,
            stages_json, stages_sha256, created_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (definition_id, new_rev, org_id, dept_id, _canonical(norm_stages), _digest(norm_stages), actor_id, now),
    )
    return get_definition(conn, org_id=org_id, dept_id=dept_id, definition_id=definition_id)


def _format_stage_link(row) -> dict[str, Any]:
    item = dict(row)
    item['output_summary'] = json.loads(item.pop('output_summary_json') or '{}')
    return item


def get_run(conn, *, org_id: str, dept_id: str, run_id: str) -> dict[str, Any]:
    install_orchestrations(conn)
    row = conn.execute(
        'SELECT * FROM orchestration_runs WHERE organization_id=? AND department_id=? AND run_id=?',
        (org_id, dept_id, run_id),
    ).fetchone()
    if not row:
        raise LookupError('Orchestration run not found in this department.')
    links = conn.execute(
        """SELECT * FROM orchestration_stage_links
           WHERE organization_id=? AND department_id=? AND run_id=?
           ORDER BY stage_index ASC, created_at ASC""",
        (org_id, dept_id, run_id),
    ).fetchall()
    rev_row = conn.execute(
        """SELECT stages_json, stages_sha256 FROM orchestration_definition_revisions
           WHERE organization_id=? AND department_id=? AND definition_id=? AND revision=?""",
        (org_id, dept_id, row['definition_id'], row['definition_revision']),
    ).fetchone()
    data = dict(row)
    data['context'] = json.loads(data.pop('context_json') or '{}')
    data['stage_links'] = [_format_stage_link(link) for link in links]
    data['definition_stages'] = json.loads(rev_row['stages_json']) if rev_row else []
    data['definition_stages_sha256'] = rev_row['stages_sha256'] if rev_row else None
    return data


def list_runs(
    conn, *, org_id: str, dept_id: str, status: str | None = None, definition_id: str | None = None,
) -> list[dict[str, Any]]:
    install_orchestrations(conn)
    clauses = ['organization_id=?', 'department_id=?']
    params: list[Any] = [org_id, dept_id]
    if status:
        clauses.append('status=?')
        params.append(status.strip().upper())
    if definition_id:
        clauses.append('definition_id=?')
        params.append(definition_id.strip())
    rows = conn.execute(
        f"SELECT run_id FROM orchestration_runs WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
        params,
    ).fetchall()
    return [get_run(conn, org_id=org_id, dept_id=dept_id, run_id=r['run_id']) for r in rows]


def create_run(
    conn, *, org_id: str, dept_id: str, definition_id: str, idempotency_key: str, actor_id: str,
    source_provider: str = 'manual', external_ticket_id: str | None = None, ticket_title: str = '',
    initial_status: str = 'REPORTED', context: dict[str, Any] | None = None, definition_revision: int | None = None,
) -> dict[str, Any]:
    """Idempotently create an orchestration run pinned to a frozen definition revision."""
    install_orchestrations(conn)
    key = (idempotency_key or '').strip()
    if not key or len(key) > 256:
        raise ValueError('idempotency_key must be a non-empty string up to 256 chars.')
    status_val = (initial_status or 'REPORTED').strip().upper()
    if status_val not in RUN_STATUSES:
        raise ValueError(f'Invalid initial run status: {status_val}.')
    existing = conn.execute(
        'SELECT run_id FROM orchestration_runs WHERE organization_id=? AND department_id=? AND idempotency_key=?',
        (org_id, dept_id, key),
    ).fetchone()
    if existing:
        return {**get_run(conn, org_id=org_id, dept_id=dept_id, run_id=existing['run_id']), 'idempotent_replay': True}
    definition = get_definition(conn, org_id=org_id, dept_id=dept_id, definition_id=definition_id, revision=definition_revision)
    if definition['status'] != 'ACTIVE':
        raise ValueError('Orchestration definition is archived.')
    run_id = 'orun_' + uuid.uuid4().hex[:12]
    now = _utc_now().isoformat()
    raw_ctx = context if isinstance(context, dict) else {}
    ctx_json = _canonical({k: v for k, v in raw_ctx.items() if k not in _RESERVED_CONTEXT_KEYS})
    try:
        conn.execute(
            """INSERT INTO orchestration_runs (
                run_id, organization_id, department_id, definition_id, definition_revision,
                idempotency_key, source_provider, external_ticket_id, ticket_title, status,
                current_stage_index, current_stage_name, context_json, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
            (
                run_id, org_id, dept_id, definition_id, int(definition['revision']), key,
                (source_provider or 'manual').strip()[:40],
                external_ticket_id.strip()[:128] if external_ticket_id else None,
                (ticket_title or '').strip()[:512], status_val,
                definition['stages'][0]['name'], ctx_json, actor_id, now, now,
            ),
        )
    except sqlite3.IntegrityError:
        row = conn.execute(
            'SELECT run_id FROM orchestration_runs WHERE organization_id=? AND department_id=? AND idempotency_key=?',
            (org_id, dept_id, key),
        ).fetchone()
        if not row:
            raise
        return {**get_run(conn, org_id=org_id, dept_id=dept_id, run_id=row['run_id']), 'idempotent_replay': True}
    return {**get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id), 'idempotent_replay': False}


def advance_stage(
    conn, *, org_id: str, dept_id: str, run_id: str, expected_status: str, new_status: str,
    new_stage_index: int, new_stage_name: str, context_patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if new_status not in RUN_STATUSES:
        raise ValueError(f'Invalid run status: {new_status}.')
    current = get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    if current['status'] != expected_status:
        raise ValueError(f"Run status conflict: expected {expected_status}, current is {current['status']}.")
    merged_ctx = {**current['context'], **(context_patch if isinstance(context_patch, dict) else {})}
    now = _utc_now().isoformat()
    cursor = conn.execute(
        """UPDATE orchestration_runs
           SET status=?, current_stage_index=?, current_stage_name=?, context_json=?, updated_at=?
           WHERE organization_id=? AND department_id=? AND run_id=? AND status=?""",
        (new_status, new_stage_index, new_stage_name, _canonical(merged_ctx), now, org_id, dept_id, run_id, expected_status),
    )
    if cursor.rowcount != 1:
        raise ValueError(f'Run status conflict: expected {expected_status}.')
    return get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)


def record_stage_link(
    conn, *, org_id: str, dept_id: str, run_id: str, stage_index: int, stage_name: str, status: str,
    workflow_id: str | None = None, workflow_revision: int | None = None, workflow_execution_id: str | None = None,
    artifact_manifest_sha256: str | None = None, output_summary: dict[str, Any] | None = None,
    completed_at: str | None = None,
) -> dict[str, Any]:
    get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    now = _utc_now().isoformat()
    summary_json = _canonical(output_summary if isinstance(output_summary, dict) else {})
    open_row = conn.execute(
        """SELECT link_id, workflow_id, workflow_revision FROM orchestration_stage_links
           WHERE organization_id=? AND department_id=? AND run_id=? AND stage_index=? AND completed_at IS NULL
           ORDER BY created_at DESC LIMIT 1""",
        (org_id, dept_id, run_id, stage_index),
    ).fetchone()
    if open_row:
        link_id = open_row['link_id']
        conn.execute(
            """UPDATE orchestration_stage_links
               SET stage_name=?, workflow_id=?, workflow_revision=?, workflow_execution_id=?,
                   artifact_manifest_sha256=?, status=?, output_summary_json=?, completed_at=?
               WHERE link_id=?""",
            (
                stage_name,
                workflow_id if workflow_id is not None else open_row['workflow_id'],
                workflow_revision if workflow_revision is not None else open_row['workflow_revision'],
                workflow_execution_id, artifact_manifest_sha256, status, summary_json, completed_at, link_id,
            ),
        )
    else:
        link_id = 'olink_' + uuid.uuid4().hex[:12]
        conn.execute(
            """INSERT INTO orchestration_stage_links (
                link_id, run_id, organization_id, department_id, stage_index, stage_name,
                workflow_id, workflow_revision, workflow_execution_id, artifact_manifest_sha256,
                status, output_summary_json, created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                link_id, run_id, org_id, dept_id, stage_index, stage_name,
                workflow_id, workflow_revision, workflow_execution_id, artifact_manifest_sha256,
                status, summary_json, now, completed_at,
            ),
        )
    row = conn.execute('SELECT * FROM orchestration_stage_links WHERE link_id=?', (link_id,)).fetchone()
    return _format_stage_link(row)


def escalate_run(
    conn, *, org_id: str, dept_id: str, run_id: str, reason: str, expected_status: str | None = None,
) -> dict[str, Any]:
    current = get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    if current['status'] in _TERMINAL_STATUSES:
        raise ValueError(f"Cannot escalate terminal run in status {current['status']}.")
    if expected_status and current['status'] != expected_status:
        raise ValueError(f"Run status conflict: expected {expected_status}, current is {current['status']}.")
    cur = conn.execute(
        """UPDATE orchestration_runs SET status='ESCALATED', escalation_reason=?, updated_at=?
           WHERE organization_id=? AND department_id=? AND run_id=?
             AND status NOT IN ('COMPLETED','CANCELLED','ESCALATED')""",
        ((reason or 'Escalated by coordinator').strip()[:500], _utc_now().isoformat(), org_id, dept_id, run_id),
    )
    if cur.rowcount != 1:
        raise ValueError('Run status changed concurrently; escalation aborted.')
    return get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)


def cancel_run(conn, *, org_id: str, dept_id: str, run_id: str, reason: str = '') -> dict[str, Any]:
    current = get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    if current['status'] in _TERMINAL_STATUSES:
        raise ValueError(f"Cannot cancel run in terminal status {current['status']}.")
    ctx = dict(current['context'])
    if reason:
        ctx['cancel_reason'] = reason.strip()[:500]
    cur = conn.execute(
        """UPDATE orchestration_runs SET status='CANCELLED', context_json=?, updated_at=?
           WHERE organization_id=? AND department_id=? AND run_id=?
             AND status NOT IN ('COMPLETED','CANCELLED','ESCALATED')""",
        (_canonical(ctx), _utc_now().isoformat(), org_id, dept_id, run_id),
    )
    if cur.rowcount != 1:
        raise ValueError('Run status changed concurrently; cancellation aborted.')
    return get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)


def record_webhook_receipt(
    conn, *, org_id: str, dept_id: str, binding_id: str, provider: str,
    delivery_id: str, payload_obj: Any, run_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Record a deduplicated webhook receipt keyed by (organization_id, department_id, provider, delivery_id)."""
    install_orchestrations(conn)
    clean_delivery = (delivery_id or '').strip()
    if not clean_delivery:
        raise ValueError('delivery_id is required.')
    receipt_id = 'twr_' + uuid.uuid4().hex[:12]
    cursor = conn.execute(
        """INSERT OR IGNORE INTO ticketing_webhook_receipts (
            receipt_id, organization_id, department_id, binding_id,
            provider, delivery_id, payload_sha256, run_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (receipt_id, org_id, dept_id, binding_id, provider, clean_delivery, _digest(payload_obj), run_id, _utc_now().isoformat()),
    )
    row = conn.execute(
        'SELECT * FROM ticketing_webhook_receipts WHERE organization_id=? AND department_id=? AND provider=? AND delivery_id=?',
        (org_id, dept_id, provider, clean_delivery),
    ).fetchone()
    return dict(row), cursor.rowcount == 1
