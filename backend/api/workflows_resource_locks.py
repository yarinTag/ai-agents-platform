"""Operator API for inspecting and reconciling workflow resource locks."""
import json
import os
from pathlib import Path
import stat
from typing import Any, Dict, Optional, Tuple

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
_MAX_MONITOR_CONFIG_BYTES = 65536


class InterruptionProposalRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    installation: str = Field(min_length=1, max_length=128)


class InterruptionReconcileRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    proposal: Optional[Dict[str, Any]] = None
    proposal_json: Optional[str] = None
    receipt: Dict[str, Any]


def _strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key.')
        result[key] = value
    return result


def _reject_constant(token):
    raise ValueError(f'Unsupported JSON constant {token!r}.')


def _read_regular_bytes(raw_path: str, *, max_bytes: int, label: str) -> bytes:
    path = Path(raw_path)
    if not path.is_absolute():
        raise HTTPException(409, f'Configured {label} path must be absolute.')
    try:
        info = os.lstat(path)
    except OSError as error:
        raise HTTPException(409, f'Configured {label} cannot be accessed.') from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise HTTPException(409, f'Configured {label} must be a regular non-symlink file.')
    if info.st_size > max_bytes:
        raise HTTPException(409, f'Configured {label} exceeds maximum allowed size.')
    try:
        return path.read_bytes()
    except OSError as error:
        raise HTTPException(409, f'Configured {label} cannot be read.') from error


def _validate_installation(value: str) -> str:
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > 128 or any(ord(ch) < 32 for ch in value)):
        raise HTTPException(400, 'Installation identifier must be a non-empty string without control characters.')
    return value


def _read_monitor_config() -> Optional[Dict[str, Any]]:
    config_path = os.environ.get('PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG', '').strip()
    if not config_path:
        return None
    raw = _read_regular_bytes(config_path, max_bytes=_MAX_MONITOR_CONFIG_BYTES, label='interruption monitor config')
    try:
        cfg = json.loads(raw.decode('utf-8'), object_pairs_hook=_strict_pairs, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as error:
        raise HTTPException(409, 'Configured interruption monitor config is not valid strict JSON.') from error
    if not isinstance(cfg, dict):
        raise HTTPException(409, 'Configured interruption monitor config must be a JSON object.')
    if 'installation' in cfg and cfg['installation'] is not None:
        inst = cfg['installation']
        if (not isinstance(inst, str) or not inst or inst != inst.strip()
                or len(inst) > 128 or any(ord(ch) < 32 for ch in inst)):
            raise HTTPException(409, 'Configured interruption monitor installation is invalid.')
    return cfg


def _load_configured_installation() -> Optional[str]:
    cfg = _read_monitor_config()
    if cfg is None:
        return None
    return cfg.get('installation')


def _load_trusted_monitor_settings() -> Tuple[bytes, Optional[str]]:
    """Load host-configured Ed25519 monitor public key and optional pinned installation."""
    key_file = os.environ.get('PLATFORM_WORKFLOW_INTERRUPTION_PUBLIC_KEY_FILE', '').strip()
    configured_installation: Optional[str] = None
    cfg = _read_monitor_config()
    if cfg is not None:
        configured_installation = cfg.get('installation')
        if not key_file and isinstance(cfg.get('public_key_file'), str):
            key_file = cfg['public_key_file'].strip()
    if not key_file:
        raise HTTPException(
            409,
            'No host-configured interruption monitor public key is available for reconciliation.',
        )
    raw = _read_regular_bytes(key_file, max_bytes=32, label='interruption monitor public key')
    if len(raw) != 32:
        raise HTTPException(409, 'Configured interruption monitor public key must be 32 raw Ed25519 bytes.')
    return raw, configured_installation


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
    selected_dept = scope.get('selected_department_id')
    if scope.get('is_org_admin'):
        if department_id:
            department_ids = [department_id]
        elif selected_dept:
            department_ids = [selected_dept]
        else:
            department_ids = None
    else:
        allowed = list(scope.get('department_ids') or [])
        if department_id:
            if department_id not in allowed:
                raise HTTPException(403, 'Not authorized to inspect resource locks in this department.')
            department_ids = [department_id]
        else:
            department_ids = allowed
    raw_locks, truncated = list_resource_locks(db, org_id, department_ids)
    locks = [item for item in raw_locks if resources.allows('execution', item['execution_id'], 1)]
    return {'locks': locks, 'truncated': truncated}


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
    installation = _validate_installation(body.installation)
    configured_installation = _load_configured_installation()
    if configured_installation is not None and installation != configured_installation:
        raise HTTPException(409, 'Requested installation does not match host interruption monitor configuration.')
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
    if body.proposal is not None and body.proposal_json is not None:
        raise HTTPException(400, 'Supply either proposal or proposal_json, not both.')
    if body.proposal is not None:
        proposal = body.proposal
    elif body.proposal_json:
        try:
            proposal = json.loads(
                body.proposal_json, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant
            )
        except ValueError as error:
            raise HTTPException(400, 'Invalid proposal_json payload.') from error
        if not isinstance(proposal, dict):
            raise HTTPException(400, 'Invalid proposal_json payload.')
    else:
        raise HTTPException(400, 'Either proposal or proposal_json is required.')
    if proposal.get('execution') != execution_id:
        raise HTTPException(400, 'Recovery proposal execution does not match the requested execution.')
    public_key, configured_installation = _load_trusted_monitor_settings()
    if configured_installation is not None and proposal.get('installation') != configured_installation:
        raise HTTPException(409, 'Proposal installation does not match host interruption monitor configuration.')
    actor_id = actor.user_id or actor.service or 'operator'
    try:
        settled_status = settle_automatic_recovery(
            db, proposal, public_key, body.receipt, operator_actor=actor_id
        )
    except (RecoveryDenied, InvalidSignature, ValueError, KeyError) as error:
        raise HTTPException(409, 'Signed interruption receipt was rejected or execution state changed.') from error
    return {'reconciled': True, 'execution_id': execution_id, 'status': settled_status}
