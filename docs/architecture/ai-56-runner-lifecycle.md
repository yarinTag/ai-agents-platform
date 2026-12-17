# AI-56: durable isolated Runner lifecycle

Ticket: https://trello.com/c/rWYD4MJn. Stacked on AI-53 security foundation.
Status: initial source slice; not a working Kubernetes execution backend.

## Scope and decisions

Build the Runner control-plane contract independently of model engines. A Job
gets scoped input and short-lived broker authority, never platform credentials
or Kubernetes administration. Each attempt owns a separate namespace, VM-isolated
Job and writable copy; persistent state is promoted through the separately
authorized version service. No shared writable checkout, Docker/host fallback or
inferred permission from a profile fingerprint.

AI-51 has an approved pilot product baseline; installation and cluster acceptance
remain outstanding. AI-52 and AI-55 have not delivered the accepted production
durable state/fencing substrate. This
change does not substitute a local journal for their HA/production acceptance.
It implements immutable plans, an opt-in SQLite claim journal and read-only
Kubernetes reconciliation contract. The later inactive
[HTTPS transport extension](ai-56-kubernetes-transport.md) supplies concrete
request/receipt source, without journal/controller wiring or cluster calls.
The optional PostgreSQL path includes the pre-Job Ready gate, Job dispatch
and evidence-based Running, termination and release settlement. Backend
registration and production acceptance remain open.

## Verified preparation and Ready

`PostgresClusterProvisioner.mark_ready` requires the exact staged host input,
an operator-selected machine profile and unexpired Ed25519 installation
acceptance. The acceptance pins the tenant, installation, profile, RuntimeClass,
cluster and recipient HTTPS authorities and CA hashes, and recipient identity
and signing key. It references acceptance records for VM isolation, admission
fencing, network enforcement and bootstrap input. The installation signer is
independent of the recipient signer.

The coordinator verifies current Provision ownership and the settled signed
input delivery, observes the actual RuntimeClass, guard resources, quota and
network policy inventory, then asks the private recipient to reopen the sealed
payload under current authority. The recipient signs the original delivery
and capsule digests with a fresh controller challenge. The response contains
only signed metadata. A second locked preparation check requires the same
revision, signed delivery and prerequisite UIDs before settlement.

The journal inserts `runner-ready:<attempt_id>` as SUCCEEDED and changes
Preparing/STARTED to Ready/IDLE with `READY_VERIFIED` history atomically.
The receipt expires at the earliest of the plan deadline, owner lease,
installation expiry and the installation's observation limit of up to 300
seconds from the start of observation. Start intent and Job dispatch both
verify the persisted digest, signatures, exact owned resources, current
epochs, input binding and current source authority. Job dispatch also matches
the transport's HTTPS authority and CA against the installation receipt.
Stale or revoked evidence
fails before either mutation. This step creates no Job. Cluster admission
enforcement and production acceptance remain separate requirements.

## Starting the Job and recording Running

`PostgresClusterStarter.start` checks the exact Ready revision, owner, current
policy and accepted cluster connection. It re-observes the planned prerequisites
before claiming Start. At dispatch, PostgreSQL rechecks authority and commits the
Job effect as IN_FLIGHT before the HTTPS request. A validated create reply
atomically acknowledges the Job UID and settles the effect. The attempt stays
Ready with Start active while the attested Pod bootstraps. A proven unsent
failure may clear the Start claim only if the locked journal has no Job effect.
Ambiguous and rejected dispatches use the existing fences. There is no
automatic replay or adoption by name.

`mark_running` accepts a private `SignedEngineStart` from a pinned, independent
monitor that observed consumption of the exact input and engine startup. The
signature binds the existing workload identity, input digest, exact container ID,
and start and observation timestamps. The controller observes the exact live
Namespace, Job and Pod on the pinned cluster, including the matching started
container with zero restarts. The transaction revalidates the signed observation
within 30 seconds, the current claim, Job and delivery receipts, and input
authorization before recording the `runner-engine-start:<attempt_id>` effect
and changing Ready/Start/STARTED to Running/IDLE. Once settled, the Start-phase
input broker no longer accepts new reads for that operation.

