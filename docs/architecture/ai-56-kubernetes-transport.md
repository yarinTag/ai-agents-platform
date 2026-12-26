# AI-56 inactive Kubernetes transport

Source extension to [the lifecycle contract](ai-56-runner-lifecycle.md).
This is an unregistered transport, not an executable Runner. No cluster calls,
tests, imports, builds, startup or runtime verification were performed.

## Explicit host inputs

`runner.kubernetes_transport.KubernetesTransport(plan, connection, token_provider,
authorize)` accepts one immutable RunnerPlan, explicit ClusterConnection, fresh
host credential callback and current mutation authorization callback. It has
`get(path)`, `create(kind, namespace_receipt=None)`,
`delete(resource, namespace_receipt=None)` and close/context-manager methods.
There is no kubeconfig, environment credential discovery, arbitrary manifest,
startup registration, workflow dispatch or automatic retry.

ClusterConnection requires a root HTTPS server URL and explicit CA PEM; hostname
verification and TLS 1.2 minimum are required. Only the supplied CA is loaded.
HTTP redirects and environment proxies/CA settings are disabled. Credentials are
obtained for each request and never included in exceptions. These choices use
HTTPX's documented [SSLContext](https://www.python-httpx.org/advanced/ssl/) and
[environment isolation](https://www.python-httpx.org/environment_variables/).

I/O timeout is 1–10 seconds; response budget is 1–30 seconds checked between raw
reads. One pending blocking I/O may outlast that budget; this is not a hard total
wall-clock deadline. Requests are bounded to 64 KiB, responses to 1 MiB;
compression, duplicate JSON keys, nonfinite numbers and non-object JSON reject.

## Fixed request and receipt scope

Only five planned objects can be addressed: Namespace under `/api/v1/namespaces`,
ServiceAccount and ResourceQuota under that namespace's v1 collections,
NetworkPolicy under networking.k8s.io/v1, and Job under batch/v1. GET/DELETE use
their exact planned object paths; POST uses only their collection paths.
Create re-renders the closed governance bundle and adds top-level annotations
`platform.ai/plan-sha256`, `platform.ai/profile-sha256`,
`platform.ai/deadline-at` (absolute Unix timestamp string), and for namespaced
objects `platform.ai/namespace-uid`. Pod template permissions are not expanded.

Every mutation requires `authorize(plan_sha256, action, kind,
request_body_sha256, namespace_uid)` to return exactly True. Job creation also
supplies the actual transport's `cluster_connection_sha256` keyword. PostgreSQL
Job authority matches that digest to the signed Ready installation evidence.
Failure denies the individual request before dispatch. Child creates require a live Namespace read
matching its acknowledged UID and plan annotation. Create requires a valid plan
lifetime. Job `activeDeadlineSeconds` uses the whole remaining seconds with one
second of headroom when the remaining duration is at least two seconds. The
transport checks absolute lifetime and the encoded Job duration both before
and immediately after authorization. If the authorized bytes no longer fit
the time budget, the host sends no request and does not recompute its digest or
retry. A post-commit abort goes through the existing UNKNOWN settlement.

Only HTTP201 with exact API/kind/name/namespace, expected metadata and a valid
cluster-returned UID yields OwnedResource. A valid UID with changed metadata is
retained privately on ClusterTransportError.resource for durable reconciliation.
409 never adopts an object by name. Authenticated well-formed v1 Status NotFound
404 alone maps GET to None. Other responses remain errors without provider bodies.

Delete sends v1 DeleteOptions with exact UID precondition and Foreground
propagation, consistent with Kubernetes [API deletion semantics](https://kubernetes.io/docs/reference/using-api/api-concepts/).
Only a matching object or successful Status with matching UID acknowledges it.
404 or an absent parent namespace yields diagnostic ABSENT. Both ACKNOWLEDGED
and ABSENT have `termination_verified=False`; neither proves process termination,
volume/network removal or Released.

Errors distinguish NOT_DISPATCHED, explicit API REJECTED, ambiguous UNKNOWN and
READ_FAILED. REJECTED requires a well-formed numeric-code v1 Failure Status and
one recognized pair: 400/BadRequest, 401/Unauthorized, 403/Forbidden,
404/NotFound, 405/MethodNotAllowed, 406/NotAcceptable,
409/AlreadyExists or Conflict, 410/Gone or Expired,
413/RequestEntityTooLarge, 415/UnsupportedMediaType, 422/Invalid.
Timeout/throttling (including 408/429), unknown or malformed reasons remain
UNKNOWN; no automatic retry follows any result. This conservative client rule
does not grant replay or assert anything about earlier durable effects.
NOT_DISPATCHED applies to one HTTP request, never to earlier effects
in a durable Provision/Start operation. The future controller must journal each
UID immediately, including late error receipts, and fence ambiguous requests.
No journal controller, cleanup claim, Ready/Running/Released validator or durable
reconciliation is connected by this extension.

## Remaining activation gates

`runner.provisioning.PostgresClusterProvisioner(authority, connection,
token_provider).provision_next()` is an explicit inactive host composition.
Under current ownership/operation locks it requires an ordered prerequisite
prefix with matching successful create effect receipts and epochs, no unresolved
effects, and current policy. It then creates at most one next Namespace,
ServiceAccount, NetworkPolicy or ResourceQuota via the concrete TLS transport.
The callback commits dispatch authority; success or transport error is passed
to the atomic receipt methods. Database locks never span HTTP.

All four acknowledged prerequisites cause a no-I/O None return; no Job is ever
selected and Preparing/STARTED is retained. This is not Ready or a successful
full Provision lifecycle. No retry loop, controller registration, workflow wiring
or credential discovery exists. Failure to persist a result raises sanitized
ProvisionReceiptPending with private digest/optional UID; the durable intent
remains fenced pending reconciliation. Ambiguous authorization commit can also
leave an intent even if permission never returned; do not infer safe replay from
an HTTP NOT_DISPATCHED error. Process loss can still require external UID evidence.
Real PostgreSQL + loopback HTTPS negative integration source cases were added to
required CI without simulated cluster success; none were executed.

The same explicit receipt handler has `fail(request_sha256, kind, error)` for a
trusted ClusterTransportError after durable dispatch permission. Original plan,
tokens, epochs and exact request digest must match. REJECTED atomically records a
FAILED effect with a bounded categorical rejection receipt; UNKNOWN or
NOT_DISPATCHED records UNKNOWN with no terminal receipt. Optional error.resource
is allowed only for UNKNOWN of the same kind and is stored in that transaction.
The attempt becomes revoked with operation_state=UNKNOWN and retained token,
CleanupFailed unless already Stopping. Unknown repeats and exact failed repeats
are idempotent; a UID contradicts a later definitive rejection, and terminal
SUCCEEDED/FAILED effects cannot be rewritten. No provider body is persisted.
An intent committed before a definitely unsent HTTP error still cannot reset:
manual/reviewed reconciliation remains necessary. Database failure leaves the
original IN_FLIGHT intent; the future controller must stop and must not retry.
No active controller invokes these methods yet. Real PostgreSQL source cases
exercise failure fencing and a trigger that rejects revocation after UID/effect
updates, requiring all changes to roll back together; they were not executed.

Explicit inactive success receipt handling is available through
`PostgresClusterCreateReceipts(authority).acknowledge(request_sha256, resource)`
in storage.runner_cluster_receipts. Under installation→attempt→effect locks it
validates the original ownership/operation token, epochs, stored plan and request
digest. The UID, canonical create effect receipt and both history events commit
together. Matching SUCCEEDED repeats are idempotent; replacement receipts and
FAILED/undispatched effects reject. Late IN_FLIGHT/UNKNOWN acknowledgement may
settle a create after cancellation/recovery, but never clears revoked/UNKNOWN
attempt state or declares Ready/Running/Released. Only trusted transport success
may call it; metadata-drift errors retain UNKNOWN and use raw UID storage instead.
There is no endpoint or automatic controller. Automatic error recovery, cleanup,
authorized input staging/readiness and server fencing remain open. Real isolated
PostgreSQL source cases include SQL-trigger failure/rollback; none were run.

An inactive host callback is now available as
`storage.runner_cluster_dispatch.PostgresClusterCreateAuthority(journal, plan,
owner_token, owner_epoch, operation_token, current_policy)`. It uses existing
installation→attempt locking, checks both tokens and current lease/recovery,
matches the stored plan, requires ordered acknowledged Namespace, ServiceAccount,
NetworkPolicy and ResourceQuota receipts before Job creation, and checks the
exact durable namespace UID. Provision requires Preparing; Start requires Ready.
The mandatory current_policy(cursor, plan) must read current authority/profile/
budget gates without external I/O or transaction changes; no policy default exists.

Before returning True it commits a sandbox_runner_effects IN_FLIGHT row keyed by
`cluster-create:{attempt_id}:{kind}`, with exact request digest and ownership/
recovery epochs, and CLUSTER_CREATE_DISPATCH_STARTED history. Existing intents
never authorize another send; unresolved effects prohibit further dispatch.
The trusted closed renderer supplies the body hash; arbitrary callers must never
be exposed to this callback. There is no automatic response settlement, receipt
recording, readiness transition or wiring. A crash or expiry after commit retains
uncertainty even if HTTP was never sent. Future reconciliation must handle this
without resetting the row or adopting names. This closes a client-side durable
intent gap, not the post-commit authorization race described below.

`test_runner_cluster_dispatch.py` defines real disposable PostgreSQL cases for
concurrent permission, rollback on denial, stale ownership/operation, ordering and
durable uncertainty. It is selected in required PostgreSQL CI but was not run.

A namespace pre-read cannot atomically prevent deletion/recreation between read
and mutation. The callback cannot enforce authority changes after dispatch.
Absolute annotations do not enforce expiry, and relative Job deadlines alone
cannot account for network/controller delay. Activation therefore still requires
reviewed cluster-side admission and broker fencing for current namespace UID,
plan, authority/epoch and absolute deadline, plus actual Kata/Cilium evidence.
Input staging/readiness, operation-journal integration, per-effect recovery,
process/VM termination and partition-safe cleanup remain prerequisite work.

## Source cases, not executed evidence

`test_kubernetes_protocol.py` defines strict pure decoding/receipt cases.
`kubernetes_https_support.py` and `test_kubernetes_transport_https.py` define a
real loopback TLS error/redirect server, CA rejection, fresh credentials and
proxy isolation cases. Its error-only POST/DELETE cases check ambiguity and one
dispatch; denied-authority cases expect no HTTP request. No successful Kubernetes
execution is simulated. These
two test modules are selected in backend runtime CI, but were not run here.

`test_kubernetes_transport_live.py` is excluded from that CI selection. It requires
explicit `RUNNER_TEST_KUBERNETES_MUTATIONS=isolated-cluster-only`, SERVER, CA_FILE
and TOKEN_FILE settings prefixed `RUNNER_TEST_KUBERNETES_`. It creates only unique
Namespace/ServiceAccount resources, checks receipts/conflict denial, denies Jobs
and attempts UID-scoped cleanup. An ambiguous create without a UID requires
operator reconciliation; polling absence never certifies VM termination. It may
only be executed later against an explicitly authorized isolated cluster.
