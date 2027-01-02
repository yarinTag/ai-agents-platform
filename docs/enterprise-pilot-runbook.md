# Enterprise pilot installation and recovery

Before provisioning review [network controls](closed-network.md),
[installation identity](installation-oidc.md) and the
[PostgreSQL activation boundary](architecture/postgres-installation-authority.md).
The PostgreSQL API currently covers identity and catalog reads. Full workflow
execution and worker readiness are open gates.

Use this procedure for an isolated rehearsal of the [AI-51 reference profile](architecture/ai-51-pilot-decision.md). Keep user traffic and scheduled work disabled. A rendered chart or a passing fixture test cannot certify an installation. See the [deployment guide](enterprise-deployment-guide.md) for open application storage, authentication and Runner dependencies.

## Responsibilities and trust

| Owner | Responsibility | Stop condition |
| --- | --- | --- |
| Release engineering | Build images, chart, SBOMs and compatibility lock. Sign the release on an offline workstation. | Missing digest, layer, component or provenance |
| Customer operations | Maintain registry, DNS, TLS, storage, RabbitMQ, backup and restore. Supply installation observations. | Unknown dependency state or failed restore |
| Security | Distribute trust and revocations separately, inspect Cilium captures and review access boundaries. | Unapproved destination, missing receipt or stale authority |
| Independent reviewer | Inspect task outcomes, compare the measured release with the frozen benchmark and sign the evidence bundle. | Missing tests, policy exceptions or exceeded limits |

Use the reviewed source checkout and preinstalled Python dependencies (`cryptography`, `PyYAML`), Helm 3 and Skopeo on a trusted Linux host. Keep private signing keys, operator policy, registry credentials and customer data outside both bundles. Use read-only, locally mounted release media during verification and import. No package downloads are part of these commands.

Copy [policy.json](../deploy/airgap/examples/policy.json) and [inventory.json](../deploy/airgap/examples/inventory.json) outside the checkout. The sample versions and operator time limit are illustrative. Replace every example with a customer-approved value. The example trust sets are empty and all readiness observations start false.

- Pin the exact Kubernetes 1.36 patch, PostgreSQL 18 minor, Cilium, Kata, storage, GitLab, internal model revision, engine, hardware, chart and application versions. Select one Linux architecture per bundle. Obtain the approved manifest SHA-256 separately from the media.
- Enroll independent publisher and reviewer Ed25519 public keys through the customer trust channel. Compute their lowercase SHA-256 fingerprints over raw public key bytes with the command below. Require a second person to compare fingerprints before updating the protected policy.
- For rotation, enroll the successor, distribute the updated policy and verify a new signed release offline. For compromise, stop imports and admission, add the old fingerprint to `revoked`, remove it from the approved sets, redistribute the policy, reconcile affected releases and re-sign known-good contents. A revoked key is denied even when listed as trusted.
- Freeze twenty unique benchmark IDs, the operator time target and a fresh 32-byte random challenge encoded as 64 lowercase hex characters. Record each issued challenge in the change log. Retire it after the drill. The verifier compares the challenge and has no shared replay database.

```bash
python -c "from pathlib import Path; from deploy.airgap.release import fingerprint; print(fingerprint(Path('publisher.pem').read_bytes()))"
```

## Build and transfer

Use the same immutable release for connected staging and disconnected transfer. Export each single-platform image into a separate OCI layout in `stage/images/{api,worker,dashboard}/`. Each index must contain one named component's image manifest and all its local config and layer blobs. Use the manifest digest from that index, not the config ID. Put one CycloneDX JSON document per component in `stage/sbom/NAME.json`. Its `metadata.component.name` must equal the component name and its hashes must include the image manifest SHA-256. Validate SBOM completeness separately with the customer’s scanner.

Write the policy’s exact `lock` object to `stage/release/lock.json`. Include reviewed migration assets and offline dependencies as extra signed categories if the installation needs them. Model weights, Git mirrors and customer package mirrors remain customer-owned. Do not copy secrets or environment files into the staging tree.

```bash
python -m deploy.airgap.build_airgap_bundle --output-dir "$MEDIA" \
  --private-key "$PUBLISHER_PRIVATE" --helm-dir deploy/helm/ai-agents-platform \
  --artifact images=stage/images --artifact sbom=stage/sbom --artifact release=stage/release \
  --image-digest "api=$API_DIGEST" --image-digest "worker=$WORKER_DIGEST" \
  --image-digest "dashboard=$DASHBOARD_DIGEST"
```

Set `MEDIA` to a new output directory. Each digest includes `sha256:`. Send the approved digest and public trust policy over a separate channel. On the destination host use a trusted checkout and absolute paths for the transferred media, publisher public key and policy. Run the following in Bash with error checking enabled.

```bash
set -euo pipefail
release=(python -m deploy.airgap.release)
args=(--bundle "$MEDIA" --public-key "$PUBLISHER_PUBLIC" --policy "$POLICY")
"${release[@]}" verify "${args[@]}"
# Only the import action writes to the registry. Use a dedicated importer account.
"${release[@]}" import "${args[@]}"
```

Import checks all three layouts before invoking Skopeo with TLS and digest preservation. It reads back each manifest from the configured registry. On failure keep admission closed. Check the registry by digest for partial copies before retrying the same verified release. Never repoint an existing production tag to recover.

## Preflight and isolated installation

