"""Integration tests for OIDC SSO (AI-61), Helm chart hardening (AI-66), and Air-Gap bundles (AI-67)."""
from __future__ import annotations

import base64
import datetime
import json
import os
from pathlib import Path
import time
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa, utils
from cryptography.x509.oid import NameOID
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import hashlib
import hmac
import pytest
import yaml

from backend.api.oidc_sso_api import router as oidc_router
from backend.dependencies import get_db_manager
from backend.security import oidc_sso
from backend.security.auth import authenticate_request
from backend.security.tokens import create_access_token
from deploy.airgap.build_airgap_bundle import BundleBuildError, build_airgap_bundle
from deploy.airgap.verify_airgap_bundle import BundleVerificationError, verify_airgap_bundle
from integrations.mcp_ssrf_guard import SSRFViolationError
from persistence import DatabaseManager

REPO_ROOT = Path(__file__).resolve().parents[1]
CHART_DIR = REPO_ROOT / "deploy" / "helm" / "ai-agents-platform"


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _uint_b64u(value: int) -> str:
    byte_len = max(1, (value.bit_length() + 7) // 8)
    return _b64u(value.to_bytes(byte_len, "big"))


def _rsa_keypair_and_jwks(kid: str = "rsa-key-1"):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _uint_b64u(nums.n),
        "e": _uint_b64u(nums.e),
    }
    return priv, {"keys": [jwk]}


def _ec_keypair_and_jwks(kid: str = "ec-key-1"):
    priv = ec.generate_private_key(ec.SECP256R1())
    nums = priv.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "kid": kid,
        "use": "sig",
        "alg": "ES256",
        "x": _b64u(nums.x.to_bytes(32, "big")),
        "y": _b64u(nums.y.to_bytes(32, "big")),
    }
    return priv, {"keys": [jwk]}


