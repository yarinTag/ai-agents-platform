"""Cross-workflow orchestration state machine, approval gates, and server-owned ticket sync."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from storage import orchestrations as store

_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_VALID_OUTCOMES = frozenset({'SUCCEEDED', 'FAILED', 'BUDGET_EXCEEDED'})
_DEFAULT_STAGE_STATUSES = ('TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED')

VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    'REPORTED': frozenset({'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'TRIAGED': frozenset({'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'RCA_DONE': frozenset({'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'FIX_IN_PROGRESS': frozenset({'PR_OPENED', 'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'PR_OPENED': frozenset({'VERIFIED', 'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'VERIFIED': frozenset({'WAITING_APPROVAL', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'WAITING_APPROVAL': frozenset({'TRIAGED', 'RCA_DONE', 'FIX_IN_PROGRESS', 'PR_OPENED', 'VERIFIED', 'COMPLETED', 'ESCALATED', 'CANCELLED'}),
    'COMPLETED': frozenset(),
    'ESCALATED': frozenset({'CANCELLED'}),
    'CANCELLED': frozenset(),
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_digest(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    ).hexdigest()


def assert_transition(current_status: str, next_status: str) -> None:
    allowed = VALID_TRANSITIONS.get(current_status, frozenset())
    if next_status not in allowed:
        raise ValueError(f'Invalid orchestration transition: {current_status} -> {next_status}.')


def verify_artifact_manifest(artifact_manifest: list[dict[str, Any]] | dict[str, Any] | None) -> str | None:
    """Validate artifact manifest entries and return a canonical SHA-256 digest."""
    if artifact_manifest is None:
        return None
    if isinstance(artifact_manifest, dict):
        entries = artifact_manifest.get('artifacts')
        claimed_sha = artifact_manifest.get('sha256')
        if entries is not None:
            computed = verify_artifact_manifest(entries)
            if claimed_sha is not None and claimed_sha != computed:
                raise ValueError('Artifact manifest digest mismatch.')
            return computed
        if not isinstance(claimed_sha, str) or not _SHA256_RE.fullmatch(claimed_sha):
            raise ValueError('Artifact manifest dict must include a valid 64-hex sha256 or artifacts list.')
        if artifact_manifest.get('quarantined') is True:
            raise ValueError('Quarantined artifacts cannot advance an orchestration.')
        return claimed_sha
    if not isinstance(artifact_manifest, list) or not artifact_manifest:
        raise ValueError('artifact_manifest must be a non-empty list of artifact entries.')
    for item in artifact_manifest:
        if not isinstance(item, dict):
            raise ValueError('Each artifact manifest entry must be a dict.')
        if not item.get('artifact_id') or not isinstance(item.get('sha256'), str):
            raise ValueError('Each artifact manifest entry must include artifact_id and sha256.')
        if not _SHA256_RE.fullmatch(item['sha256']):
            raise ValueError(f"Invalid sha256 digest for artifact {item['artifact_id']}.")
        if item.get('quarantined') is True:
            raise ValueError('Quarantined artifacts cannot advance an orchestration.')
    return _canonical_digest(artifact_manifest)


def _stage_target_status(completed_stage_index: int) -> str:
    idx = max(0, min(completed_stage_index, len(_DEFAULT_STAGE_STATUSES) - 1))
    return _DEFAULT_STAGE_STATUSES[idx]


def _verify_workflow_execution(
    conn,
    *,
    org_id: str,
    dept_id: str,
    workflow_execution_id: str,
    stage_workflow_id: str | None,
) -> None:
    """Verify workflow_execution_id belongs to (org_id, dept_id) and stage workflow when table exists."""
    has_exec = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflow_executions'"
    ).fetchone()
    if not has_exec:
        return
    exec_cols = {r[1] for r in conn.execute('PRAGMA table_info(workflow_executions)').fetchall()}
    has_wf = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workflows'"
    ).fetchone()
    if 'organization_id' in exec_cols:
        row = conn.execute(
            'SELECT workflow_id, organization_id, department_id FROM workflow_executions WHERE id=?',
            (workflow_execution_id,),
        ).fetchone()
    elif has_wf:
        wf_cols = {r[1] for r in conn.execute('PRAGMA table_info(workflows)').fetchall()}
        if 'organization_id' not in wf_cols:
            raise LookupError('Workflow execution organization scope cannot be verified.')
        row = conn.execute(
            """SELECT e.workflow_id, e.department_id, w.organization_id
               FROM workflow_executions e
               JOIN workflows w ON w.id = e.workflow_id
               WHERE e.id=?""",
            (workflow_execution_id,),
        ).fetchone()
    else:
        raise LookupError('Workflow execution organization scope cannot be verified.')
    if not row or row['organization_id'] != org_id or row['department_id'] != dept_id:
        raise LookupError('Workflow execution not found in this organization and department.')
    if stage_workflow_id and row['workflow_id'] != stage_workflow_id:
        raise ValueError('Workflow execution does not belong to the expected stage workflow.')


def start_orchestration_run(
    conn,
    *,
    org_id: str,
    dept_id: str,
    definition_id: str,
    idempotency_key: str,
    actor_id: str,
    source_provider: str = 'manual',
    external_ticket_id: str | None = None,
    ticket_title: str = '',
    context: dict[str, Any] | None = None,
    definition_revision: int | None = None,
) -> dict[str, Any]:
    """Freeze definition revision, create an idempotent run, and link its initial stage."""
    definition = store.get_definition(
        conn, org_id=org_id, dept_id=dept_id, definition_id=definition_id, revision=definition_revision
    )
    needs_approval = bool(definition['stages'][0].get('requires_approval'))
    created = store.create_run(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        definition_id=definition_id,
        idempotency_key=idempotency_key,
        actor_id=actor_id,
        source_provider=source_provider,
        external_ticket_id=external_ticket_id,
        ticket_title=ticket_title,
        initial_status='WAITING_APPROVAL' if needs_approval else 'REPORTED',
        context=context,
        definition_revision=definition_revision,
    )
    if not created.get('idempotent_replay'):
        first_stage = created['definition_stages'][0]
        if needs_approval:
            merged_ctx = {**created['context'], 'pending_approval_stage_index': 0}
            conn.execute(
                'UPDATE orchestration_runs SET context_json=? WHERE organization_id=? AND department_id=? AND run_id=?',
                (json.dumps(merged_ctx, sort_keys=True, separators=(',', ':'), allow_nan=False), org_id, dept_id, created['run_id']),
            )
        store.record_stage_link(
            conn,
            org_id=org_id,
            dept_id=dept_id,
            run_id=created['run_id'],
            stage_index=0,
            stage_name=first_stage['name'],
            workflow_id=first_stage.get('workflow_id'),
            workflow_revision=first_stage.get('workflow_revision'),
            status='WAITING_APPROVAL' if needs_approval else 'RUNNING',
        )
    refreshed = store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=created['run_id'])
    return {**refreshed, 'idempotent_replay': bool(created.get('idempotent_replay'))}


def handle_stage_completion(
    conn,
    *,
    org_id: str,
    dept_id: str,
    run_id: str,
    stage_index: int,
    workflow_execution_id: str,
    outcome: str,
    artifact_manifest: list[dict[str, Any]] | dict[str, Any] | None = None,
    output_summary: dict[str, Any] | None = None,
    actor_id: str = 'orchestrator',
) -> dict[str, Any]:
    """Advance, gate on approval, complete, or escalate an orchestration run fail-closed."""
    run = store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    current_status = run['status']
    if current_status in ('COMPLETED', 'CANCELLED', 'ESCALATED'):
        raise ValueError(f'Cannot handle stage completion for run in status {current_status}.')
    if current_status == 'WAITING_APPROVAL':
        raise ValueError('Run is waiting for manager approval before continuing.')
    if stage_index != int(run['current_stage_index']):
        raise ValueError(
            f"Stage index mismatch: expected {run['current_stage_index']}, received {stage_index}."
        )
    norm_outcome = (outcome or '').strip().upper()
    if norm_outcome not in _VALID_OUTCOMES:
        raise ValueError(f'Unsupported stage outcome: {outcome}.')

    stages = run['definition_stages']
    current_stage = stages[stage_index]
    now_iso = _utc_now_iso()

    if norm_outcome in ('FAILED', 'BUDGET_EXCEEDED'):
        store.record_stage_link(
            conn,
            org_id=org_id,
            dept_id=dept_id,
            run_id=run_id,
            stage_index=stage_index,
            stage_name=current_stage['name'],
            workflow_id=current_stage.get('workflow_id'),
            workflow_revision=current_stage.get('workflow_revision'),
            workflow_execution_id=workflow_execution_id,
            status=norm_outcome,
            output_summary=output_summary,
            completed_at=now_iso,
        )
        assert_transition(current_status, 'ESCALATED')
        reason = f"Stage {stage_index} ({current_stage['name']}) ended with {norm_outcome} (execution={workflow_execution_id})"
        return store.escalate_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id, reason=reason, expected_status=current_status)

    _verify_workflow_execution(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        workflow_execution_id=workflow_execution_id,
        stage_workflow_id=current_stage.get('workflow_id'),
    )
    manifest_sha = verify_artifact_manifest(artifact_manifest)
    store.record_stage_link(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        run_id=run_id,
        stage_index=stage_index,
        stage_name=current_stage['name'],
        workflow_id=current_stage.get('workflow_id'),
        workflow_revision=current_stage.get('workflow_revision'),
        workflow_execution_id=workflow_execution_id,
        artifact_manifest_sha256=manifest_sha,
        status='SUCCEEDED',
        output_summary=output_summary,
        completed_at=now_iso,
    )

    next_index = stage_index + 1
    patch = {'last_completed_by': actor_id, 'last_artifact_manifest_sha256': manifest_sha}
    if next_index >= len(stages):
        assert_transition(current_status, 'COMPLETED')
        return store.advance_stage(
            conn,
            org_id=org_id,
            dept_id=dept_id,
            run_id=run_id,
            expected_status=current_status,
            new_status='COMPLETED',
            new_stage_index=stage_index,
            new_stage_name=current_stage['name'],
            context_patch=patch,
        )

    next_stage = stages[next_index]
    if next_stage.get('requires_approval'):
        assert_transition(current_status, 'WAITING_APPROVAL')
        updated = store.advance_stage(
            conn,
            org_id=org_id,
            dept_id=dept_id,
            run_id=run_id,
            expected_status=current_status,
            new_status='WAITING_APPROVAL',
            new_stage_index=next_index,
            new_stage_name=next_stage['name'],
            context_patch={**patch, 'pending_approval_stage_index': next_index},
        )
        store.record_stage_link(
            conn,
            org_id=org_id,
            dept_id=dept_id,
            run_id=run_id,
            stage_index=next_index,
            stage_name=next_stage['name'],
            workflow_id=next_stage.get('workflow_id'),
            workflow_revision=next_stage.get('workflow_revision'),
            status='WAITING_APPROVAL',
        )
        return store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=updated['run_id'])

    target_status = next_stage.get('run_status') or _stage_target_status(stage_index)
    assert_transition(current_status, target_status)
    updated = store.advance_stage(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        run_id=run_id,
        expected_status=current_status,
        new_status=target_status,
        new_stage_index=next_index,
        new_stage_name=next_stage['name'],
        context_patch=patch,
    )
    store.record_stage_link(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        run_id=run_id,
        stage_index=next_index,
        stage_name=next_stage['name'],
        workflow_id=next_stage.get('workflow_id'),
        workflow_revision=next_stage.get('workflow_revision'),
        status='RUNNING',
    )
    return store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=updated['run_id'])


def approve_and_resume(
    conn,
    *,
    org_id: str,
    dept_id: str,
    run_id: str,
    actor_id: str,
) -> dict[str, Any]:
    """Manager approval gate resuming a run paused in WAITING_APPROVAL."""
    run = store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=run_id)
    if run['status'] != 'WAITING_APPROVAL':
        raise ValueError(f"Run is not awaiting approval (current status: {run['status']}).")
    ctx = run.get('context') or {}
    if actor_id == run.get('created_by') or (ctx.get('last_completed_by') and actor_id == ctx.get('last_completed_by')):
        raise PermissionError('Separation of duties: run creator or last stage completer cannot self-approve.')
    idx = int(run['current_stage_index'])
    next_stage = run['definition_stages'][idx]
    target_status = next_stage.get('run_status') or _stage_target_status(max(0, idx - 1))
    assert_transition('WAITING_APPROVAL', target_status)
    updated = store.advance_stage(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        run_id=run_id,
        expected_status='WAITING_APPROVAL',
        new_status=target_status,
        new_stage_index=idx,
        new_stage_name=next_stage['name'],
        context_patch={'approved_by': actor_id, 'approved_at': _utc_now_iso(), 'pending_approval_stage_index': None},
    )
    store.record_stage_link(
        conn,
        org_id=org_id,
        dept_id=dept_id,
        run_id=run_id,
        stage_index=idx,
        stage_name=next_stage['name'],
        workflow_id=next_stage.get('workflow_id'),
        workflow_revision=next_stage.get('workflow_revision'),
        status='RUNNING',
    )
    return store.get_run(conn, org_id=org_id, dept_id=dept_id, run_id=updated['run_id'])


def sync_status_to_ticket(client: Any, run: dict[str, Any], stage_receipt: dict[str, Any]) -> dict[str, Any]:
    """Push server-owned stage status receipt to Jira or Linear (never arbitrary user prose)."""
    ticket_id = str(run.get('external_ticket_id') or '').strip()
    if not ticket_id:
        raise ValueError('Orchestration run has no external_ticket_id to sync.')
    if not isinstance(stage_receipt, dict):
        raise ValueError('stage_receipt must be a dict.')
    receipt_run_id = stage_receipt.get('run_id')
    if receipt_run_id is not None and receipt_run_id != run.get('run_id'):
        raise ValueError('Stage receipt run_id does not match orchestration run.')
    status = str(stage_receipt.get('status') or run.get('status') or '').strip()
    stage_name = str(stage_receipt.get('stage_name') or run.get('current_stage_name') or '').strip()
    if not status or not stage_name:
        raise ValueError('Stage receipt must include status and stage_name.')

    parts = [
        f"[Orchestration {run.get('run_id')}]",
        f"Stage: {stage_name}",
        f"Status: {status}",
    ]
    if stage_receipt.get('workflow_execution_id'):
        parts.append(f"Execution: {stage_receipt['workflow_execution_id']}")
    if stage_receipt.get('artifact_manifest_sha256'):
        parts.append(f"Artifact SHA256: {str(stage_receipt['artifact_manifest_sha256'])[:16]}")
    if run.get('escalation_reason') and status == 'ESCALATED':
        parts.append(f"Reason: {run['escalation_reason']}")
    comment_body = ' | '.join(parts)

    comment_res = client.add_comment(ticket_id, comment_body)
    state_res = None
    ticket_state_id = stage_receipt.get('ticket_state_id')
    if isinstance(ticket_state_id, str) and ticket_state_id.strip():
        state_res = client.update_issue_state(ticket_id, ticket_state_id.strip())
    return {'ticket_id': ticket_id, 'status': status, 'comment': comment_res, 'state_update': state_res}
