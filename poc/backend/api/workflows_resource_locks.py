"""Operator API for inspecting and reconciling workflow resource locks."""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from storage.workflow_interruption import (
    RecoveryDenied,
    prepare_automatic_recovery,
    settle_automatic_recovery,
)
from storage.workflow_resource_diagnostics import (
    get_execution_resource_lock,
    list_resource_locks,
    retire_clean_terminal_owner,
)
from ..dependencies import get_db_manager
from ..security import get_authorized_scope
from ..security.identity import load_actor
from ..security.resource_access import Resources

router = APIRouter()


class InterruptionProposalRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    installation: str = Field(min_length=1, max_length=128)


class InterruptionReconcileRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    proposal: Optional[Dict[str, Any]] = None
    proposal_json: Optional[str] = None
    receipt: Dict[str, Any]


def _load_trusted_monitor_public_key() -> bytes:
    """Load the host-configured Ed25519 monitor public key; never accept untrusted caller keys."""
    key_file = os.environ.get('PLATFORM_WORKFLOW_INTERRUPTION_PUBLIC_KEY_FILE', '').strip()
    if not key_file:
        config_path = os.environ.get('PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG', '').strip()
        if config_path:
            try:
                cfg = json.loads(Path(config_path).read_text(encoding='utf-8'))
                if isinstance(cfg, dict) and isinstance(cfg.get('public_key_file'), str):
                    key_file = cfg['public_key_file'].strip()
            except (OSError, ValueError):
                key_file = ''
    if not key_file:
        raise HTTPException(
            409,
            'No host-configured interruption monitor public key is available for reconciliation.',
        )
    try:
        raw = Path(key_file).read_bytes()
    except OSError as error:
        raise HTTPException(409, 'Configured interruption monitor public key cannot be read.') from error
    if len(raw) != 32:
        raise HTTPException(409, 'Configured interruption monitor public key must be 32 raw Ed25519 bytes.')
    return raw


@router.get('/resource-locks')
def list_workflow_resource_locks(
    request: Request,
    department_id: Optional[str] = None,
    db=Depends(get_db_manager),
) -> Dict[str, Any]:
    """List active or stuck workflow resource locks within the caller's authorized scope."""
    actor = load_actor(request, db)
    resources = Resources(actor)
    scope = get_authorized_scope(request, db)
    org_id = scope.get('org_id')
    if not org_id:
        raise HTTPException(403, 'Organization context is required to inspect resource locks.')
    if scope.get('is_org_admin'):
        department_ids = [department_id] if department_id else None
    else:
        allowed = list(scope.get('department_ids') or [])
        if department_id:
            if department_id not in allowed:
                raise HTTPException(403, 'Not authorized to inspect resource locks in this department.')
            department_ids = [department_id]
        else:
            department_ids = allowed
    locks = [
        item for item in list_resource_locks(db, org_id, department_ids)
        if resources.allows('execution', item['execution_id'], 1)
    ]
    return {'locks': locks}


@router.get('/executions/{execution_id}/resource-lock')
def get_execution_resource_lock_status(
    execution_id: str,
    request: Request,
    db=Depends(get_db_manager),
) -> Dict[str, Any]:
    """Inspect the resource lock and cleanup blockers for one authorized execution."""
    actor = load_actor(request, db)
    Resources(actor).require('execution', execution_id, 1)
    lock = get_execution_resource_lock(db, execution_id)
    if lock is None:
        raise HTTPException(404, 'Execution does not currently hold a workflow resource lock.')
    return lock


@router.post('/executions/{execution_id}/resource-lock/retire-clean')
def retire_clean_workflow_resource_lock(
    execution_id: str,
    request: Request,
    db=Depends(get_db_manager),
) -> Dict[str, Any]:
    """Release a terminal paused_clean resource lock once all cleanup receipts are confirmed."""
    actor = load_actor(request, db)
    Resources(actor).require('execution', execution_id, 3)
    actor_id = actor.user_id or actor.service or 'operator'
    retired = retire_clean_terminal_owner(db, execution_id, actor_id)
    if not retired:
        raise HTTPException(
            409,
            'Resource lock cannot be retired cleanly while steps, tasks, or workspaces remain unsettled.',
        )
    return {'retired': True, 'execution_id': execution_id}


@router.post('/executions/{execution_id}/resource-lock/recovery-proposal')
def prepare_workflow_interruption_proposal(
    execution_id: str,
    body: InterruptionProposalRequest,
    request: Request,
    db=Depends(get_db_manager),
) -> Dict[str, Any]:
    """Issue a nonce-bound workflow-interruption-v2 challenge for an eligible stuck owner."""
    actor = load_actor(request, db)
    Resources(actor).require('execution', execution_id, 3)
    installation = body.installation.strip()
    if not installation:
        raise HTTPException(400, 'Installation identifier is required.')
    try:
        proposal = prepare_automatic_recovery(db, execution_id, installation)
    except RecoveryDenied as error:
        raise HTTPException(409, str(error)) from error
    return {
        'execution_id': execution_id,
        'installation': proposal['installation'],
        'protocol': proposal['protocol'],
        'issued': proposal['issued'],
        'challenge_nonce': proposal['nonce'],
        'snapshot_sha256': proposal['snapshot_sha256'],
        'tasks': proposal['tasks'],
        'proposal_json': json.dumps(proposal, sort_keys=True, separators=(',', ':'), allow_nan=False),
    }


@router.post('/executions/{execution_id}/resource-lock/reconcile')
def reconcile_workflow_interruption(
    execution_id: str,
    body: InterruptionReconcileRequest,
    request: Request,
    db=Depends(get_db_manager),
) -> Dict[str, Any]:
    """Settle an interrupted resource owner using a host-trusted Ed25519 monitor receipt."""
    actor = load_actor(request, db)
    Resources(actor).require('execution', execution_id, 3)
    if body.proposal is not None:
        proposal = body.proposal
    elif body.proposal_json:
        try:
            proposal = json.loads(body.proposal_json)
        except ValueError as error:
            raise HTTPException(400, 'Invalid proposal_json payload.') from error
        if not isinstance(proposal, dict):
            raise HTTPException(400, 'Invalid proposal_json payload.')
    else:
        raise HTTPException(400, 'Either proposal or proposal_json is required.')
    if proposal.get('execution') != execution_id:
        raise HTTPException(400, 'Recovery proposal execution does not match the requested execution.')
    public_key = _load_trusted_monitor_public_key()
    try:
        settled_status = settle_automatic_recovery(db, proposal, public_key, body.receipt)
    except (RecoveryDenied, InvalidSignature, ValueError, KeyError) as error:
        raise HTTPException(409, 'Signed interruption receipt was rejected or execution state changed.') from error
    return {'reconciled': True, 'execution_id': execution_id, 'status': settled_status}
