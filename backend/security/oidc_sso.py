"""Per-organization OIDC SSO config, offline/pinned-CA JWT verification, and JIT helper (AI-61)."""
from __future__ import annotations

import base64, hashlib, hmac, json, math, os, re, ssl, time, urllib.error, urllib.request, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, utils

from integrations.mcp_ssrf_guard import SSRFViolationError, validate_remote_mcp_url

ALLOWED_ALGORITHMS = frozenset({"RS256", "ES256"})
FORBIDDEN_HEADER_PARAMS = frozenset({"jwk", "jku", "x5u", "x5c"})
ROLE_RANKS: dict[str, int] = {"MEMBER": 1, "OPERATOR": 2, "MANAGER": 3, "ORG_ADMIN": 4}
DEFAULT_CLOCK_SKEW_SECONDS = 60
MAX_CLOCK_SKEW_SECONDS = 300
MAX_TOKEN_LENGTH = 16384
MAX_CA_BUNDLE_BYTES = 1024 * 1024
MAX_JWKS_BYTES = 256 * 1024
MIN_RSA_KEY_BITS = 2048
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_PRIVATE_KEY_MARKER = "PRIVATE KEY"


class OIDCVerificationError(PermissionError):
    """Raised when an OIDC configuration, token, claim, or provisioning check fails closed."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _b64url_decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment:
        raise OIDCVerificationError("Empty base64url segment in JWT or JWK.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        raise OIDCVerificationError("Malformed base64url encoding.")
    if len(segment) % 4 == 1:
        raise OIDCVerificationError("Invalid base64url length.")
    padded = segment + "=" * ((4 - len(segment) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise OIDCVerificationError("Malformed base64url encoding.") from exc


def _b64url_uint(value: Any, field_name: str) -> int:
    if not isinstance(value, str) or not value:
        raise OIDCVerificationError(f"Missing JWK integer parameter '{field_name}'.")
    raw = _b64url_decode(value)
    result = int.from_bytes(raw, "big", signed=False)
    if result <= 0:
        raise OIDCVerificationError(f"Invalid JWK integer parameter '{field_name}'.")
    return result


def _reject_non_finite(constant: str) -> None:
    raise OIDCVerificationError(f"Non-finite JSON constant {constant!r} is not allowed in JWT.")


def _is_numeric_claim(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_ca_bundle_pem(ca_bundle_pem: str | None) -> str | None:
    if ca_bundle_pem is None:
        return None
    cleaned = ca_bundle_pem.strip()
    if not cleaned:
        return None
    raw = cleaned.encode("utf-8")
    if len(raw) > MAX_CA_BUNDLE_BYTES:
        raise ValueError("CA bundle PEM exceeds maximum allowed size (1 MiB).")
    if _PRIVATE_KEY_MARKER in cleaned.upper():
        raise ValueError("CA bundle PEM must contain public certificates only, never private keys.")
    try:
        certs = x509.load_pem_x509_certificates(raw)
    except Exception as exc:
        raise ValueError("CA bundle PEM is not valid X.509 certificate PEM data.") from exc
    if not certs:
        raise ValueError("CA bundle PEM must contain at least one X.509 certificate.")
    return cleaned


def _normalize_allowed_domains(allowed_domains: list[str] | tuple[str, ...] | None) -> list[str]:
    if not allowed_domains:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for entry in allowed_domains:
        if not isinstance(entry, str):
            raise ValueError("Allowed domain entries must be strings.")
        domain = entry.strip().lower().lstrip("@")
        if not domain or not _DOMAIN_RE.match(domain):
            raise ValueError(f"Invalid allowed email domain: {entry!r}.")
        if domain not in seen:
            seen.add(domain)
            result.append(domain)
    return sorted(result)


def _normalize_group_role_map(group_role_map: dict[str, str] | None) -> dict[str, str]:
    if not group_role_map:
        return {}
    if not isinstance(group_role_map, dict):
        raise ValueError("group_role_map must be a JSON object mapping group names to roles.")
    normalized: dict[str, str] = {}
    for group, role in group_role_map.items():
        if not isinstance(group, str) or not group.strip():
            raise ValueError("OIDC group names must be non-empty strings.")
        if not isinstance(role, str) or role.strip().upper() not in ROLE_RANKS:
            raise ValueError(f"Unsupported mapped role {role!r}; allowed: {sorted(ROLE_RANKS)}.")
        normalized[group.strip()] = role.strip().upper()
    return dict(sorted(normalized.items()))


def install_oidc_sso(conn) -> None:
    """Idempotently install per-organization OIDC SSO configuration table."""
    conn.execute("""CREATE TABLE IF NOT EXISTS organization_oidc_configs (
        organization_id TEXT PRIMARY KEY,
        issuer TEXT NOT NULL,
        client_id TEXT NOT NULL,
        jwks_uri TEXT NOT NULL,
        ca_bundle_pem TEXT,
        group_role_map_json TEXT NOT NULL DEFAULT '{}',
        jit_provisioning_enabled INTEGER NOT NULL DEFAULT 0,
        allowed_domains_json TEXT NOT NULL DEFAULT '[]',
        enabled INTEGER NOT NULL DEFAULT 0,
        updated_by TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")


def validate_oidc_url(url: str, *, allowed_internal_hosts: tuple[str, ...] | list[str] = (), resolver=None) -> str:
    """Validate OIDC issuer or JWKS URI against HTTPS and SSRF restrictions."""
    return validate_remote_mcp_url(url, allowed_internal_hosts=allowed_internal_hosts, require_https=True, resolver=resolver)

def resolve_custom_ca_bundle(env_var: str = "PLATFORM_CUSTOM_CA_BUNDLE") -> str | None:
    """Validate PLATFORM_CUSTOM_CA_BUNDLE file path (exists, readable, valid PEM certs)."""
    raw_path = os.getenv(env_var, "").strip()
    if not raw_path:
        return None
    path = Path(raw_path)
    if not path.exists() or not path.is_file():
        raise ValueError(f"{env_var} must reference an existing regular file.")
    size = path.stat().st_size
    if size <= 0 or size > MAX_CA_BUNDLE_BYTES:
        raise ValueError(f"{env_var} file size must be between 1 byte and 1 MiB.")
    _validate_ca_bundle_pem(path.read_bytes().decode("utf-8", errors="strict"))
    ssl.create_default_context(cafile=str(path))
    return str(path)

def _row_to_config(row) -> dict[str, Any]:
    ca_pem = row["ca_bundle_pem"]
    if isinstance(ca_pem, str) and _PRIVATE_KEY_MARKER in ca_pem.upper():
        ca_pem = None
    return {
        "organization_id": row["organization_id"], "issuer": row["issuer"],
        "client_id": row["client_id"], "jwks_uri": row["jwks_uri"],
        "ca_bundle_pem": ca_pem, "has_ca_bundle": bool(ca_pem),
        "group_role_map": json.loads(row["group_role_map_json"] or "{}"),
        "jit_provisioning_enabled": bool(row["jit_provisioning_enabled"]),
        "allowed_domains": json.loads(row["allowed_domains_json"] or "[]"),
        "enabled": bool(row["enabled"]), "updated_by": row["updated_by"], "updated_at": row["updated_at"],
    }

def get_oidc_config(conn, organization_id: str) -> dict[str, Any] | None:
    """Read an organization's OIDC SSO configuration without exposing private keys."""
    install_oidc_sso(conn)
    row = conn.execute("SELECT * FROM organization_oidc_configs WHERE organization_id = ?", (organization_id,)).fetchone()
    return _row_to_config(row) if row else None


def save_oidc_config(
    conn,
    *,
    organization_id: str,
    issuer: str,
    client_id: str,
    jwks_uri: str,
    ca_bundle_pem: str | None = None,
    group_role_map: dict[str, str] | None = None,
    jit_provisioning_enabled: bool = False,
    allowed_domains: list[str] | tuple[str, ...] | None = None,
    enabled: bool = False,
    updated_by: str,
    allowed_internal_hosts: tuple[str, ...] | list[str] = (),
    resolver=None,
) -> dict[str, Any]:
    """Validate and upsert per-organization OIDC SSO configuration."""
    install_oidc_sso(conn)
    clean_org = (organization_id or "").strip()
    clean_client = (client_id or "").strip()
    clean_actor = (updated_by or "").strip() or "admin"
    if not clean_org:
        raise ValueError("organization_id is required.")
    if not clean_client or len(clean_client) > 256:
        raise ValueError("client_id must be a non-empty string up to 256 characters.")
    safe_issuer = validate_oidc_url(issuer, allowed_internal_hosts=allowed_internal_hosts, resolver=resolver)
    safe_jwks_uri = validate_oidc_url(jwks_uri, allowed_internal_hosts=allowed_internal_hosts, resolver=resolver)
    safe_ca = _validate_ca_bundle_pem(ca_bundle_pem)
    safe_map = _normalize_group_role_map(group_role_map)
    safe_domains = _normalize_allowed_domains(allowed_domains)
    updated_at = _utc_now_iso()
    conn.execute(
        """INSERT INTO organization_oidc_configs (
            organization_id, issuer, client_id, jwks_uri, ca_bundle_pem, group_role_map_json,
            jit_provisioning_enabled, allowed_domains_json, enabled, updated_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(organization_id) DO UPDATE SET
            issuer=excluded.issuer, client_id=excluded.client_id, jwks_uri=excluded.jwks_uri,
            ca_bundle_pem=excluded.ca_bundle_pem, group_role_map_json=excluded.group_role_map_json,
            jit_provisioning_enabled=excluded.jit_provisioning_enabled,
            allowed_domains_json=excluded.allowed_domains_json, enabled=excluded.enabled,
            updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
        (clean_org, safe_issuer, clean_client, safe_jwks_uri, safe_ca, json.dumps(safe_map, sort_keys=True),
         1 if jit_provisioning_enabled else 0, json.dumps(safe_domains), 1 if enabled else 0, clean_actor, updated_at),
    )
    saved = get_oidc_config(conn, clean_org)
    if saved is None:
        raise RuntimeError("Failed to read saved OIDC configuration.")
    return saved


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SSRFViolationError(f"Redirects are prohibited when fetching OIDC JWKS (HTTP {code}).")


def fetch_jwks(
    jwks_uri: str,
    *,
    ca_bundle_pem: str | None = None,
    ca_bundle_path: str | None = None,
    timeout_seconds: float = 10.0,
    allowed_internal_hosts: tuple[str, ...] | list[str] = (),
    resolver=None,
) -> dict[str, Any]:
    """Fetch remote JWKS over strict TLS 1.2+ with SSRF checks and optional pinned CA."""
    safe_uri = validate_oidc_url(jwks_uri, allowed_internal_hosts=allowed_internal_hosts, resolver=resolver)
    safe_pem = _validate_ca_bundle_pem(ca_bundle_pem)
    effective_ca_path = ca_bundle_path or (None if safe_pem else resolve_custom_ca_bundle())
    ctx = (ssl.create_default_context(cadata=safe_pem) if safe_pem
           else ssl.create_default_context(cafile=effective_ca_path) if effective_ca_path
           else ssl.create_default_context())
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
        _NoRedirectHandler(),
    )
    req = urllib.request.Request(safe_uri, headers={"Accept": "application/json"}, method="GET")
    try:
        with opener.open(req, timeout=max(1.0, min(float(timeout_seconds), 30.0))) as resp:
            raw = resp.read(MAX_JWKS_BYTES + 1)
    except SSRFViolationError:
        raise
    except (urllib.error.URLError, OSError, ssl.SSLError) as exc:
        raise OIDCVerificationError("Failed to retrieve JWKS from configured IdP endpoint.") from exc
    if len(raw) > MAX_JWKS_BYTES:
        raise OIDCVerificationError("JWKS response exceeds maximum allowed size.")
    try:
        jwks = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OIDCVerificationError("JWKS response is not valid JSON.") from exc
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise OIDCVerificationError("JWKS document must contain a 'keys' list.")
    return jwks


def _load_jwk_public_key(jwk: dict[str, Any], expected_alg: str):
    use = jwk.get("use")
    if use is not None and use != "sig":
        raise OIDCVerificationError("Selected JWK is not designated for signature verification.")
    jwk_alg = jwk.get("alg")
    if jwk_alg is not None and jwk_alg != expected_alg:
        raise OIDCVerificationError("Selected JWK algorithm does not match token header.")
    kty = jwk.get("kty")
    if expected_alg == "RS256":
        if kty != "RSA":
            raise OIDCVerificationError("RS256 requires an RSA public key in JWKS.")
        n = _b64url_uint(jwk.get("n"), "n")
        e = _b64url_uint(jwk.get("e"), "e")
        pub = rsa.RSAPublicNumbers(e, n).public_key()
        if pub.key_size < MIN_RSA_KEY_BITS:
            raise OIDCVerificationError(f"RSA key must be at least {MIN_RSA_KEY_BITS} bits.")
        return pub
    if expected_alg == "ES256":
        if kty != "EC" or jwk.get("crv") != "P-256":
            raise OIDCVerificationError("ES256 requires an EC P-256 public key in JWKS.")
        x = _b64url_uint(jwk.get("x"), "x")
        y = _b64url_uint(jwk.get("y"), "y")
        try:
            return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        except ValueError as exc:
            raise OIDCVerificationError("Invalid EC P-256 coordinates in JWK.") from exc
    raise OIDCVerificationError(f"Unsupported OIDC signing algorithm: {expected_alg!r}.")


def _select_jwk(jwks: dict[str, Any], kid: str | None, alg: str) -> dict[str, Any]:
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list) or not jwks["keys"]:
        raise OIDCVerificationError("JWKS must contain at least one public key.")
    expected_kty = "RSA" if alg == "RS256" else "EC"
    keys = [k for k in jwks["keys"] if isinstance(k, dict)]
    if kid is not None:
        matches = [k for k in keys if k.get("kid") == kid]
        if len(matches) != 1:
            raise OIDCVerificationError(f"Unable to locate unique JWK for kid '{kid}'.")
        return matches[0]
    candidates = [k for k in keys if k.get("kty") == expected_kty and k.get("use", "sig") == "sig" and k.get("alg", alg) == alg]
    if len(candidates) != 1:
        raise OIDCVerificationError("JWT lacks 'kid' and JWKS does not contain a unique matching key.")
    return candidates[0]


def verify_oidc_id_token(
    token: str, *, jwks: dict[str, Any], issuer: str, client_id: str,
    clock_skew_seconds: int = DEFAULT_CLOCK_SKEW_SECONDS, now: float | None = None,
    require_nonce: str | None = None,
) -> dict[str, Any]:
    """Verify an OIDC ID token using strict RS256/ES256 allowlist and pinned JWKS."""
    if not isinstance(token, str) or not token.strip() or len(token) > MAX_TOKEN_LENGTH:
        raise OIDCVerificationError("ID token must be a non-empty string within length limits.")
    parts = token.strip().split(".")
    if len(parts) != 3 or not all(parts):
        raise OIDCVerificationError("Malformed JWT structure; expected 3 dot-separated segments.")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"), parse_constant=_reject_non_finite)
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"), parse_constant=_reject_non_finite)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OIDCVerificationError("Malformed JWT JSON header or payload.") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise OIDCVerificationError("JWT header and payload must be JSON objects.")
    embedded = FORBIDDEN_HEADER_PARAMS.intersection(header.keys())
    if embedded:
        raise OIDCVerificationError(f"Disallowed embedded key header parameters: {sorted(embedded)}.")
    alg = header.get("alg")
    if not isinstance(alg, str) or alg not in ALLOWED_ALGORITHMS:
        raise OIDCVerificationError(
            f"Disallowed JWT algorithm {alg!r}; only {sorted(ALLOWED_ALGORITHMS)} are accepted."
        )
    kid = header.get("kid")
    if kid is not None and (not isinstance(kid, str) or not kid.strip()):
        raise OIDCVerificationError("JWT 'kid' header must be a non-empty string when present.")
    jwk = _select_jwk(jwks, kid, alg)
    public_key = _load_jwk_public_key(jwk, alg)
    signature = _b64url_decode(sig_b64)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        if alg == "RS256":
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        else:
            if len(signature) != 64:
                raise OIDCVerificationError("ES256 signature must be 64 raw bytes (r || s).")
            r = int.from_bytes(signature[:32], "big", signed=False)
            s = int.from_bytes(signature[32:], "big", signed=False)
            der_sig = utils.encode_dss_signature(r, s)
            public_key.verify(der_sig, signing_input, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise OIDCVerificationError("ID token signature verification failed.") from exc

    if payload.get("iss") != issuer:
        raise OIDCVerificationError("ID token issuer mismatch.")
    aud = payload.get("aud")
    if isinstance(aud, str):
        aud_list = [aud]
    elif isinstance(aud, list) and aud and all(isinstance(a, str) for a in aud):
        aud_list = aud
    else:
        raise OIDCVerificationError("ID token 'aud' claim is missing or invalid.")
    if client_id not in aud_list:
        raise OIDCVerificationError("ID token audience does not match configured client_id.")
    azp = payload.get("azp")
    if (len(aud_list) > 1 or azp is not None) and azp != client_id:
        raise OIDCVerificationError("ID token 'azp' claim does not match configured client_id.")

    current = time.time() if now is None else float(now)
    skew = max(0, min(int(clock_skew_seconds), MAX_CLOCK_SKEW_SECONDS))
    exp = payload.get("exp")
    if not _is_numeric_claim(exp) or current > float(exp) + skew:
        raise OIDCVerificationError("ID token has expired or is missing numeric 'exp'.")
    iat = payload.get("iat")
    if not _is_numeric_claim(iat) or float(iat) > current + skew:
        raise OIDCVerificationError("ID token 'iat' claim is missing or in the future.")
    if "nbf" in payload:
        nbf = payload["nbf"]
        if not _is_numeric_claim(nbf) or float(nbf) > current + skew:
            raise OIDCVerificationError("ID token is not yet valid ('nbf').")
    if require_nonce is not None:
        token_nonce = payload.get("nonce")
        if (
            not isinstance(token_nonce, str)
            or not isinstance(require_nonce, str)
            or not hmac.compare_digest(token_nonce.encode("utf-8"), require_nonce.encode("utf-8"))
        ):
            raise OIDCVerificationError("ID token nonce mismatch.")
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise OIDCVerificationError("ID token is missing a valid 'sub' claim.")
    return payload


def map_groups_to_role(
    groups: list[str] | tuple[str, ...], group_role_map: dict[str, str], *, default_role: str | None = "MEMBER",
) -> str:
    """Map IdP groups to the highest authorized platform role, failing closed otherwise."""
    if default_role is not None and default_role not in ROLE_RANKS:
        raise ValueError(f"Unsupported default_role: {default_role!r}.")
    best_role, best_rank = None, 0
    for group in groups or ():
        if not isinstance(group, str) or not group.strip():
            continue
        candidate = group_role_map.get(group.strip())
        if not isinstance(candidate, str):
            continue
        normalized = candidate.strip().upper()
        rank = ROLE_RANKS.get(normalized, 0)
        if rank > best_rank:
            best_rank, best_role = rank, normalized
    if best_role is not None:
        return best_role
    if default_role is None:
        raise OIDCVerificationError("No IdP group maps to an authorized platform role.")
    return default_role

def email_domain_allowed(email: str, allowed_domains: list[str] | tuple[str, ...]) -> bool:
    """Return True when email matches an exact allowed domain or subdomain."""
    clean = (email or "").strip().lower()
    if "@" not in clean or any(ch.isspace() for ch in clean):
        return False
    domain = clean.rsplit("@", 1)[1]
    return bool(domain and allowed_domains and any(domain == d or domain.endswith(f".{d}") for d in allowed_domains))

def provision_or_resolve_oidc_user(
    db, *, organization_id: str, claims: dict[str, Any], config: dict[str, Any], default_role: str | None = "MEMBER",
) -> dict[str, Any]:
    """Resolve an active org user or JIT-provision under domain and flag controls."""
    if not bool(config.get("enabled")):
        raise OIDCVerificationError("OIDC SSO is disabled for this organization.")
    email = str(claims.get("email") or "").strip().lower()
    if "@" not in email or any(ch.isspace() for ch in email):
        raise OIDCVerificationError("ID token is missing a valid 'email' claim.")
    if claims.get("email_verified") is not True:
        raise OIDCVerificationError("OIDC email claim is not verified by the identity provider.")
    allowed_domains = list(config.get("allowed_domains") or ())
    if allowed_domains and not email_domain_allowed(email, allowed_domains):
        raise OIDCVerificationError(f"Email domain for '{email}' is not permitted for this organization.")
    groups = claims.get("groups") if isinstance(claims.get("groups"), list) else []
    mapped_role = map_groups_to_role(groups, config.get("group_role_map") or {}, default_role=default_role)
    existing = db.get_user_by_email(email)
    if existing is not None:
        if existing.organization_id != organization_id:
            raise OIDCVerificationError("User email belongs to a different organization.")
        if existing.status != "ACTIVE":
            raise OIDCVerificationError(f"User account is {existing.status}.")
        return {"user": existing, "role": existing.role, "mapped_role": mapped_role, "provisioned": False}
    if not config.get("jit_provisioning_enabled"):
        raise OIDCVerificationError("JIT provisioning is disabled for this organization.")
    if not allowed_domains:
        raise OIDCVerificationError("JIT provisioning requires explicit allowed_domains.")
    full_name = str(claims.get("name") or email.split("@", 1)[0]).strip()[:120] or email.split("@", 1)[0]
    user = db.create_user(
        id=f"usr_{uuid.uuid4().hex[:12]}", organization_id=organization_id, email=email,
        full_name=full_name, role=mapped_role, status="ACTIVE", password_hash=None,
    )
    return {"user": user, "role": user.role, "mapped_role": mapped_role, "provisioned": True}