1. Provision the namespace and the named objects in the policy. The runtime Secret needs `JWT_SECRET_KEY` and an `amqps://` URL under `RABBITMQ_URL`. Use a separate Secret key `postgres.dsn` with a DNS hostname, `sslmode=verify-full` and `sslrootcert=/etc/ssl/custom/ca-bundle.pem`. Mount public certificates through the CA ConfigMap. Never embed a DSN in values.
2. The storage ConfigMap key `storage-backend.json` must select `postgres`, profile `workflow-history`, the exact organization, namespace, recovery epoch and approved authority decision, with `target_dsn_file` set to `/etc/agents-platform/postgres.dsn`. Follow the [cutover decision procedure](architecture/ai-52-source-freeze-cutover.md). No chart hook creates a decision or performs a migration.
3. Confirm namespace permissions with `kubectl auth can-i`, inspect the bound encrypted RWX claim and verify private registry pulls on eligible nodes. Check Cilium enforcement with allowed and denied traffic, including DNS and metadata access. Verify CA chains, RabbitMQ, PostgreSQL authority and IdP discovery independently. Fill out the inventory from actual results. Preflight validates the observations offline. It cannot discover resources or prove a live network policy.
4. Set the ingress origin and narrow private database and RabbitMQ CIDRs. Configure the ingress routes described in the [deployment guide](enterprise-deployment-guide.md). Authenticate the internal GitLab project by numeric ID, pin the CA and commit, and restrict it to read access initially. Pin the internal Direct API model and tool limits. Do not configure public fallback credentials. Hold activation until these destinations have approved private routes.

```bash
"${release[@]}" preflight "${args[@]}" --inventory "$INVENTORY" > site-values.json
helm lint "$MEDIA/helm" --strict -f site-values.json
helm template pilot "$MEDIA/helm" -n ai-agents -f site-values.json > rendered.yaml
# After review in a disposable namespace with external dependencies already present
helm upgrade --install pilot "$MEDIA/helm" -n ai-agents -f site-values.json --atomic --wait --timeout 10m
kubectl -n ai-agents get pods,svc,pvc,networkpolicy
kubectl -n ai-agents logs deployment/pilot-api -c check-dependencies
```

Verify API liveness and readiness, same-origin dashboard deep links and SSE. Restart one replica and check that tenant files and authorization state survive. Failed init checks report the dependency phase without printing credentials. Fix the named dependency and roll the Pods after projected Secret or ConfigMap changes. A successful TLS handshake does not verify broker permissions. Check consumption and acknowledgement separately. Do not direct real work to an installation still using local SQLite paths.

## Evidence and release decision

Keep raw captures and sensitive logs under customer control. Build a separate evidence tree with a sanitized report and a receipt for every journey in [gate.py](../deploy/airgap/gate.py). Use the actual observations from this installation. The [integration tests](../tests/test_offline_release.py) demonstrate the exact JSON structures with synthetic data.

- `report/observations.json` includes `schema` equal to `pilot.v2`, the exact lock, challenge, release manifest SHA-256, and `values_sha256` from `deploy.airgap.gate.values_hash` applied to parsed site values. Include the named journey booleans, all limits in seconds or counts, observed availability percentage, observation days, operator minutes, simultaneous distinct domains and maximum writers per domain.
- `proof/JOURNEY.json` includes `journey`, `challenge`, `passed` and a nonempty `observation_id` referring to the retained evidence. Independently inspect each reference. The tool verifies the signed claims and thresholds, not the contents of external monitoring systems.
- Follow the [internal model benchmark](internal-model-benchmark.md). Each of the 20 named `tasks` records human acceptance, duration in seconds and intervention count. At least 18 must pass, p95 must be at most 600 seconds, and no attempt may exceed 900 seconds. Supply at least 100 distinct cached `soak` attempts with input size, verified release, ready and cleanup durations. Keep cold pulls separate. Use the nearest-rank p95. Missing observations block release.

```bash
python -m deploy.airgap.build_airgap_bundle --output-dir "$EVIDENCE" \
  --private-key "$REVIEWER_PRIVATE" --artifact report=drill/report --artifact proof=drill/proof
"${release[@]}" gate "${args[@]}" --inventory "$INVENTORY" \
  --evidence "$EVIDENCE" --review-key "$REVIEWER_PUBLIC"
```

Archive the returned release and evidence digests with the signed change record. Only a zero exit and a `PASS` decision satisfy this evidence check. Review unsupported features, regulatory constraints and installation ownership independently.

## Upgrade and incident recovery

Drain new admissions, wait for terminal cleanup and reconcile ambiguous effects before upgrading. Capture encrypted database and artifact backups at the same authority epoch. Restore to an isolated target first and measure RPO and RTO. Rehearse the candidate with a new lock and challenge. If a rollout fails, stop retries and preserve evidence. Helm rollback cannot undo database or artifact mutations. Restore a compatible signed version and matching data under the [recovery procedure](disaster-recovery.md), invalidate old authority and recheck access before reopening.

| Finding | Operator action |
| --- | --- |
| UNKNOWN charge or missing PR response | Retain holds and original operation IDs. Reconcile provider or Git receipts before considering retry. |
| Quota exhausted | Pause new work, inspect outstanding reservations and obtain a scoped manager decision. |
| Orphan Job | Fence the attempt. Match namespace, UID and epoch with the journal. Require independent termination and cleanup evidence before release. |
| Poisoned version | Freeze the domain, quarantine the version and dependent artifacts, revoke access and audit consumption. Never overwrite immutable history. |
| Revoked credential | Stop admission, revoke capabilities, rotate the affected secret, restart affected Pods and verify old requests are denied. |

For adapter changes follow the [Runner lifecycle](architecture/ai-56-runner-lifecycle.md), [input assembly](architecture/ai-57-input-assembly.md) and [artifact access](architecture/ai-58-artifact-access.md). Record exact attempts and source authority. Never extend a grant, switch model targets, recover credentials from an artifact or infer successful cleanup from a timeout.
