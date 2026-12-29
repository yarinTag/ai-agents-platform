"""HMAC-verified inbound webhook ingress for Jira and Linear ticketing bindings (/api/v1/ticketing-ingress)."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.dependencies import get_db_manager
from integrations.ticketing_connectors import (
    parse_jira_event,
    parse_linear_event,
    verify_jira_webhook_signature,
    verify_linear_webhook_signature,
)
from persistence import DatabaseManager
from storage import orchestrations as store
from workflows import orchestration_coordinator as coordinator

router = APIRouter()
MAX_BODY_BYTES = 65536
_BINDING_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def _env_key(binding_id: str) -> str:
    return re.sub(r'[^A-Za-z0-9]', '_', binding_id).upper()


def _load_db_binding(
    db: DatabaseManager,
    binding_id: str,
    provider: str,
    org_id: str | None = None,
) -> dict[str, Any]:
    """Read optional server-owned binding row if ticketing_bindings table exists."""
    with db._get_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ticketing_bindings'"
        ).fetchone()
        if not exists:
            return {}
        if org_id is not None:
            rows = conn.execute(
                'SELECT * FROM ticketing_bindings WHERE binding_id=? AND provider=? AND organization_id=?',
                (binding_id, provider, org_id),
            ).fetchall()
        else:
            rows = conn.execute(
                'SELECT * FROM ticketing_bindings WHERE binding_id=? AND provider=?',
                (binding_id, provider),
            ).fetchall()
        if len(rows) > 1:
            raise HTTPException(409, 'Ambiguous ticketing binding identifier.')
        return dict(rows[0]) if rows else {}


def _load_env_binding(binding_id: str) -> dict[str, str] | None:
    """Load a binding strictly from environment variables, or return None if unconfigured."""
    key = _env_key(binding_id)
    prefix = f'PLATFORM_TICKETING_BINDING_{key}_'
    raw_json_cfg = os.environ.get(f'{prefix}CONFIG', '').strip()
    env_secret = os.environ.get(f'{prefix}SECRET', '').strip()
    env_org = os.environ.get(f'{prefix}ORG_ID', '').strip()
    env_dept = os.environ.get(f'{prefix}DEPT_ID', '').strip()
    env_def = os.environ.get(f'{prefix}DEFINITION_ID', '').strip()
    if not (raw_json_cfg or env_secret or env_org or env_dept or env_def):
        return None
    env_cfg: dict[str, Any] = {}
    if raw_json_cfg:
        try:
            parsed = json.loads(raw_json_cfg)
            if isinstance(parsed, dict):
                env_cfg = parsed
        except ValueError:
            raise HTTPException(500, 'Invalid ticketing binding environment configuration.')
    return {
        'secret': str(env_secret or env_cfg.get('secret') or '').strip(),
        'organization_id': str(env_org or env_cfg.get('organization_id') or '').strip(),
        'department_id': str(env_dept or env_cfg.get('department_id') or '').strip(),
        'definition_id': str(env_def or env_cfg.get('definition_id') or '').strip(),
    }


def _resolve_binding(
    db: DatabaseManager,
    binding_id: str,
    provider: str,
    request: Request,
) -> dict[str, str]:
    if not _BINDING_ID_RE.fullmatch(binding_id):
        raise HTTPException(400, 'Invalid ticketing binding identifier.')

    actor = getattr(request.state, 'access_actor', None)
    scoped_org = actor.organization_id if actor is not None else None
    db_cfg = _load_db_binding(db, binding_id, provider, org_id=scoped_org)
    env_binding = _load_env_binding(binding_id)

    if env_binding is not None and db_cfg:
        raise HTTPException(409, 'Ambiguous ticketing binding configured in both environment and database.')
    if env_binding is not None:
        resolved = env_binding
    elif db_cfg:
        resolved = {
            'secret': str(db_cfg.get('webhook_secret') or db_cfg.get('secret') or '').strip(),
            'organization_id': str(db_cfg.get('organization_id') or '').strip(),
            'department_id': str(db_cfg.get('department_id') or '').strip(),
            'definition_id': str(db_cfg.get('definition_id') or '').strip(),
        }
    else:
        raise HTTPException(404, 'Ticketing binding not found.')

    secret = resolved['secret']
    org_id = resolved['organization_id']
    dept_id = resolved['department_id']
    definition_id = resolved['definition_id']

    if not secret:
        raise HTTPException(401, 'Ticketing webhook binding secret is not configured.')
    if not org_id or not dept_id or not definition_id:
        raise HTTPException(404, 'Ticketing binding scope is incomplete.')
    if actor is not None:
        if org_id != actor.organization_id:
            raise HTTPException(404, 'Ticketing binding not found in this organization.')
        actor.require(dept_id, 2)
    return resolved


async def _read_bounded_body(request: Request) -> bytes:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, 'Ticketing webhook payload exceeds request size limit.')
        raw.extend(chunk)
    return bytes(raw)


def _ingest_event(
    db: DatabaseManager,
    *,
    provider: str,
    binding_id: str,
    binding: dict[str, str],
    event_delivery_id: str | None,
    raw_body: bytes,
    payload: dict[str, Any],
    actor_id: str,
) -> JSONResponse:
    event = parse_jira_event(payload) if provider == 'jira' else parse_linear_event(payload)
    # HTTP delivery headers are unsigned in Jira/Linear webhooks; key deduplication off
    # the HMAC-verified body digest so changing headers cannot replay a signed payload.
    payload_sha256 = hashlib.sha256(raw_body).hexdigest()
    dedup_id = payload_sha256
    event = replace(event, delivery_id=dedup_id)

    org_id = binding['organization_id']
    dept_id = binding['department_id']
    definition_id = binding['definition_id']

    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            receipt, is_new = store.record_webhook_receipt(
                conn,
                org_id=org_id,
                dept_id=dept_id,
                binding_id=binding_id,
                provider=provider,
                delivery_id=dedup_id,
                payload_obj=payload,
                run_id=None,
            )
            if not is_new:
                conn.commit()
                return JSONResponse(
                    status_code=200,
                    content={'status': 'duplicate', 'delivery_id': dedup_id},
                )

            idempotency_key = f'{provider}:{binding_id}:{event.external_ticket_id}:{dedup_id}'
            run = coordinator.start_orchestration_run(
                conn,
                org_id=org_id,
                dept_id=dept_id,
                definition_id=definition_id,
                idempotency_key=idempotency_key,
                actor_id=actor_id,
                source_provider=provider,
                external_ticket_id=event.external_ticket_id,
                ticket_title=event.title,
                context={
                    'ticket_description': event.description,
                    'ticket_priority': event.priority,
                    'ticket_labels': list(event.labels),
                    'ticket_status': event.status,
                    'ticket_url': event.url,
                    'event_type': event.event_type,
                    'binding_id': binding_id,
                    'delivery_id': dedup_id,
                },
            )
            conn.execute(
                """UPDATE ticketing_webhook_receipts SET run_id=?
                   WHERE receipt_id=? AND organization_id=? AND department_id=?""",
                (run['run_id'], receipt['receipt_id'], org_id, dept_id),
            )
            receipt['run_id'] = run['run_id']
            conn.commit()
            return JSONResponse(
                status_code=201,
                content={'duplicate': False, 'receipt': receipt, 'run': run},
            )
        except Exception:
            conn.rollback()
            raise


@router.post('/jira/{binding_id}')
async def ingest_jira_webhook(
    binding_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    raw_body = await _read_bounded_body(request)
    binding = _resolve_binding(db, binding_id, 'jira', request)
    signature = request.headers.get('x-hub-signature') or request.headers.get('x-hub-signature-256')
    if not verify_jira_webhook_signature(raw_body, signature, binding['secret']):
        raise HTTPException(401, 'Invalid or missing Jira webhook signature.')
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(400, 'Invalid JSON webhook body.') from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, 'Webhook body must be a JSON object.')
    delivery_header = request.headers.get('x-atlassian-webhook-identifier') or request.headers.get('x-jira-delivery')
    actor = getattr(request.state, 'access_actor', None)
    try:
        return _ingest_event(
            db,
            provider='jira',
            binding_id=binding_id,
            binding=binding,
            event_delivery_id=delivery_header,
            raw_body=raw_body,
            payload=payload,
            actor_id=(actor.user_id if actor and actor.user_id else f'webhook:jira:{binding_id}'),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post('/linear/{binding_id}')
async def ingest_linear_webhook(
    binding_id: str,
    request: Request,
    db: DatabaseManager = Depends(get_db_manager),
):
    raw_body = await _read_bounded_body(request)
    binding = _resolve_binding(db, binding_id, 'linear', request)
    signature = request.headers.get('linear-signature')
    if not verify_linear_webhook_signature(raw_body, signature, binding['secret']):
        raise HTTPException(401, 'Invalid or missing Linear webhook signature.')
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(400, 'Invalid JSON webhook body.') from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, 'Webhook body must be a JSON object.')
    delivery_header = request.headers.get('linear-delivery')
    actor = getattr(request.state, 'access_actor', None)
    try:
        return _ingest_event(
            db,
            provider='linear',
            binding_id=binding_id,
            binding=binding,
            event_delivery_id=delivery_header,
            raw_body=raw_body,
            payload=payload,
            actor_id=(actor.user_id if actor and actor.user_id else f'webhook:linear:{binding_id}'),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
