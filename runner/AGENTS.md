# Isolated Runner foundation (AI-56)

AI-73 and AI-64 reserve WORKLOAD_STREAM_RESERVED once per attempt under the PostgreSQL owner lock. Duplicate attachments close without revoking the active stream. See [custom engines](../docs/custom-engine.md) and [pilot admission](../docs/runner-pilot-admission.md).

pilot_controller.py binds input, relay, monitor and inference, with a separate release recovery scan. custom_controller.py verifies enrolled no-input Jobs, terminal Pod identity and independent termination.

internal_inference.py uses an operator-pinned RFC1918 mTLS route, fixed request path, bounded output and validated token accounting.

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

[AI-73 custom engines](../docs/custom-engine.md) use tenant-scoped offline
OCI enrollment and bounded agents.events.v1 output. The isolated example and
supervisor require installation-specific Runner wiring and live qualification.

`RunnerLifecycleMonitor` requests evidence for the current engine-start,
termination or release revision using the private mutual-TLS
`POST /internal/runner/monitor/v1/observation`. The closed JSON query contains
an attempt scope and random challenge. The reply carries an independently
signed lifecycle observation inside a separately signed reply. The source-side
POSIX spool reads only bounded, owner-private, descriptor-relative regular
files. The cluster/node collector and route deployment are explicit integrations.
[Monitor contract](../../docs/architecture/ai-56-runner-lifecycle.md#private-lifecycle-monitor)

`dispatch_cleanup` requires independent termination evidence after a possible
Start and observes Job absence before removing a guard. `PostgresClusterReleaser`
uses the pinned Kubernetes authority and CA to observe absence of the owned
children and deterministic attempt Namespace. It requires separately signed
release evidence for the exact attempt revision and cleanup receipts.
[Release contract](../../docs/architecture/ai-56-runner-lifecycle.md#verified-termination-and-release)

`dispatch_expired_job(cleanup, api, org, attempt, authorize=...)` explicitly
retires the one acknowledged Job UID. It requires an affirmative cleanup
authorization and reuses the foreground DELETE and receipt path. The journal
uses PostgreSQL time and the immutable plan for the expiry decision before
revoking execution. It does not schedule itself or assert termination.
An installation can run `RunnerDeadlineController.run(stop_event)` with an
explicit cleanup API and current policy. The loop scans only that organization
and installation, passes each bounded page through the same Stop dispatch,
and honors the caller's stop event between requests. Startup integration is
owned by the installation.

`PostgresClusterStarter.start(org, attempt, owner_token, owner_epoch, revision)`
re-observes the approved cluster prerequisites, claims Start and submits a
single Job through the durable create protocol shared with Provision. Its
return is an acknowledged `OwnedResource`. `mark_running(proof, current_workload_policy)`
verifies `SignedEngineStart` with the monitor key pinned at construction and can
require the exact revision captured when a remote evidence request started.
The proof contains the exact workload claim, consumed input
digest, container ID and timestamps. It requires the live Job and matching
single started, non-restarted container and repeats locked authority checks.
The monitor and coordinator require explicit deployment integration.
[Start contract](../../docs/architecture/ai-56-runner-lifecycle.md#starting-the-job-and-recording-running)

`PostgresClusterStarter.inspect_current_job(org, attempt, revision)` uses the
signed Ready installation for the Kubernetes HTTPS authority and CA. It checks
the current policy, revision, recovery epoch and durable Namespace and Job
dispatch receipts before providing credentials for each read and before returning
the diagnostic. Inspection uses the historical cluster binding after the Ready
window closes. The Start path applies its own freshness and execution gates.

`PostgresClusterProvisioner.mark_ready(prepared, client, profiles, machine_size,
approval, trust)` verifies the staged host input and exact machine profile,
signed installation acceptance, current Kubernetes guard inventory, and signed
receiver read-back through `POST /internal/runner/input/v1/observe`. The bodyless
mutual-TLS request carries the delivery binding and a fresh challenge. Its
bounded canonical JSON reply contains signed metadata only. Settlement repeats
current PostgreSQL owner, operation, resource and input checks before recording
Ready. Job create authorization receives the concrete transport's
`cluster_connection_sha256` keyword and matches it against the accepted
HTTPS authority and CA. [Ready contract](../../docs/architecture/ai-56-runner-lifecycle.md#verified-preparation-and-ready)

`RunnerInputReceiver.retire` uses a trusted scoped resolver and the original
signed read-back to remove the exact ciphertext. Receiver processes serialize
publication and removal on the POSIX tenant directory. A durable delivery
marker precedes unlink and denies later writes for the same binding. The signed
retirement receipt binds the delivery, ciphertext and attempt revision. This
in-process entry point can provide evidence to the release monitor.

`RunnerWorkloadInputBroker` reopens the settled capsule only for a
short-lived attestation bound to the authenticated transport peer. It
requires the current Start receipt, exact Namespace/Job/Pod and node,
the plan's isolated runtime and a current PostgreSQL source check. Broker
reads and Running settlement both compare the isolation-sensitive Job template
and Pod settings against the immutable plan. The container must keep its image
entrypoint, exact environment, security context, mounts and resource bounds.
The comparison recognizes the API's default termination-message fields and
equivalent CPU, memory and ephemeral-storage quantities. Drift denies with
`WORKLOAD_INPUT_POD_PLACEMENT_MISMATCH`. The
private workload route is opt-in. Its bootstrap client checks the
received bytes against the trusted immutable plan before use.
No route, attester, Job deployment or lifecycle transition is activated.

`PostgresClusterProvisioner.deliver_input(assembler, prepared, client)`
reads the verified copy, writes a single durable `runner-input:<attempt_id>`
IN_FLIGHT effect and uses the fixed private mutual-TLS delivery endpoint.
The explicitly mounted receiver router checks authenticated transport identity
and PostgreSQL dispatch/source authority, writes a receiver-owned AES-SIV
capsule, then reads it back and signs its locator and request digest with
Ed25519. The host verifies the pinned signer and exact binding before effect
settlement. The attempt stays Preparing. Uncertain delivery fences replay.

`PostgresClusterProvisioner.prepare_input(assembler, parent, sources=...)`
requires the same authority journal and four acknowledged Provision resources.
It places the canonical input envelope in an encrypted temporary file bound
to the immutable plan and installation. `PreparedRunnerInput.verify()` reads
the stored encrypted bytes back, validates the envelope and rechecks source
policy and the Preparing operation. It returns only a plan checksum, input
checksum and byte count. The file is private to the host and the attempt
remains Preparing. [Preparation contract](../../docs/architecture/ai-57-input-assembly.md#disposable-host-preparation)

`RunnerMachineProfiles` resolves the exact labels `Standard`, `Large` and
`X-Large` to installation-owned `SandboxProfile` records.
`profile_admission.build_profile_admission(profiles)` renders a Kubernetes policy
and binding for those same three approved profiles. Jobs and Pods must match the
namespace's profile fingerprint, image digest, RuntimeClass, UID/GID, resource
requests and limits, and the memory-scratch size. Quantities compare by value,
including requests to the Pod resize subresource.
The installation owns applying and protecting the policy.
`profile_admission.build_runtimeclass_protection(profiles)` renders an
installation policy that freezes the registered RuntimeClass scheduling,
handler and overhead. The installer applies it after provisioning the classes.
It denies creation or deletion under a protected name while installed.
`PostgresClusterProvisioner.verify_prerequisites(profiles, machine_size, runtime_class)`
binds the selected profile to the current plan. It verifies the durable
prerequisite UID/effect chain and authority before and after Kubernetes reads.
The Kubernetes reads check the active namespace and recorded UIDs, pinned
RuntimeClass UID/handler/node scheduling/VM overhead, token-free service
account, exact deny-all policy and namespace policy list, observed unused
quota, and absence of the expected agent Job. The result is
`OBSERVED/CLUSTER_PREREQUISITES_MATCH`. The state remains Preparing.
See [observation contracts](../../docs/architecture/ai-56-runner-lifecycle.md#observing-preparation).

Cleanup review repairs validate resource type, Stop/Delete semantics and exact
integer revision before invoking caller authorization. Current DB claims still
recheck concurrency. Objects match their own (kind,name) rendered manifest labels
and namespace; Namespace is validated once. HTTP media types are normalized.

This package is inactive: no startup registration, execution backend, Kubernetes
credentials, HTTP endpoint, workflow dispatch or host fallback. The explicit
Kubernetes cleanup transport below is available only to an injected trusted caller.
Create checks the attempt lifetime and Job duration before durable authorization
and again immediately after it. The Job uses whole remaining seconds, with one
second of authorization headroom when at least two whole seconds remain.
Expired attempts or a Job duration that no longer fits abort before sending
without changing the authorized request bytes. The existing receipt path
settles a post-commit abort as UNKNOWN. Server-side deadline fencing remains mandatory.
Job manifests propagate the plan and profile digests, namespace UID and
deadline to the Pod template. The input and Running observers compare these
bindings on the live Pod against the immutable plan.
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
- `kubernetes_inspect.py`: plan-bound read-only Job and Pod diagnostics.
  `inspect_job` requires namespace and Job UID receipts and verifies the bound
  template with the shared workload comparison. It uses a bounded PodList
  selected by Job UID and checks the Pod's controller reference and template.
  Items may inherit their type from the verified v1 PodList.
  It reports fixed categories for scheduling, image failures, node loss and
  Job conditions, then rechecks the Job revision and namespace identity.
  Authenticated 404 yields ABSENT only. Results carry no proof of VM
  termination, replay authority, agent readiness or lifecycle settlement.
- Durable SQLite journal belongs to `storage/sandbox_runner.py`; see its guide.

Exact source scope, state/claim rules, integration gates and remaining work:
[AI-56 lifecycle design](../../docs/architecture/ai-56-runner-lifecycle.md).
No tests/imports/build/cluster/agent execution or other runtime verification run.

## AI-51/52/55 PostgreSQL migration source
Opt-in PostgreSQL ownership/effect journals and configuration/history import are
implemented under storage. Version2 execution history is archive-only with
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
request Job deletion. Guard deletion after Start requires the current
termination receipt and observed Job absence.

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


Cleanup authorization must return literal True for each mutation. Workload verification rejects hostAliases, imagePullSecrets and non-default hostUsers alongside the existing exact security context.


Install the network and namespace admission bindings together. Runner cleanup credentials require the additional exact-resource retire RBAC verb for the deny-all NetworkPolicy and Namespace. This is cluster-side authorization in addition to the existing journal, UID and independent termination gates.


The approved-profile renderer pins the Pod activeDeadlineSeconds field to profile.deadline_seconds. Job creation retains its absolute bound, and live Job/Pod read-back rejects removed or modified Pod caps and out-of-profile Job duration. The admitted Job controller identity is checked by Pod admission; a different installation controller must be explicitly granted the scoped synthetic launch verb.

The approved-profile CEL policy checks activeDeadlineSeconds presence before comparison, so a missing field yields a normal denied admission decision instead of an evaluation error.
