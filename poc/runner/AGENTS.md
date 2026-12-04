# Isolated Runner foundation (AI-56)

Cleanup review repairs validate resource type, Stop/Delete semantics and exact
integer revision before invoking caller authorization. Current DB claims still
recheck concurrency. Objects match their own (kind,name) rendered manifest labels
and namespace; Namespace is validated once. HTTP media types are normalized.

This package is inactive: no startup registration, execution backend, Kubernetes
credentials, HTTP endpoint, workflow dispatch or host fallback. The explicit
Kubernetes cleanup transport below is available only to an injected trusted caller.
Review repair: create lifetime/duration checks run before durable authorization.
The absolute lifetime is rechecked after authorization; a post-commit abort is
settled UNKNOWN by the existing receipt path, never retried. Job duration is a
pre-admission bound; server-side absolute-deadline fencing remains mandatory.
Create failure settlement preserves both Stopping and Released lifecycle states.

`input_payload.py` defines inactive canonical opaque input envelope v1, exact scope,
bounded unique source byte parts and optional exact base, with no paths/system
roles/config restore. Input checksum excludes its own field; final plan binds it.
Current-authorized assembly belongs to storage.artifact_input_assembly. No Job
manifest, Ready/startup/workflow behavior changes. Exact contract:
[input assembly](../../docs/architecture/ai-57-input-assembly.md).

`provisioning.PostgresClusterProvisioner(authority, connection, token_provider)`
is an inactive explicit host coordinator. provision_next() validates locked
Preparing/Provision ownership, ordered UID receipts plus matching SUCCEEDED
effects/epochs and current policy, then creates at most one of Namespace,
ServiceAccount, NetworkPolicy, ResourceQuota with concrete TLS transport and
durable authorization. It atomically records success or failure via storage
receipts. None means four prerequisites were already acknowledged, never Ready.
No Job, input staging, retry loop, lifecycle completion, startup/workflow binding
or fallback. Receipt persistence failure raises sanitized ProvisionReceiptPending
with private request digest/optional UID for reconciliation, without resending.
Server-side admission/fencing and real isolated-cluster acceptance remain gates.

The explicit inactive cluster receipt fail() path atomically records FAILED or
UNKNOWN, retains ambiguous late UIDs and fences the operation/attempt. It never
resets committed NOT_DISPATCHED intents or claims cleanup. No automatic controller
or runtime connection is registered; source cases were not executed.

The separate inactive storage.runner_cluster_receipts result path atomically
records a validated create UID and its effect SUCCEEDED receipt, matching original
dispatch authority/digest. Late results retain attempt revocation and UNKNOWN
operation fences; no Ready/Running/Released assertion or runtime registration.

The opt-in storage.runner_cluster_dispatch.PostgresClusterCreateAuthority can
serve as the host create callback: current ownership/operation/policy checks and
ordered UID prerequisites commit an existing-effect IN_FLIGHT intent before HTTP
permission. It has no active registration, cleanup or outcome controller; server
fencing remains mandatory. See the transport guide and storage module guide.

This package is inactive: no startup registration, execution backend, Kubernetes
credential discovery, HTTP endpoint, workflow dispatch or host fallback.
AI-52/53/55 remain prerequisite gates, not implicitly completed dependencies.

- `models.py`: strict frozen RunnerPlan v1 binds SandboxAttempt, full profile,
  initiator/agent/environment/domain, base_version, config_revision, input digest
  and requested_at/deadline_at Unix seconds. Preparation consumes the same bounded
  lifetime as execution. Canonical JSON SHA-256 identifies the immutable plan.
  OwnedResource records kind/name/cluster-returned UID after acknowledged create.
- `kubernetes_inspect.py`: injected read-only ClusterReader protocol. No concrete
  credentials are discovered. inspect_job requires namespace and Job UID
  receipts, exact profile/template, checks namespace first, and returns UNKNOWN
  on mismatches, defaulting or API errors. Authenticated 404 yields ABSENT only;
  it never proves process termination, authorizes replay or advances Released.
  Job completion/failure is separate from cleanup and agent output acceptance.
- Durable SQLite journal belongs to `storage/sandbox_runner.py`; see its guide.

Exact source scope, state/claim rules, integration gates and remaining work:
[AI-56 lifecycle design](../../docs/architecture/ai-56-runner-lifecycle.md).
No tests/imports/build/cluster/agent execution or other runtime verification run.

