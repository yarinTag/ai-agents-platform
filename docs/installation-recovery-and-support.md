# AI-69 installation recovery and support

## Customer-controlled diagnostics

An active personal organization administrator can request the following paths
under `/api/v1/audit`. SQLite also retains the existing `/api/v1/auth` router
alias. Service credentials cannot export data. The server selects the tenant
from the current authenticated account and rechecks role and department in
the database transaction. Set `X-Department-ID` to narrow the selection.

| Request | Returned evidence |
| --- | --- |
| GET /logs | At most 500 owned events, ordered by timestamp and ID. Exact filters for actor, action and entity_type. No raw details or IP addresses. |
| POST /support-export | Downloadable security-audit.v1 JSON. Day and resource type, with per-file aliases for resource, operation and correlation. |
| POST /executions/{execution_id}/support-export | Downloadable execution-support.v1 JSON. Workflow and step outcomes, available SQLite Git and domain receipts, or installed PostgreSQL Runner lifecycle, Job, cleanup and artifact observations. |

The execution projection rechecks workflow, department, agent, task and project
ownership. An installation with no Runner tables returns null for runner.
An empty list means no matching attempts. No lifecycle value establishes a
business result or proves cleanup. A missing observation remains absent.
The export rejects more than 100 steps, attempts, cleanup operations per
attempt or manifests per attempt. Per-file aliases cannot be joined across
downloads. The API returns no reusable links or support sessions. A customer
must inspect the downloaded package before independently sharing it.

Each export records `audit.support.export` with scope, format, record count
and SHA-256 of the serialized JSON in the same transaction. An audit insert
failure prevents download. These receipts remain database records subject to
the database operator's authority. Preserve them in customer-controlled,
append-only storage when independent integrity or longer retention is required.
Security events are separate from customer execution content and infrastructure
telemetry. Retain each under its customer-approved schedule. No automatic vendor
transfer or remote support entitlement is enabled.

## Recovery of an activated v5 database

1. Isolate the restore target from clients, workers and provider networks.
   Drain traffic and fence old database credentials, workload identities,
   recipients and cluster admission at their respective authorities. Retain
   original evidence. Restoring an old database cannot revoke a separate cluster.
2. Authenticate the backup against an independently stored inventory. Verify
   database, immutable blob bytes, manifests, schema, installation and decision.
   Restore the key service independently. Test decryption and reject partial
   copies. Never use a restored epoch as the external high-water mark.
3. Before startup, use `storage.installation_recovery.fence_restored_target`
   with the restored v5 configuration, personal admin actor_id, expected_revision,
   next_epoch allocated above every previous deployment, change_id and reviewed
   backup_sha256. Supply a restricted role. The operator is responsible for
   verifying the external evidence. A digest alone cannot attest to its origin.
4. Persist the returned configuration in the external installation inventory.
   The operation advances every local Runner installation epoch and the live
   decision atomically. Surviving attempts become revoked and Stopping. Pending
   dispatch and cleanup become UNKNOWN. New Runner admission is held. A late
   broker receipt may settle the original operation without authorizing replay.
   Old OIDC state fails the epoch check. Rotate to a higher permanent identity
   revision through the [operator procedure](installation-oidc.md).
5. Compare remote jobs by UID and effects by their original immutable identifiers,
   including activity after the backup. Reconcile unpromoted and quarantined
   snapshots, outstanding billing, leases, Git operations and revoked secrets.
   Never infer remote failure from a missing receipt. Preserve unresolved holds.
6. After independent review, use `release_recovery_hold` with the new configuration,
   actor_id, expected_revision, change_id and review_sha256. Release requires the
   current permanent identity, no unreleased attempts and no uncertain effects or
   cleanup. Resume only approved services. Never fall back to a thawed SQLite file.

The disposable tests exercise real encrypted pg_dump and pg_restore for staged
v4/v5 and activated v5, wrong keys, truncated backups, tenant isolation and
epoch changes. They do not qualify a customer storage system, external key
service, Kubernetes cleanup, node failure, upgrade rollback or the full
15-minute RPO and four-hour RTO. Measure those separately during installation.
