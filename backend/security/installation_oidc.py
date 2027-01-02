"""Single-installation OIDC code flow. Trust comes exclusively from the host."""
import base64
import hashlib
import hmac
import http.client
import json
import secrets
import socket
import ssl
import time
from urllib.parse import urlencode, urlsplit

from deploy.oidc_profile import configured, profile, _unique
from storage.oidc_installation import require_current
from storage.postgres_oidc import PostgresIdentityStore
from .oidc_sso import verify_oidc_id_token
from .tokens import create_access_token, decode_access_token


def required(db):
    if configured() or isinstance(db, PostgresIdentityStore):
        return True
    with db._get_connection() as conn:
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='oidc_installation'").fetchone())


def check_identity(db, cfg):
    if isinstance(db, PostgresIdentityStore):
        return db.check_identity(cfg)
    with db._get_connection() as conn:
        return require_current(conn, cfg)


def begin(cfg):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    state = 'oidc.' + secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    cookie = create_access_token(dict(flow='oidc-code-v1', state=state, nonce=nonce, verifier=verifier,
                                      profile=cfg.digest()), expires_in_seconds=180)
    url = cfg.authorization_endpoint + '?' + urlencode(dict(response_type='code', client_id=cfg.client_id,
        redirect_uri=cfg.redirect_uri, scope='openid', nonce=nonce, state=state,
        code_challenge_method='S256', code_challenge=challenge))
    return url, cookie


def consume(db, cfg, cookie, state):
    flow = decode_access_token(cookie) if cookie else None
    now = int(time.time())
    if (not flow or flow.get('flow') != 'oidc-code-v1' or flow.get('profile') != cfg.digest()
            or not flow['iat'] <= now < flow['exp'] or not hmac.compare_digest(flow['state'], state)):
        raise ValueError('Invalid authorization flow.')
    if isinstance(db, PostgresIdentityStore):
        db.check_identity(cfg, state=(hashlib.sha256(state.encode()).hexdigest(), flow['exp']))
        return flow
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        require_current(conn, cfg)
        conn.execute('CREATE TABLE IF NOT EXISTS oidc_used_states (digest TEXT PRIMARY KEY, expires INTEGER NOT NULL)')
        conn.execute('DELETE FROM oidc_used_states WHERE expires < ?', (now - 3600,))
        if not conn.execute('INSERT OR IGNORE INTO oidc_used_states VALUES (?,?)',
                            (hashlib.sha256(state.encode()).hexdigest(), flow['exp'])).rowcount:
            raise ValueError('Expired authorization flow.')
        conn.commit()
    return flow


def exchange(cfg, flow, code):
    target = urlsplit(cfg.token_endpoint)
    context = ssl.create_default_context(cadata=cfg.ca_pem)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    body = urlencode(dict(grant_type='authorization_code', client_id=cfg.client_id, code=code,
                          redirect_uri=cfg.redirect_uri, code_verifier=flow['verifier']))
    with socket.create_connection((cfg.address, target.port or 443), timeout=8) as sock:
        with context.wrap_socket(sock, server_hostname=target.hostname) as secure:
            request = (f"POST {target.path or '/'} HTTP/1.1\r\nHost: {target.netloc}\r\n"
                       "Content-Type: application/x-www-form-urlencoded\r\nAccept: application/json\r\n"
                       f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}")
            secure.sendall(request.encode('ascii'))
            with http.client.HTTPResponse(secure) as response:
                response.begin()
                if response.status != 200 or response.headers.get_content_type() != 'application/json':
                    raise ValueError('Token endpoint refused exchange.')
                raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError('Oversized token response.')
    value = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError('Invalid token response.')
    return value.get('id_token')


def resolve(db, cfg, flow, token):
    if flow.get('profile') != cfg.digest():
        raise ValueError('Trust profile changed.')
    claims = verify_oidc_id_token(token, issuer=cfg.issuer, client_id=cfg.client_id, jwks=cfg.jwks,
                                  require_nonce=flow['nonce'], clock_skew_seconds=0)
    now = int(time.time())
    groups = claims.get('groups')
    user_id = cfg.subjects.get(claims['sub'])
    if (not user_id or not isinstance(groups, list) or not all(isinstance(g, str) for g in groups)
            or cfg.required_group not in groups or claims['iat'] < flow['iat'] - 30
            or now >= claims['exp'] or now >= flow['exp'] or cfg != profile()):
        raise ValueError('Identity binding unavailable.')
    user = db.get_user(user_id)
    if not user or user.organization_id != cfg.organization_id or user.status != 'ACTIVE':
        raise ValueError('Inactive identity.')
    end = check_identity(db, cfg)
    return user, min(int(claims['exp']), now + 900, end or now + 900)


def session_valid(claims, db):
    if not configured():
        return 'oidc_profile' not in claims and not required(db)
    try:
        cfg = profile()
        check_identity(db, cfg)
        return (claims.get('oidc_profile') == cfg.digest() and claims.get('org_id') == cfg.organization_id
                and claims.get('sub') in cfg.subjects.values()
                and claims.get('iat', 0) <= time.time() < claims.get('exp', 0))
    except (ValueError, OSError, TypeError):
        return False
