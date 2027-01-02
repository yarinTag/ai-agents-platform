# Enterprise Deployment Guide (OIDC SSO, Helm, and Air-Gap Bundles)

This guide covers the Phase O5 enterprise deployment building blocks:

- **AI-61**: Per-organization OIDC SSO configuration, pinned-CA/offline JWKS verification, group-to-role mapping, and controlled JIT provisioning (`backend/security/oidc_sso.py`, `backend/api/oidc_sso_api.py`).
- **AI-66**: Hardened Helm v2 chart (`deploy/helm/ai-agents-platform/`).
- **AI-67**: Deterministic Ed25519-signed air-gap bundle builder and offline verifier (`deploy/airgap/`).

The OIDC diagnostic router is mounted at `/api/v1/oidc-sso` for organization administrators. Interactive authorization-code login with PKCE and live IdP acceptance remain open.

---

## 1. Per-Organization OIDC SSO (`AI-61`)

### Database Storage

`install_oidc_sso(conn)` idempotently creates the `organization_oidc_configs` table keyed by `organization_id`:

| Column | Type | Notes |
| --- | --- | --- |
| `organization_id` | `TEXT PRIMARY KEY` | Tenant isolation boundary. |
| `issuer` | `TEXT NOT NULL` | Validated HTTPS URL (SSRF-checked). |
| `client_id` | `TEXT NOT NULL` | Expected `aud` (and `azp` for multi-audience tokens). |
| `jwks_uri` | `TEXT NOT NULL` | Validated HTTPS URL (SSRF-checked, redirects blocked). |
| `ca_bundle_pem` | `TEXT` | Optional public X.509 CA bundle PEM; private keys are rejected. |
| `group_role_map_json` | `TEXT NOT NULL` | JSON object mapping IdP group names to `MEMBER`, `OPERATOR`, `MANAGER`, or `ORG_ADMIN`. |
| `jit_provisioning_enabled` | `INTEGER NOT NULL` | `0` (default) or `1`. |
| `allowed_domains_json` | `TEXT NOT NULL` | JSON list of permitted corporate email domains. |
| `enabled` | `INTEGER NOT NULL` | `0` (default) or `1`. |
| `updated_by` | `TEXT NOT NULL` | Admin actor ID. |
| `updated_at` | `TEXT NOT NULL` | UTC ISO-8601 timestamp. |

### Verification Rules

`verify_oidc_id_token(...)` uses `cryptography` with zero external JWT libraries:

- **Algorithm allowlist**: Strictly `RS256` (RSA >= 2048 bits) and `ES256` (EC P-256, raw 64-byte `r || s` signature). Explicitly rejects `none`, `HS256`, and all other algorithms to prevent algorithm-confusion attacks.
- **Embedded key rejection**: Rejects JWT headers containing `jwk`, `jku`, `x5u`, or `x5c`.
- **Key selection**: Matches exact `kid` in JWKS (or requires a single unambiguous matching key if `kid` is absent). Rejects keys whose `use` is not `"sig"` or whose `alg` conflicts with the header.
- **Claims**: Enforces exact `iss`, `aud` matching `client_id` (plus `azp` when multiple audiences or `azp` is present), finite numeric `exp` / `iat` / optional `nbf` with bounded clock skew (default `60s`, max `300s`), non-empty `sub`, non-finite JSON constant (`NaN`/`Infinity`) rejection, strict `[A-Za-z0-9_-]+` base64url segments, and optional UTF-8 constant-time `nonce`.
- **SSRF guard**: `issuer` and `jwks_uri` are validated with `validate_remote_mcp_url(..., require_https=True)` from `integrations/mcp_ssrf_guard.py`. Plain `http://`, embedded credentials, cloud metadata IPs, loopback, private IPs, HTTP redirects, and environment HTTP(S) proxy overrides (`ProxyHandler({})`) during JWKS fetch are rejected unless explicitly allowlisted by server configuration.

### Group Mapping & Controlled JIT Provisioning

- `map_groups_to_role(groups, group_role_map, default_role="MEMBER")` selects the highest authorized rank among matched groups (`ORG_ADMIN` > `MANAGER` > `OPERATOR` > `MEMBER`). Unknown role values are ignored. Pass `default_role=None` to reject users with no mapped group.
- `provision_or_resolve_oidc_user(...)` checks:
  1. `bool(config.get("enabled"))` is `True` (fails closed when organization OIDC SSO is disabled).
  2. `email` presence and `email_verified is True` (fails closed on missing, `None`, `0`, or `"false"`).
  2. `allowed_domains` restriction (exact match or subdomain).
  3. Existing user tenant isolation (`existing.organization_id == organization_id`) and `ACTIVE` status. Existing user roles are not silently escalated.
  4. When creating a new user: requires `jit_provisioning_enabled=True` **and** non-empty `allowed_domains`, and creates an SSO-only account (`password_hash=None`).