## AI-51/52/55 PostgreSQL migration source
Opt-in PostgreSQL ownership/effect journals and configuration/history import are
implemented under poc/storage. Version2 execution history is archive-only with
replay denial. No DATABASE_URL auto-switch, active backend, database migration or
runtime verification. Exact contracts: docs/architecture/ai-52-configuration-migration.md
and docs/architecture/ai-52-execution-history-migration.md at repository root.
Production dashboard build and typecheck passed; backend tests remain unexecuted.


## PostgreSQL operation-intent journal
The PostgreSQL source foundation includes PostgresRunnerOperations (storage): durable Provision/Start intents and exact acknowledged resource UIDs with separate operation tokens. Ambiguous outcomes fence execution and retain late receipts.

PostgresRunnerCleanup adds independently journaled Stop/Delete intents for exact
acknowledged resource UIDs. Execution revocation and cleanup reservation are atomic;
uncertain cleanup blocks redispatch while creation claims retain late evidence.
REQUEST_ACCEPTED records the API acknowledgement of the target UID. Process/VM
termination, Released and workflow activation require later implementation and
real-cluster acceptance. See storage/AGENTS.md and the AI-55
operation-intent contract for exact state, schema and internal caller authority.

## AI-56 Kubernetes cleanup adapter

kubernetes_api.KubernetesCleanupApi receives explicit HTTPS server, CA file,
installation_id and token_provider. It uses TLS hostname verification, a closed
sandbox resource path inventory, bounded JSON responses/timeouts, trust_env=False,
redirect denial and fresh bearer credentials per request. Errors expose fixed
categorical reasons. DELETE sends DeleteOptions with exact UID precondition and
Foreground propagation. Acknowledgements must identify the exact resource UID.

kubernetes_cleanup.dispatch_cleanup loads the immutable plan and recorded UIDs
from the injected PostgreSQL journal. It binds the configured installation,
canonical target and exact parent Namespace UID/labels. The mandatory current
authorize callback runs before reservation and before mutation. begin durably
revokes execution; require_dispatch rechecks the STARTED token and current
installation recovery epoch immediately before HTTP deletion. Stop and Delete
request Job deletion. Guard resources can be deleted only on the pre-Start path
with no recorded Job; post-Start guard removal requires future termination proof.

Preflight failure/absence settles NOT_DISPATCHED. Any failure after the mutation
boundary settles UNKNOWN and blocks redispatch. Failed journal settlement returns
UNKNOWN/CLEANUP_JOURNAL_UNCONFIRMED with the durable claim preserved. Success is
REQUEST_ACCEPTED/DELETE_ACCEPTED_NOT_TERMINATION_PROOF. No successful response
changes the attempt to Released. This slice has no Provision/Start transport or
production wiring. CI verifies actual Kubernetes API behavior on disposable kind
with suspended Jobs, separately from Kata/Cilium isolation and process acceptance.
The PostgreSQL source foundation includes PostgresRunnerOperations (storage): durable Provision/Start intents and exact acknowledged resource UIDs with separate operation tokens. Ambiguous outcomes fence execution and retain late receipts. No cleanup claim, readiness success or workflow activation is introduced.

## Inactive concrete HTTPS transport
`kubernetes_protocol.py` owns strict explicit ClusterConnection, bounded JSON,
sanitized ClusterTransportError and UID receipts; DeleteAcknowledgement always
has termination_verified=False. `kubernetes_transport.py` owns plan-bound GET,
create and UID-preconditioned foreground delete for the five fixed bundle kinds.
TLS uses explicit CA/hostname verification, no redirects/environment proxy or
credential discovery. Each mutation requires a fresh host authorization callback;
create rechecks plan lifetime. Late valid UIDs survive metadata mismatch errors.
It is not connected to the journal, startup or execution. Namespace pre-read is
not atomic admission; current epoch/authority/namespace and absolute deadline
enforcement, verified readiness and partition-safe termination remain open.
Exact contracts and unexecuted test scopes:
[transport guide](../../docs/architecture/ai-56-kubernetes-transport.md).

Mutation failures require a recognized numeric-status/Status.reason pair to be
REJECTED; timeout/throttling, unknown or malformed reasons remain UNKNOWN even
on 4xx. This is not replay permission. Real loopback TLS negative source cases
cover create/delete errors, single dispatch and current-authority denial; none
were executed. Durable operation fencing/controller integration remains open.
