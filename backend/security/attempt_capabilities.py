"""Short-lived, HMAC-signed, attempt-scoped capability tokens with immediate revocation (AI-59)."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid
from typing import Any


class AttemptCapabilityError(PermissionError):
    """Raised when an attempt capability token is missing, invalid, expired, revoked, or out of scope."""


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def _sign(payload_b64: str, secret_key: str) -> str:
    if not secret_key or len(secret_key) < 16:
        raise ValueError('A server-owned signing secret of at least 16 characters is required.')
    return hmac.new(secret_key.encode('utf-8'), payload_b64.encode('ascii'), hashlib.sha256).hexdigest()


def install_attempt_capabilities(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS attempt_capability_tokens (
        token_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL,
        department_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        capabilities_json TEXT NOT NULL,
        issued_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        revoke_reason TEXT
    )""")
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_attempt_cap_lookup ON attempt_capability_tokens(organization_id, attempt_id)'
    )


def mint_attempt_token(
    conn,
    *,
    org_id: str,
    dept_id: str,
    execution_id: str,
    attempt_id: str,
    capabilities: list[str] | tuple[str, ...],
    secret_key: str,
    ttl_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Mint a short-lived signed capability token bound to one exact attempt."""
    install_attempt_capabilities(conn)
    caps = sorted({c.strip() for c in capabilities if isinstance(c, str) and c.strip()})
    if not caps:
        raise ValueError('At least one explicit capability is required.')
    issued = _utc_now(now)
    expires = issued + timedelta(seconds=max(10, min(ttl_seconds, 3600)))
    token_id = 'cap_' + uuid.uuid4().hex
    payload = {
        'tid': token_id,
        'org': org_id,
        'dept': dept_id,
        'exec': execution_id,
        'att': attempt_id,
        'caps': caps,
        'exp': int(expires.timestamp()),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    b64 = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    sig = _sign(b64, secret_key)
    conn.execute(
        """INSERT INTO attempt_capability_tokens (
            token_id, organization_id, department_id, execution_id, attempt_id,
            capabilities_json, issued_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (token_id, org_id, dept_id, execution_id, attempt_id, json.dumps(caps), issued.isoformat(), expires.isoformat()),
    )
    return {
        'token_id': token_id,
        'token': f'{b64}.{sig}',
        'expires_at': expires.isoformat(),
        'capabilities': caps,
    }


def verify_attempt_token(
    conn,
    token: str,
    *,
    required_capability: str,
    secret_key: str,
    expected_org_id: str | None = None,
    expected_attempt_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fail-closed verification of signature, TTL, revocation status, scope and capability."""
    install_attempt_capabilities(conn)
    if not isinstance(token, str) or '.' not in token:
        raise AttemptCapabilityError('Malformed attempt capability token.')
    parts = token.split('.')
    if len(parts) != 2:
        raise AttemptCapabilityError('Malformed attempt capability token.')
    b64, sig = parts
    expected_sig = _sign(b64, secret_key)
    if not hmac.compare_digest(sig, expected_sig):
        raise AttemptCapabilityError('Invalid attempt capability signature.')
    padded = b64 + '=' * ((4 - len(b64) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
    except Exception as exc:
        raise AttemptCapabilityError('Corrupted attempt capability payload.') from exc

    current = _utc_now(now)
    if int(payload.get('exp', 0)) <= int(current.timestamp()):
        raise AttemptCapabilityError('Attempt capability token has expired.')

    token_id = payload.get('tid')
    row = conn.execute('SELECT * FROM attempt_capability_tokens WHERE token_id=?', (token_id,)).fetchone()
    if not row:
        raise AttemptCapabilityError('Attempt capability token is unrecognized.')
    if row['revoked_at'] is not None:
        raise AttemptCapabilityError('Attempt capability token has been revoked.')
    if (row['organization_id'] != payload.get('org') or row['attempt_id'] != payload.get('att')
            or row['department_id'] != payload.get('dept') or row['execution_id'] != payload.get('exec')
            or json.loads(row['capabilities_json']) != payload.get('caps')
            or int(datetime.fromisoformat(row['expires_at']).timestamp()) != payload['exp']):
        raise AttemptCapabilityError('Attempt capability token binding mismatch.')
    if expected_org_id and row['organization_id'] != expected_org_id:
        raise AttemptCapabilityError('Cross-organization attempt capability token denied.')
    if expected_attempt_id and row['attempt_id'] != expected_attempt_id:
        raise AttemptCapabilityError('Cross-attempt capability token denied.')
    caps = json.loads(row['capabilities_json'])
    if required_capability not in caps:
        raise AttemptCapabilityError(f'Capability "{required_capability}" is not granted to this attempt.')
    return {
        'token_id': token_id,
        'organization_id': row['organization_id'],
        'department_id': row['department_id'],
        'execution_id': row['execution_id'],
        'attempt_id': row['attempt_id'],
        'capabilities': caps,
    }


def revoke_attempt_tokens(conn, *, org_id: str, attempt_id: str, reason: str = 'attempt_terminated') -> int:
    """Immediately revoke all active capability tokens for an attempt (cancel/timeout/cleanup)."""
    install_attempt_capabilities(conn)
    now_iso = _utc_now().isoformat()
    cur = conn.execute(
        """UPDATE attempt_capability_tokens
           SET revoked_at=COALESCE(revoked_at, ?), revoke_reason=COALESCE(revoke_reason, ?)
           WHERE organization_id=? AND attempt_id=? AND revoked_at IS NULL""",
        (now_iso, reason[:256], org_id, attempt_id),
    )
    return cur.rowcount