### Admin Diagnostic API (`backend/api/oidc_sso_api.py`)

All endpoints require an authenticated `ORG_ADMIN` (level 4) actor:

- `GET /config` (`get_oidc_config`): Returns saved configuration for the caller's organization without exposing private keys or secrets.
- `PUT /config` (`put_oidc_config`): Rejects unknown fields (`ConfigDict(extra="forbid")`), validates HTTPS/SSRF rules, rejects private key PEMs, and upserts configuration.
- `POST /verify-token` (`verify_oidc_token_endpoint`): Dry-run diagnostic verification of an ID token against configured settings. Fetches remote `jwks_uri` over TLS 1.2+ with optional pinned CA, or accepts an optional `jwks` JSON payload for air-gapped diagnostics (`jwks_source: "supplied"`).

---

## 2. Custom CA Bundle (`PLATFORM_CUSTOM_CA_BUNDLE`)

For private PKI or internal identity providers:

1. Store **public CA certificates only** in a Kubernetes ConfigMap (default key `ca-bundle.pem`).
2. Set `customCaBundleConfigMap` in Helm values. The API and worker Deployments mount the file read-only at `/etc/ssl/custom/ca-bundle.pem` and export `PLATFORM_CUSTOM_CA_BUNDLE`.
3. `resolve_custom_ca_bundle()` validates that the path exists, is a regular file within 192 KiB (`MAX_CA_BUNDLE_BYTES = 196608`, fitting within `request_policy.py`'s 256 KiB JSON limit), contains no `PRIVATE KEY` markers, parses as valid X.509 certificate PEM data, and loads cleanly into `ssl.create_default_context(cafile=...)`.

---

## 3. Hardened Helm Chart (`AI-66`)

Chart location: `deploy/helm/ai-agents-platform/`

### Security Defaults

- Pinned image digests (`repository@sha256:...`) for API, worker, and dashboard.
- `serviceAccount.automountServiceAccountToken: false` (also enforced on every Pod spec).
- Pod `securityContext`: `runAsNonRoot: true`, UID/GID/fsGroup `10001`, `seccompProfile.type: RuntimeDefault`.
- Container `securityContext`: `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, `runAsNonRoot: true`, `capabilities.drop: ["ALL"]`, `seccompProfile.type: RuntimeDefault`.
- API and worker mount the operator’s encrypted ReadWriteMany claim at `/var/lib/agents-platform`. Only scratch directories use `emptyDir`. Both Pods run `deploy.preflight` before startup. That check verifies the mounted CA and DSN, writes and removes a temporary volume probe, verifies PostgreSQL authority read-only and performs an AMQPS TLS handshake.
- ClusterIP Services expose API port 8000 and dashboard port 8080. Route `/api/` to the API and `/` to the dashboard on one HTTPS origin. Disable proxy buffering for SSE. Production HTTP and event clients use that origin. The dashboard image runs nginx as UID 10001.
- Workloads have resource requests, limits and disruption budgets. Policies deny ingress and egress by default. They allow ingress controller traffic, dashboard-to-API traffic, DNS and scoped database and RabbitMQ traffic. Unrestricted additional rules are disabled in this pilot. Separately review and test internal model, GitLab and IdP routes before enabling them.

## 4. Installation and offline delivery

Follow the [pilot operator runbook](enterprise-pilot-runbook.md) for the exact bundle layout, key rotation, preflight, installation, recovery and evidence commands. Default values contain placeholders. Rendering a deployable chart requires approved site values.

The generic v1 verifier checks the signature and file inventory. The pilot release command adds the site trust policy, exact installation lock, OCI image contents and SBOM bindings. Use the pilot command before import.

## 5. Live-cluster acceptance gates

The chart packages the API, worker and dashboard. PostgreSQL, RabbitMQ, ingress, storage, registry, IdP, Cilium, Kata, Runner controller and brokers remain installation-owned. Verifying a STAGED decision in the init container does not switch application repositories to PostgreSQL. The application still has SQLite code paths. Block production admission until the [storage authority](architecture/ai-52-current-postgres-authority.md) and [Runner delivery](architecture/ai-50-delivery-status.md) checks succeed in the target installation.

Keep the independent operator drill, live identity flow, clean disconnected install, traffic captures, actual task execution and rollback open until the release-specific evidence has been reviewed. The [AI-51 targets](architecture/ai-51-pilot-decision.md) apply to the tested profile only.