Installation must supply the trusted monitor and attest its observations
independently of model output. This source path has no startup registration.

## Verified termination and release

Stop revokes access before requesting exact UID-bound foreground Job deletion.
The optional PostgreSQL cleanup coordinator can then accept
`TerminationObservation` signed by the independently pinned cleanup monitor.
It binds the revoked attempt and current installation recovery epoch, accepted
HTTPS authority and CA, Namespace UID, Job UID and durable Job request digest.
The signed statement references evidence that all attempt workloads terminated
and cannot restart, including across a partition or node recovery. An unreachable
node without that evidence keeps the guards in place. The initial observation
must be less than 60 seconds old. Its durable fence remains usable in the same
recovery epoch. Guard reservation and final dispatch both recheck the receipt and
block unresolved cluster creation. The HTTPS controller also observes Job
absence before removing a guard.

The separate `ReleaseObservation` binds the exact current attempt revision,
owned resources and cleanup receipts. It references proof of runtime and storage
removal, network teardown and broker credential revocation. The releaser requires
no unresolved effects or cleanup requests, reads the owned objects and attempt
Namespace on the pinned cluster, and requires typed NotFound responses. The
second locked check repeats policy, evidence and revision checks. The release
receipt, `RELEASE_VERIFIED` history and terminal Released state commit together.
Recovery rotation preserves Released and the evidence history.

The independent monitor and its partition-safe infrastructure evidence require
installation-specific integration and acceptance. These explicit entry points
are unregistered with startup or workflow execution.

## Private lifecycle monitor

`RunnerLifecycleMonitor` reads the current authorized attempt revision and
requests one engine-start, termination or release observation on
`POST /internal/runner/monitor/v1/observation`. Mutual TLS uses explicit client
credentials, a pinned server CA and a fixed HTTPS authority. The private
ingress supplies the verified peer to the monitor policy. The bounded
canonical JSON request carries organization, installation, attempt, phase,
revision, current recovery epoch, plan and cluster digests, and a fresh random
challenge. The release query also binds the cleanup receipts digest.

The response contains a separately signed engine or cleanup proof and the
monitor channel's Ed25519 signature over the exact query digest and proof.
Settlement still checks the underlying signer, evidence age, current policy
and cluster state. Redirects, retries and inference from provider errors are
disabled. A missing or mismatched proof leaves lifecycle state unchanged.

The optional POSIX monitor spool holds independently signed canonical JSON
files, named by SHA-256 of the tenant, installation, attempt and phase tuple
using `observation_filename`. The deployment-owned collector writes private
regular files by atomic replacement in the monitor's explicitly configured
private directory. The monitor uses anchored descriptors and rejects links
and concurrent file mutation. The release collector can obtain the current
receipts digest through `PostgresClusterReleaser.receipts_sha256`. Infrastructure
must supply authentic engine, VM/node, storage and network evidence. Spool
presence alone supplies no lifecycle authority. Nothing is mounted by default.

## Plan and authorization boundary

`runner.models.RunnerPlan` stores schema_version=1, nested SandboxAttempt (tenant,
attempt ID, profile hash), full SandboxProfile (image/resources/runtime/overhead),
initiator_id, agent_id, environment_id, domain_id, base_version, config_revision,
input_sha256, requested_at and deadline_at. IDs are bounded, strict and nonempty.
Deadline is an absolute server Unix timestamp; preparation and execution together
must fit profile.deadline_seconds. Retries/restarts do not reset it. Canonical
SHA-256 changes for any plan change. Profile/attempt binding is revalidated before
persisting and inspecting. No command, secret or arbitrary PodSpec is accepted.

Only a trusted future Runner admission service may construct plans. It must read
current tenant/user/agent/environment/domain authorization, profile registry,
current budget and fencing epoch before creating or continuing an attempt. The
journal does not perform those authorization checks and is not an API. Do not
expose its internal rows or claim tokens as a client-controlled execution surface.
Production migration must preserve tenant ownership and durable attempts; no
current database is opened or migrated by importing these source modules.

## Journal schema and transaction contracts

