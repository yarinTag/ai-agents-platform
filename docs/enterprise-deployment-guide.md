# Enterprise Deployment Guide (OIDC SSO, Helm, and Air-Gap Bundles)

This guide covers the Phase O5 enterprise deployment building blocks:

- **AI-61**: Per-organization OIDC SSO configuration, pinned-CA/offline JWKS verification, group-to-role mapping, and controlled JIT provisioning (`backend/security/oidc_sso.py`, `backend/api/oidc_sso_api.py`).
- **AI-66**: Hardened Helm v2 chart (`deploy/helm/ai-agents-platform/`).
- **AI-67**: Deterministic Ed25519-signed air-gap bundle builder and offline verifier (`deploy/airgap/`).

> **Integration Status**: The OIDC SSO API router (`backend/api/oidc_sso_api.py`) is shipped as a standalone module and is **not yet mounted** in `backend/router_registry.py` or mapped in `backend/security/route_permissions.py` / `request_policy.py`. See [Live-Cluster Acceptance Gates](#live-cluster-acceptance-gates) below.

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
- Writable `emptyDir` mounts restricted to `/tmp` and `/var/lib/agents-platform` (`PLATFORM_TENANT_STORAGE_ROOT=/var/lib/agents-platform/tenants`) for API/worker, plus `/var/cache/nginx` and `/var/run` for dashboard. Storage backend selection uses `PLATFORM_STORAGE_BACKEND_CONFIG` mounted as a regular file via `subPath` when `storageBackendConfigMap` is set (replacing unused `DATABASE_URL`).
- Explicit CPU/memory `requests` and `limits` on all workloads.
- `PodDisruptionBudget` (`policy/v1`, `minAvailable: 1`) for API, worker, and dashboard.
- `NetworkPolicy` default-deny egress and default-deny ingress (`policyTypes: [Ingress]`, `ingress: []`), plus explicit ingress rules for ingress controller -> dashboard (`8080`) and API (`8000`) and dashboard -> API (`8000`), dashboard egress restricted to DNS (`53`) and API (`api.port`), and backend (`api`/`worker`) egress for DNS (`kube-system`, port 53 TCP/UDP), database CIDRs (`env.postgresPort`, default `5432`), RabbitMQ CIDRs (`env.rabbitmqPort`, default `5671`), and `networkPolicy.extraEgressRules`. Add IdP HTTPS (`443`) egress rules via `networkPolicy.extraEgressRules` when remote JWKS fetches are used.
- Dashboard runs on unprivileged port `8080`. The production dashboard container image must configure nginx to listen on `8080` as a non-root user.

### Example Render / Install Command

```bash
helm upgrade --install ai-agents-platform deploy/helm/ai-agents-platform \
  --namespace ai-agents --create-namespace \
  --set api.image.repository=registry.internal/ai-agents-platform/api \
  --set api.image.digest=sha256:<api-digest> \
  --set worker.image.repository=registry.internal/ai-agents-platform/worker \
  --set worker.image.digest=sha256:<worker-digest> \
  --set dashboard.image.repository=registry.internal/ai-agents-platform/dashboard \
  --set dashboard.image.digest=sha256:<dashboard-digest> \
  --set env.existingSecret=ai-agents-secrets \
  --set customCaBundleConfigMap=internal-ca-bundle \
  --set 'networkPolicy.databaseCidrs={10.20.0.0/16}' \
  --set 'networkPolicy.rabbitmqCidrs={10.21.0.0/16}'
```

---

## 4. Air-Gap Signed Bundles (`AI-67`)

### Build a Deterministic Bundle

Generate an Ed25519 signing key pair outside the repository and store the private key in an offline KMS/HSM or air-gapped signing workstation.

```bash
python deploy/airgap/build_airgap_bundle.py \
  --output-dir ./dist/airgap-bundle \
  --private-key /secure/keys/release-ed25519-private.pem \
  --helm-dir deploy/helm/ai-agents-platform \
  --migrations-dir ./release-artifacts/migrations \
  --wheels-dir ./release-artifacts/wheels \
  --image-digest api=sha256:<64-hex> \
  --image-digest worker=sha256:<64-hex> \
  --image-digest dashboard=sha256:<64-hex>
```

Builder guarantees:

- Produces canonical sorted JSON `manifest.json` and deterministic base64 Ed25519 signature `manifest.sig`.
- Records SHA-256 digests, byte sizes, and `signer_public_key_sha256`.
- Rejects symlinks (on source roots, ancestors, subdirectories, and files), special non-regular files, absolute paths, backslashes, `..` traversal segments, and non-empty output directories.

### Verify Offline on the Air-Gapped Host

```bash
python deploy/airgap/verify_airgap_bundle.py \
  --bundle-dir ./airgap-bundle \
  --public-key /etc/ai-agents/release-ed25519-public.pem
```

Verifier guarantees (zero network access):

- Verifies Ed25519 signature over raw `manifest.json` bytes and confirms canonical JSON encoding.
- Confirms `signer_public_key_sha256` is present, non-empty, and matches the supplied verification key.
- Fails closed on any symlink, special file, missing artifact, byte/size/SHA-256 mismatch, or unexpected extra file in the bundle directory.

---

## 5. Live-Cluster Acceptance Gates

Before production cutover, operators must verify these environment-specific gates:

1. **Router & RBAC wiring**: Mount `backend/api/oidc_sso_api.py` in `backend/router_registry.py`, add level-4 route permission entries in `backend/security/route_permissions.py`, and add the interactive OIDC authorization-code + PKCE callback flow when enabling SSO login end-to-end.
2. **IdP interoperability**: Verify live JWKS rotation, private CA trust (`PLATFORM_CUSTOM_CA_BUNDLE`), `aud`/`azp`/`iss` claims, and group claim formatting against the target enterprise IdP.
3. **Container images & non-root dashboard**: Build and sign real container images, update `dashboard/Dockerfile` (or downstream image) to run nginx unprivileged on port `8080`, mirror images by SHA-256 digest into the private registry, and replace all placeholder digests in `values.yaml`.
4. **Helm & NetworkPolicy verification**: Run `helm lint` and `helm template`, deploy to a target cluster with a CNI enforcing `NetworkPolicy`, and confirm egress is blocked except DNS, database, RabbitMQ, and explicitly allowed IdP CIDRs.
5. **Key custody & air-gap rehearsal**: Establish Ed25519 signing key rotation/revocation procedures with offline custody, transfer a full signed bundle (chart, SQL migrations, wheels, mirrored images), and rehearse offline verification + clean installation.