def _sign_rs256(priv, header: dict, payload: dict) -> str:
    h = _b64u(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = priv.sign(f"{h}.{p}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{h}.{p}.{_b64u(sig)}"


def _sign_es256(priv, header: dict, payload: dict) -> str:
    h = _b64u(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    der = priv.sign(f"{h}.{p}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"{h}.{p}.{_b64u(raw_sig)}"


def _self_signed_ca_pem() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Internal Test CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM)


def _ed25519_pems() -> tuple[bytes, bytes]:
    priv = ed25519.Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv_pem, pub_pem


def _seed_org_and_users(tmp_path: Path):
    db = DatabaseManager(str(tmp_path / "oidc_test.db"))
    org = db.create_organization(id=f"org_{uuid.uuid4().hex[:8]}", name="Acme Corp", slug="acme", domain="acme.example")
    admin = db.create_user(
        id=f"usr_{uuid.uuid4().hex[:8]}",
        organization_id=org.id,
        email="admin@acme.example",
        full_name="Acme Admin",
        role="ORG_ADMIN",
        status="ACTIVE",
        password_hash=None,
    )
    member = db.create_user(
        id=f"usr_{uuid.uuid4().hex[:8]}",
        organization_id=org.id,
        email="member@acme.example",
        full_name="Acme Member",
        role="MEMBER",
        status="ACTIVE",
        password_hash=None,
    )
    return db, org, admin, member


def test_oidc_token_verification_rs256_es256_and_rejections():
    now = int(time.time())
    issuer = "https://93.184.216.34/oidc"
    client_id = "platform-web"
    rsa_priv, rsa_jwks = _rsa_keypair_and_jwks("rsa-1")
    ec_priv, ec_jwks = _ec_keypair_and_jwks("ec-1")

    valid_payload = {
        "iss": issuer,
        "aud": client_id,
        "sub": "user-123",
        "email": "alice@acme.example",
        "email_verified": True,
        "iat": now - 10,
        "nbf": now - 5,
        "exp": now + 300,
        "groups": ["devs", "ops"],
    }
    rs_token = _sign_rs256(rsa_priv, {"alg": "RS256", "typ": "JWT", "kid": "rsa-1"}, valid_payload)
    claims = oidc_sso.verify_oidc_id_token(rs_token, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)
    assert claims["sub"] == "user-123"

    es_token = _sign_es256(ec_priv, {"alg": "ES256", "typ": "JWT", "kid": "ec-1"}, valid_payload)
    es_claims = oidc_sso.verify_oidc_id_token(es_token, jwks=ec_jwks, issuer=issuer, client_id=client_id, now=now)
    assert es_claims["email"] == "alice@acme.example"

    expired = _sign_rs256(rsa_priv, {"alg": "RS256", "kid": "rsa-1"}, {**valid_payload, "exp": now - 120})
    with pytest.raises(oidc_sso.OIDCVerificationError, match="expired"):
        oidc_sso.verify_oidc_id_token(expired, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)

    wrong_aud = _sign_rs256(rsa_priv, {"alg": "RS256", "kid": "rsa-1"}, {**valid_payload, "aud": "other-app"})
    with pytest.raises(oidc_sso.OIDCVerificationError, match="audience"):
        oidc_sso.verify_oidc_id_token(wrong_aud, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)

    # Explicit alg: none rejection
    h_none = _b64u(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    p_none = _b64u(json.dumps(valid_payload).encode("utf-8"))
    with pytest.raises(oidc_sso.OIDCVerificationError, match="Disallowed JWT algorithm"):
        oidc_sso.verify_oidc_id_token(f"{h_none}.{p_none}.sig", jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)

    # Explicit HS256 algorithm confusion rejection (signed using RSA public key PEM)
    rsa_pub_pem = rsa_priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    h_hs = _b64u(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "rsa-1"}).encode("utf-8"))
    mac = hmac.new(rsa_pub_pem, f"{h_hs}.{p_none}".encode("ascii"), hashlib.sha256).digest()
    hs_token = f"{h_hs}.{p_none}.{_b64u(mac)}"
    with pytest.raises(oidc_sso.OIDCVerificationError, match="Disallowed JWT algorithm"):
        oidc_sso.verify_oidc_id_token(hs_token, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)

    # Non-base64url character and non-finite JSON constant rejections + UTF-8 nonce check
    with pytest.raises(oidc_sso.OIDCVerificationError, match="Malformed base64url"):
        oidc_sso.verify_oidc_id_token(f"{h_none}+.{p_none}.sig", jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)
    bad_nan = _b64u(b'{"alg":"RS256","kid":"rsa-1","x":NaN}')
    with pytest.raises(oidc_sso.OIDCVerificationError, match="Non-finite"):
        oidc_sso.verify_oidc_id_token(f"{bad_nan}.{p_none}.sig", jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now)
    assert oidc_sso._is_numeric_claim(float("nan")) is False
    assert oidc_sso._is_numeric_claim(float("inf")) is False
    nonce_tok = _sign_rs256(rsa_priv, {"alg": "RS256", "kid": "rsa-1"}, {**valid_payload, "nonce": "n-\u00e9"})
    assert oidc_sso.verify_oidc_id_token(nonce_tok, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now, require_nonce="n-\u00e9")["sub"] == "user-123"
    with pytest.raises(oidc_sso.OIDCVerificationError, match="nonce"):
        oidc_sso.verify_oidc_id_token(nonce_tok, jwks=rsa_jwks, issuer=issuer, client_id=client_id, now=now, require_nonce="wrong")


def test_group_mapping_ssrf_ca_bundle_and_jit_provisioning(tmp_path: Path, monkeypatch):
    role_map = {"platform-admins": "ORG_ADMIN", "managers": "MANAGER", "ops": "OPERATOR", "bad": "SUPERUSER"}
    assert oidc_sso.map_groups_to_role(["ops", "platform-admins"], role_map) == "ORG_ADMIN"
    assert oidc_sso.map_groups_to_role(["bad", "unknown"], role_map) == "MEMBER"
    with pytest.raises(oidc_sso.OIDCVerificationError):
        oidc_sso.map_groups_to_role(["unmapped"], role_map, default_role=None)

    for bad_url in (
        "http://93.184.216.34/oidc",
        "https://10.0.0.5/jwks",
        "https://127.0.0.1/jwks",
        "https://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(SSRFViolationError):
            oidc_sso.validate_oidc_url(bad_url)

    ca_path = tmp_path / "ca.pem"
    ca_path.write_bytes(_self_signed_ca_pem())
    monkeypatch.setenv("PLATFORM_CUSTOM_CA_BUNDLE", str(ca_path))
    assert oidc_sso.resolve_custom_ca_bundle() == str(ca_path)

    bad_ca = tmp_path / "bad.pem"
    bad_ca.write_text("not a pem certificate", encoding="utf-8")
    monkeypatch.setenv("PLATFORM_CUSTOM_CA_BUNDLE", str(bad_ca))
    with pytest.raises(ValueError):
        oidc_sso.resolve_custom_ca_bundle()

    monkeypatch.setenv("PLATFORM_CUSTOM_CA_BUNDLE", str(tmp_path / "missing.pem"))
    with pytest.raises(ValueError):
        oidc_sso.resolve_custom_ca_bundle()

    db, org, _, _ = _seed_org_and_users(tmp_path)
    cfg = {
        "enabled": True,
        "group_role_map": {"eng-managers": "MANAGER"},
        "jit_provisioning_enabled": True,
        "allowed_domains": ["acme.example"],
    }
    res = oidc_sso.provision_or_resolve_oidc_user(
        db,
        organization_id=org.id,
        claims={"email": "new@acme.example", "email_verified": True, "name": "New Hire", "groups": ["eng-managers"]},
        config=cfg,
    )
    assert res["provisioned"] is True
    assert res["role"] == "MANAGER"
    assert res["user"].password_hash is None

    with pytest.raises(oidc_sso.OIDCVerificationError, match="OIDC SSO is disabled"):
        oidc_sso.provision_or_resolve_oidc_user(
            db, organization_id=org.id,
            claims={"email": "new@acme.example", "email_verified": True},
            config={**cfg, "enabled": False},
        )
    for bad_verified in (None, False, 0, "true", "false"):
        with pytest.raises(oidc_sso.OIDCVerificationError, match="not verified"):
            oidc_sso.provision_or_resolve_oidc_user(
                db, organization_id=org.id,
                claims={"email": "new@acme.example", "email_verified": bad_verified},
                config=cfg,
            )

    with pytest.raises(oidc_sso.OIDCVerificationError, match="domain"):
        oidc_sso.provision_or_resolve_oidc_user(
            db,
            organization_id=org.id,
            claims={"email": "outsider@evil.example", "email_verified": True, "groups": ["eng-managers"]},
            config=cfg,
        )

    with pytest.raises(oidc_sso.OIDCVerificationError, match="JIT provisioning is disabled"):
        oidc_sso.provision_or_resolve_oidc_user(
            db,
            organization_id=org.id,
            claims={"email": "disabled@acme.example", "email_verified": True, "groups": []},
            config={**cfg, "jit_provisioning_enabled": False},
        )


def test_oidc_sso_api_rbac_ssrf_and_verify_token(tmp_path: Path):
    db, org, admin, member = _seed_org_and_users(tmp_path)
    app = FastAPI()
    app.dependency_overrides[get_db_manager] = lambda: db
    app.include_router(oidc_router, prefix="/api/v1/oidc", dependencies=[Depends(authenticate_request)])
    client = TestClient(app)

    admin_tok = create_access_token({"sub": admin.id, "org_id": org.id, "role": admin.role, "email": admin.email})
    member_tok = create_access_token({"sub": member.id, "org_id": org.id, "role": member.role, "email": member.email})
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}
    member_hdr = {"Authorization": f"Bearer {member_tok}"}

    assert client.get("/api/v1/oidc/config").status_code == 401
    assert client.get("/api/v1/oidc/config", headers=member_hdr).status_code == 403

    # SSRF rejections via API
    for bad_jwks in ("http://93.184.216.34/jwks", "https://10.1.2.3/jwks"):
        resp = client.put(
            "/api/v1/oidc/config",
            headers=admin_hdr,
            json={"issuer": "https://93.184.216.34/oidc", "client_id": "cid", "jwks_uri": bad_jwks},
        )
        assert resp.status_code == 400

    ca_pem = _self_signed_ca_pem().decode("ascii")
    put_resp = client.put(
        "/api/v1/oidc/config",
        headers=admin_hdr,
        json={
            "issuer": "https://93.184.216.34/oidc",
            "client_id": "platform-web",
            "jwks_uri": "https://93.184.216.34/jwks",
            "ca_bundle_pem": ca_pem,
            "group_role_map": {"admins": "ORG_ADMIN"},
            "jit_provisioning_enabled": True,
            "allowed_domains": ["acme.example"],
            "enabled": True,
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["configured"] is True

    get_resp = client.get("/api/v1/oidc/config", headers=admin_hdr)
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["issuer"] == "https://93.184.216.34/oidc"
    assert "PRIVATE KEY" not in json.dumps(body).upper()

    rsa_priv, rsa_jwks = _rsa_keypair_and_jwks("api-rsa-1")
    now = int(time.time())
    good_tok = _sign_rs256(
        rsa_priv,
        {"alg": "RS256", "kid": "api-rsa-1"},
        {
            "iss": "https://93.184.216.34/oidc",
            "aud": "platform-web",
            "sub": "sso-u1",
            "email": "sso@acme.example",
            "email_verified": True,
            "iat": now - 5,
            "exp": now + 300,
            "groups": ["admins"],
        },
    )
    verify_ok = client.post("/api/v1/oidc/verify-token", headers=admin_hdr, json={"id_token": good_tok, "jwks": rsa_jwks})
    assert verify_ok.status_code == 200
    assert verify_ok.json()["valid"] is True
    assert verify_ok.json()["mapped_role"] == "ORG_ADMIN"
    assert verify_ok.json()["jwks_source"] == "supplied"

    bad_verify = client.post(
        "/api/v1/oidc/verify-token",
        headers=admin_hdr,
        json={"id_token": good_tok[:-4] + "AAAA", "jwks": rsa_jwks},
    )
    assert bad_verify.status_code == 401


def test_helm_chart_structure_and_security_context():
    chart = yaml.safe_load((CHART_DIR / "Chart.yaml").read_text(encoding="utf-8"))
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text(encoding="utf-8"))

    assert chart["apiVersion"] == "v2"
    assert chart["name"] == "ai-agents-platform"
    assert values["serviceAccount"]["automountServiceAccountToken"] is False
    assert values["podSecurityContext"]["runAsNonRoot"] is True
    assert values["podSecurityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert values["securityContext"]["allowPrivilegeEscalation"] is False
    assert values["securityContext"]["readOnlyRootFilesystem"] is True
    assert values["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert values["networkPolicy"]["enabled"] is True
    assert values["pdb"]["minAvailable"] == 1

    for name in ("api-deployment.yaml", "worker-deployment.yaml", "dashboard-deployment.yaml"):
        text = (CHART_DIR / "templates" / name).read_text(encoding="utf-8")
        assert "runAsNonRoot: true" in text
        assert "readOnlyRootFilesystem: true" in text
        assert "allowPrivilegeEscalation: false" in text
        assert "type: RuntimeDefault" in text
        assert "automountServiceAccountToken: false" in text
        assert "resources:" in text
        assert ".image.digest" in text
        if name in ("api-deployment.yaml", "worker-deployment.yaml"):
            assert "DATABASE_URL" not in text
            assert "PLATFORM_STORAGE_BACKEND_CONFIG" in text
            assert "PLATFORM_TENANT_STORAGE_ROOT" in text
            assert "/var/lib/agents-platform" in text

    netpol = (CHART_DIR / "templates" / "networkpolicy.yaml").read_text(encoding="utf-8")
    assert "kind: NetworkPolicy" in netpol
    assert "egress: []" in netpol
    assert "ingress: []" in netpol
    assert "allow-dashboard-egress" in netpol
    assert "allow-backend-egress" in netpol
    assert "allow-dashboard-ingress" in netpol
    assert "allow-api-ingress" in netpol
    assert "dashboard.port" in netpol
    assert "api.port" in netpol
    assert "port: 53" in netpol
    assert "postgresPort" in netpol
    assert "rabbitmqPort" in netpol
    dash_egress = netpol.split("allow-dashboard-egress", 1)[1].split("allow-backend-egress", 1)[0]
    assert "databaseCidrs" not in dash_egress and "rabbitmqCidrs" not in dash_egress
    assert oidc_sso.MAX_CA_BUNDLE_BYTES == 196608

    sa = (CHART_DIR / "templates" / "serviceaccount.yaml").read_text(encoding="utf-8")
    assert "automountServiceAccountToken: false" in sa

    pdb = (CHART_DIR / "templates" / "poddisruptionbudget.yaml").read_text(encoding="utf-8")
    assert "kind: PodDisruptionBudget" in pdb
    assert "minAvailable" in pdb


def test_airgap_bundle_build_verify_determinism_and_tamper_checks(tmp_path: Path):
    priv_pem, pub_pem = _ed25519_pems()
    _, other_pub_pem = _ed25519_pems()

    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_init.sql").write_text("SELECT 1;\n", encoding="utf-8")
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "dummy-0.1.0-py3-none-any.whl").write_bytes(b"wheel-bytes")

    digests = {"api": "sha256:" + "a" * 64, "worker": "sha256:" + "b" * 64}
    bundle_a = tmp_path / "bundle_a"
    bundle_b = tmp_path / "bundle_b"
    sources = [("helm", CHART_DIR), ("migrations", migrations), ("wheels", wheels)]

    build_airgap_bundle(bundle_a, sources=sources, private_key_pem=priv_pem, image_digests=digests)
    build_airgap_bundle(bundle_b, sources=sources, private_key_pem=priv_pem, image_digests=digests)

    # Deterministic canonical manifest and signature
    assert (bundle_a / "manifest.json").read_bytes() == (bundle_b / "manifest.json").read_bytes()
    assert (bundle_a / "manifest.sig").read_bytes() == (bundle_b / "manifest.sig").read_bytes()

    result = verify_airgap_bundle(bundle_a, public_key_pem=pub_pem)
    assert result["verified"] is True
    assert result["image_digests"] == digests

    with pytest.raises(BundleVerificationError, match="signature"):
        verify_airgap_bundle(bundle_a, public_key_pem=other_pub_pem)

    # Tampered artifact bytes
    sql_copy = bundle_a / "migrations" / "001_init.sql"
    orig_sql = sql_copy.read_bytes()
    sql_copy.write_bytes(orig_sql + b"/* tampered */")
    with pytest.raises(BundleVerificationError, match="Size mismatch|SHA-256 mismatch"):
        verify_airgap_bundle(bundle_a, public_key_pem=pub_pem)
    sql_copy.write_bytes(orig_sql)

    # Extra unexpected file
    rogue = bundle_a / "rogue.sh"
    rogue.write_text("echo pwned\n", encoding="utf-8")
    with pytest.raises(BundleVerificationError, match="Unexpected extra"):
        verify_airgap_bundle(bundle_a, public_key_pem=pub_pem)
    rogue.unlink()

    # Missing file
    sql_copy.unlink()
    with pytest.raises(BundleVerificationError, match="Missing bundle"):
        verify_airgap_bundle(bundle_a, public_key_pem=pub_pem)

    # Symlink rejection when OS permits symlink creation
    link_src = tmp_path / "src_with_link"
    link_src.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("secret", encoding="utf-8")
    try:
        os.symlink(target, link_src / "escape.txt")
    except OSError:
        return
    with pytest.raises(BundleBuildError, match="Symlink"):
        build_airgap_bundle(tmp_path / "bundle_sym", sources=[("artifacts", link_src)], private_key_pem=priv_pem)