`storage.sandbox_runner.initialize(conn)` explicitly creates sandbox_runner_attempts
only on a supplied connection. It is not registered in schema initialization or
DatabaseManager. RunnerJournal accepts a transactional connection factory; normal
exit commits, failure rolls back, sqlite3.Row is required. Every mutation takes
BEGIN IMMEDIATE. Schema columns:

| Column | Contract |
| --- | --- |
| organization_id, attempt_id | Composite primary key, all reads/writes tenant scoped |
| plan_json, plan_sha256 | Full immutable plan and canonical fingerprint |
| state | Requested, Preparing, Ready, Running, Stopping, Released, CleanupFailed |
| revision | Starts at 1, increments on effective mutation |
| revoked | 0 or 1, sticky; stop/unknown outcome revokes |
| operation | Provision, Start, Stop, Delete or null |
| operation_state | IDLE, STARTED, UNKNOWN |
| claim_token | Random internal claim fence; never credentials for the agent |
| resources_json | At most five exact planned kind/name/UID acknowledged receipts |
| reason, updated_at | Server-owned bounded reason code and Unix timestamp |

No organization FK/cascade is added to this standalone source journal: deleting
an organization must not silently destroy the only cleanup receipts for a live
Job. Production integration needs explicit tombstone/retention semantics in AI-52.
This journal is not a complete audit history, distributed lease system or HA DB.

- `create(plan)`: idempotent only for the exact plan in the same tenant/attempt;
  changed plan conflicts. New entries require a currently valid lifetime.
- `claim(org, attempt, revision, operation)`: revision CAS plus no outstanding
  effect. Provision: Requested -> Preparing; Start requires Ready; Stop requires
  Stopping; Delete requires Stopping/CleanupFailed. Provision/Start reject expiry
  or revocation. The claim is recorded before any future external operation.
- `record_resource`: capture every acknowledged UID immediately, including late
  create responses after cancellation. Requires the same active token and planned
  object identity; Provision cannot record a Job and Start can record only a Job.
  A replacement UID conflicts. Labels/name matches cannot adopt existing objects.
  Late receipts with the exact retained token are accepted even after UNKNOWN;
  adding provenance never clears the unknown fence or revocation.
- `finish(..., NOT_DISPATCHED)`: clear only a definitely unsent operation with no
  recorded effects. Preparing returns to Requested unless cancellation has already
  moved it to Stopping. Existing effects are conservatively rejected, even if they
  predate this claim; a future per-operation receipt ledger must refine this.
- `finish(..., UNKNOWN)`: retain the claim and resource records, revoke authority
  and enter CleanupFailed. No automatic replay, lease expiry takeover, retry counter
  reset or operator-provided success boolean exists. A crashed STARTED claim stays
  fenced until explicit future reconciliation; it is not automatically reclaimed.
- `request_stop`: idempotently persist revocation and Stopping before cleanup.
  Preserve STARTED/UNKNOWN claims and all UIDs. Late acknowledged effects remain
  recordable. Stop never declares termination or releases resources.

## Read-only Kubernetes adapter contract

`inspect_job(reader, plan, owned)` builds paths from validated plans and expected
manifest names, not user URLs. ClusterReader.get must use a fixed trusted cluster,
authenticated TLS, no redirects/environment auth, deadlines/response bounds, and
map only authenticated HTTP404 to None. Errors and malformed data yield UNKNOWN
without provider bodies. The inactive concrete transport extension now supplies
this read interface; it does not establish verified lifecycle transitions.

The inspector first verifies the recorded namespace UID, then exact Job UID and
profile annotation. A replaced namespace/Job is UNKNOWN. API-defaulted or mutated
templates are UNKNOWN until a reviewed structural comparison is supplied; no
generic ignore-unknown-fields policy is used. Conditions report TERMINAL only for
unambiguous Job Complete/Failed; PRESENT does not mean the agent is ready. ABSENT
does not prove that a partitioned node stopped its process. Neither absence nor
terminal Job conditions may advance Released or clear UNKNOWN effects.

## Observing preparation

The host supplies a `RunnerMachineProfiles` record with full reviewed
`SandboxProfile` values for `Standard`, `Large` and `X-Large`. The labels
have no built-in resource defaults. The selected profile must match the
entire profile already fingerprinted by the immutable attempt plan.

`PostgresClusterProvisioner.verify_prerequisites` starts from the four
ordered, acknowledged create receipts in a current Preparing/Provision
attempt. It rechecks the same revision, scope, lease, policy and effect
provenance after the reads. The cluster transport uses only the exact named
resource paths, the plan's named RuntimeClass and a complete list of the
attempt's namespace NetworkPolicies. The observer checks the following.

- The approved RuntimeClass UID, handler and node scheduling fingerprint
  match operator-supplied pins. Its CPU and memory overhead match the plan.
  The scheduling hash binds the map of node selectors and the ordered list of
  tolerations. [Kubernetes RuntimeClass](https://kubernetes.io/docs/concepts/containers/runtime-class/)
- The namespace is active, its required labels and dispatch annotations match,
  and the service account has automount disabled and no named secrets.
- The namespace contains only the expected deny-all NetworkPolicy. Its
  name/UID, resource version, empty selector, ingress and egress deny rules
  match the named GET and list responses. Other cluster-wide policies, CNI
  behavior and the effective network boundary require separate evidence.
  [Kubernetes NetworkPolicies](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
- The exact plan quota appears in both `spec.hard` and `status.hard` with
  zero usage. The comparison recognizes equivalent CPU and memory quantities.
  The expected agent Job is absent. [Kubernetes resource quotas](https://kubernetes.io/docs/concepts/policy/resource-quotas/)

The successful result is `OBSERVED/CLUSTER_PREREQUISITES_MATCH`. The method
performs no mutation and leaves the durable attempt in Preparing.
The Runner also verifies the encrypted opaque input in a disposable host
file. [Host input preparation](ai-57-input-assembly.md#disposable-host-preparation)
The private recipient can acknowledge verified opaque storage independently
of the host. [Signed recipient delivery](ai-57-input-assembly.md#private-recipient-delivery)
The workload broker can serve the delivered input only after the exact
Start Job and its independently attested Pod exist. [Workload input consumption](ai-57-input-assembly.md#workload-input-consumption)
Workload integration, VM/node attestation, CNI tests, server-side admission fencing,
and live Runner lifecycle acceptance remain separate gates. The isolated
local tests compare Kubernetes object shapes and exercise existing SQLite
contracts. Disposable kind CI also compares real API observations for all three
machine sizes, including quota status and rejection of a second NetworkPolicy.
The RuntimeClass fixture exercises API metadata with `runc`. VM execution and
network enforcement require a separate acceptance cluster.

## Deadline Stop

An authorized installation controller can call `dispatch_expired_job` for a
specific tenant and attempt. The coordinator selects the exact acknowledged
Job UID from the journal. The locked PostgreSQL cleanup claim then checks the
immutable plan deadline against the database clock and atomically revokes
execution. The foreground DELETE and acknowledgement use the existing cleanup
protocol. Missing or ambiguous Job ownership remains a reconciliation case.

The opt-in `RunnerDeadlineController.run(stop_event)` polls a fixed organization
and installation with an injected cleanup policy and HTTPS client. It uses
bounded database pages and advances past candidates denied by current policy.
An unresolved or accepted cleanup will not dispatch again. A definitely unsent
Job cleanup becomes eligible after 30 seconds. The caller owns starting and
stopping the worker and the client lifecycle. Acknowledgement retains
`Stopping`. Independent process termination and release evidence are still required.

Disposable kind CI also exercises this path with a running, pinned fixture
container under `runc`. It observes the same container's terminated status
and removal of the owned Pod and Job after the controller's Stop. The fixture
uses a longer Kubernetes Job duration to isolate the controller. Production VM
termination and behavior during node partitions require independent evidence.

## Next implementation gates

Disposable Ubuntu CI tests nested hardware virtualization through the kernel's
KVM API. It installs the pinned Kata distribution in a dedicated kind node,
boots the Runner Job template using a test probe, and checks the distinct guest
kernel and boot ID, expected workload UID and real QEMU process. Foreground
Job deletion must remove both the owned Pod and the VM process. The production
Runner acceptance uses the full signed input, launch and cleanup receipts.
The disposable Kata cluster also uses pinned Cilium to check IPv4 and IPv6
TCP ingress, TCP egress and DNS. An unfiltered Kata control establishes network
reachability first. The protected Runner Job starts with its deny-all policy
already present, and the ordinary Pod control must remain reachable.
The journal acceptance on this cluster records prerequisite resource UIDs
through the real create transport. It stages and delivers the opaque input
over private loopback mTLS, verifies the signed receiver read-back, settles
Ready in PostgreSQL and dispatches an acknowledged Start Job. The fixture image
uses a pinned Python base and the exact local source and locked wheels. A
CI-only exec-channel relay carries the bootstrap client's end-to-end TLS
records to the private receiver. The fixture engine reads the verified
input from its memory-backed scratch, reports the input digest and guest boot
identity, and supplies the observed container identity to the independently
signed Running gate. The same valid input credential receives HTTP 403
after Running. The test binds QEMU to the Pod's CRI sandbox,
uses the scoped UID-bound Stop transport, and checks durable revocation and
the acknowledgement. The fixture monitor signs only after observing the
Job, Pods and QEMU gone and the CRI sandbox stopped. It also observes the
owned Pod's Cilium endpoint and memory-backed kubelet scratch volume disappear.
After termination verification, the same scoped transport deletes the
NetworkPolicy, ResourceQuota, ServiceAccount and Namespace in that order.
Each UID has a persisted cleanup acknowledgement and a live NotFound check.
The test repeats the still-fresh bootstrap proof after Stop and verifies
HTTP 403. The private receiver installs the attempt's signed CRL and
observes TLS certificate-revocation rejection with a successful control
certificate handshake. The fixture monitor observes the CRI sandbox and
Cilium agent endpoint also disappear. The test retires the settled encrypted
capsule through current PostgreSQL authority and verifies its signed receipt.
An independent monitor endpoint with distinct challenge-signing and evidence
keys supplies engine-start, termination and release observations. The
release coordinator rereads every recorded UID with a distinct read-only
credential that permits the fixed resource names after namespace removal.
The exact revoked revision settles Released, and recovery epoch rotation
preserves it. The approval, registry, certificate authority and observer
role belong to the disposable fixture. Production workload ingress, attestation
issuer and installation-specific lifecycle monitoring remain acceptance gates.
The lifecycle fixture runs three independent profiles in sequence with
Standard 500m/512Mi, Large 1000m/1024Mi and X-Large 2000m/2048Mi.
It rejects a different label for the captured plan, checks live quota
usage against Pod resources and RuntimeClass overhead, compares the CRI
container's OCI limits, and checks the actual kubelet Pod CPU/memory cgroup
of the owned QEMU process. The guest reports observable CPU and memory
capacity during input consumption. The operator remains responsible for
choosing size allocations in an installation.

The opt-in Job inspector uses acknowledged namespace and Job UIDs plus the
bound workload template. It reads a single bounded, Job-UID-selected Pod list
and checks the Pod controller and planned settings. It reports known
scheduling, image and node failure categories without including provider
messages. It rereads the Job resource version and namespace identity before
returning a positive observation. Results are read-only and confer no
authority to change lifecycle state or retire resources.

The explicit PostgreSQL entry point `inspect_current_job(org, attempt, revision)`
reads the historical signed Ready binding to pin the cluster and CA. It verifies
the current recovery epoch, attempt revision, policy and immutable successful
Namespace and Job create receipts before issuing cluster credentials and before
returning a diagnostic. The historical binding supports post-deadline inspection.

1. Complete approved AI-51/53 cluster profile, VM RuntimeClass/overhead/node proof,
   CNI and fail-closed admission. AI-52/55 supply production state and fencing.
2. Connect reviewed transport only after cluster admission/fencing and durable
   per-effect ledger integration. Provision namespace,
   token-free SA, quota and deny-all network in order. Record each UID, reject
   collisions; reconcile ambiguous creates without adopting names alone.
3. Stage the authorized input manifest and independently verify its digest and
   disposable copy before Ready. No model decides its own readiness.
4. Start creates exactly one approved Job after current policy/deadline/fence
   checks. Job activeDeadlineSeconds uses remaining absolute lifetime, not the
   original full timeout. No Job retry without a fresh attempt and authorization.
5. Reconciliation records Job UID and subordinate Pod ownership, node loss,
   missing callbacks, image pull/resource/CSI errors and cancellation. Never
   replay an UNKNOWN model/PR effect. Reconcile reads separately from mutations.
6. Stop revokes broker authority before terminating the whole process/VM tree.
   Delete uses UID preconditions, foreground propagation and observed cleanup.
   Released requires no in-flight effects, observed resource/volume/network
   removal AND reliable process termination evidence, including partitioned nodes.
7. Wire opt-in orchestration only after previous gates; no fallback. Add startup
   recovery, retention/tombstones and explicit audited operator reconciliation.

Acceptance requires real authorized Kubernetes tests for restart races, parallel
claims, cancellation during provisioning/start, late responses, lost nodes,
ownership replacement, image pull failure, capacity exhaustion, CSI failures,
admission failure and complete cleanup. Source-only SQLite tests cover initial
claim fencing and tenant/plan identity; they do not establish cluster behavior.
Tests, builds, imports, startup and live infrastructure verification were not run.

## Independent source review

A separate review agent inspected AI-53 and AI-56 source without modifying it or
running tests. AI-53 findings led to required fingerprinted VM overhead in quota,
single-character RuntimeClass validation and documented restricted image grammar.
AI-56 review identified loss of late UID evidence after UNKNOWN; record_resource
now accepts only the exact retained token for receipt storage while retaining
revocation and the UNKNOWN replay fence. A source regression covers that case.
The reviewer confirmed the fixes and found no further blocking defect in this
inactive slice. A duplicated validation block identified during re-review was
removed. This is independent AI source feedback, not human security certification,
executed tests or cluster acceptance evidence.

## Explicit Kubernetes Stop/Delete transport

`runner.kubernetes_api.KubernetesCleanupApi` takes an HTTPS origin, explicit CA file,
installation ID and fresh token provider. TLS hostname verification, proxy/environment
credential independence, redirect denial and bounded JSON/timeouts are enforced.
Only the canonical sandbox namespace and known resource paths are supported. Provider
bodies, credentials and arbitrary exceptions stay outside the categorical result.

`runner.kubernetes_cleanup.dispatch_cleanup(cleanup, api, org, attempt, revision,
operation, resource, authorize=...)` reads the immutable plan and exact resource
receipts from PostgreSQL. It requires a matching installation and recorded namespace
UID. The trusted authorization callback checks current cleanup policy before journal
reservation and again before the mutation. The journal revokes execution atomically
and rechecks its current recovery epoch/token immediately before sending DELETE.

Stop/Delete of a Job use [DeleteOptions](https://kubernetes.io/docs/reference/kubernetes-api/definitions/delete-options-v1-meta/)
with exact UID preconditions and Foreground propagation. A replacement before the
read is rejected locally; a replacement after the read is rejected by Kubernetes.
The response must acknowledge the same UID. Preparation failures or authenticated
absence settle NOT_DISPATCHED; failures after the dispatch boundary settle UNKNOWN.
A journal-settlement failure preserves uncertainty and requires operator inspection.
An already accepted or unresolved intent cannot dispatch again through this entry.

Namespace/network-policy/quota/service-account removal is restricted to the pre-Start
path with no recorded Job and no possible Start operation. Removing these protections
after work may have started uses the independent process/VM termination gate
above and requires observed Job removal.
REQUEST_ACCEPTED records only the API acknowledgement. Absence and foreground delete
acceptance do not establish Released, termination, isolation or staging readiness.

Required CI uses real PostgreSQL and a disposable loopback kind API, pinned to the
[kind v0.31.0 binary and node-image release](https://github.com/kubernetes-sigs/kind/releases/tag/v0.31.0).
Only suspended fixture Jobs are created. RBAC, UID races, TLS rejection, policy/recovery
changes and receipt persistence are verified through real APIs. The test credentials,
cluster and namespaces are disposable. Production startup, Provision/Start transport,
Kata/Cilium verification and agent/workflow integration remain separate gates.
