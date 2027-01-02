# Test source organization

AI-73 and AI-64 reserve WORKLOAD_STREAM_RESERVED once per attempt under the PostgreSQL owner lock. Duplicate attachments close without revoking the active stream. See [custom engines](../docs/custom-engine.md) and [pilot admission](../docs/runner-pilot-admission.md).

test_gitlab_drafts.py covers host credential isolation and blocked CI renames using local Git. The isolated PostgreSQL activation test also compares archived publication bytes against the source journal.

test_workspace_effects.py verifies binary Git patch replay and tamper rejection. Cache tests exercise isolation and concurrency. Runner fixtures check scoped restart settlement and exact container exit without live cluster acceptance.

runner_transfer_support.py exercises private artifact transfer, reviewer access, role revocation and quarantine on disposable PostgreSQL with signed storage fixtures. This does not qualify a cluster.

test_internal_inference.py covers offline route, price and response validation. runner_pilot_support.py checks rejection before engine start on disposable PostgreSQL.

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
runner_review_support.py exercises real installed approval routes, stale content, duplicate voting, expiry, rejection, cancellation and invalidated authority after quorum.

The pilot
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
runner_pilot_support.py exercises the installed HTTP routes through test_postgres_live_ports.py.

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
covers test_security_audit.py and disposable PostgreSQL restore and epoch tests.

AI-52 exercises v5 plus agent versions, quarantine, workflow receipts, schema
approvals and publication recovery in test_sqlite_cutover_fence.py,
test_workflow_agent_domains.py and test_workspace_effects.py. The isolated
PostgreSQL activation and archive RLS check lives in test_postgres_live_ports.py.

[Closed network controls](../docs/closed-network.md) pin broker TLS, database
and identity routes and require signed flow observations. The
[OIDC installation procedure](../docs/installation-oidc.md) covers audited
bootstrap, profile rotation, revocation and temporary recovery.

[Publication recovery](../docs/workspace-publication-recovery.md) documents the
SQLite workspace_effects journal, scoped reconciliation and late draft outcomes.
The [AI-54 benchmark](../docs/internal-model-benchmark.md) defines signed pilot.v2
observations. Passing local fixtures cannot qualify a model.

`test_offline_release.py` builds temporary signed OCI and reviewer fixtures.
Set HELM_BIN or install Helm on PATH to include real lint and render checks.
Install psycopg2 in the isolated test environment for DSN validation.
No registry copy, cluster installation or live database is required.

The shared pytest session uses a temporary SQLite file and configuration
directory. Session startup must refuse cleanup if the database singleton
points outside that session. Keep provider and integration fixtures isolated.

`test_workflow_resource_operator_api.py` verifies scoped resource-lock listing,
blocker diagnostics, clean-terminal retirement with audit logging, and
host-trusted Ed25519 interruption reconciliation with preserved `UNKNOWN` billing
holds. `test_backend_selection.py` verifies fail-closed startup backend config
validation. `test_postgres_live_ports.py` runs in PostgreSQL CI to verify v5 RLS
live ports, concurrent lock/budget fencing, and `STAGED` authority verification.
`test_runner_admission_policy.py` verifies fail-closed `sandbox_runner` profile
resolution and workflow preflight.

Repository script authorization tests compare independent current SQLite reads
with one read-only transaction (three alternating five-check samples). They
exercise stable within-check scope, fresh grant/membership/budget/policy and
revision/cancellation denial, removed metadata, read-only writes and expired
view access. The Docker dashboard benchmark alternates current authorization
strategies on the same encrypted cache entry.

`test_workflow_cleanup_recovery.py` exercises durable terminal lock retirement
after a new SQLite facade, stale cleanup proof denial, concurrent delegation,
actual Direct worker exit/callback ordering and review task accounting through
loopback HTTP. Unconfirmed outer cleanup retains the resource lock.

`test_direct_budget.py` uses real SQLite competing task reservations and a
loopback model endpoint reached via the ordinary chat worker subprocess.
It checks pre-dispatch refusal, the committed in-flight reservation, unknown
usage retention and task/department cancellation fences. Direct trace cases
also check three settled request rows with the actual task/execution links.
Pricing cases reject absent, contradictory and malformed usage counts.
Provider overrun records the observed charge and stops the task. Evaluation
acceptance separately verifies one task request and one judge request for
each execution, with no duplicate department spend. Active cancellation of
an actual streaming worker checks that its uncertain request remains held.
Workflow-history v5 preview verifies an actual standalone reservation survives
with its nonempty synthetic execution identity and unresolved-budget hold.

Hosted budget regression covers the shared same-connection spend calculation
with simultaneous real SQLite reservations, unknown outcome retention and
no double booking. The v5 archive authority test checks booked workflow and
authoring spend, unbooked and outstanding model reservations, manager scope
and denial when a reservation hold is missing.

Native encrypted backup acceptance covers both v4 and v5 archive targets.
The v5 restore includes all workflow-capability rows and verifies the
current-authorized evaluation and redacted tool-page read ports in the
separately restored database. Incorrect key or snapshot associated data fails
authentication before restore.

The v5 archive reader test covers current manager/member access, bounded
execution metadata with no tokens, UTF-8 page continuation and redaction,
exact execution/step/call matching, revoked membership and missing output
hold. Existing Direct trace HTTP acceptance verifies the shared page projection.

`test_workflow_history_migration.py` stages one synthetic evidence row in each
of the 15 new inventory tables, verifies exact preview and CLI digest, rejects
foreign/inconsistent lineage, checks every additional DML guard, and exercises
real PostgreSQL import/retry, sticky holds, tenant RLS, versioned stage/abort
and configured-source access. The legacy cutover test also verifies guard
extension from a confirmed thawed v1 source without changing its prior receipt.

Resource recovery tests exercise unconsumed expiry, denial of late activation,
same-resource successor admission, retention after activation or recorded
work, cancellation before dispatch and legacy lock column migration using
real SQLite. No active resource owner is released based on elapsed time alone.
The RabbitMQ case disconnects an unacknowledged consumer after the actual
webhook claim, advances its unused deadline in the test database and checks
that the real worker retires the old execution and completes a same-resource
successor with no old step, sandbox or dead-letter record.

Resource admission tests abort real SQLite lock insertion for new and queued
manual runs, scheduled occurrences and signed Telegram channel dispatches.
The interrupted claim preserves the queued state or absence of a new row and
creates no sandbox. An exact retry succeeds. Two simultaneous claims of the
same execution or different executions with the same resource produce one
RUNNING owner, and the Telegram case checks current verified input.

The resource-lock tests use a temporary SQLite abort trigger on lock deletion
to verify terminal-state rollback for normal completion and acknowledged stop.
Removing the trigger permits each settlement to release the exact owner.

The real repository script Docker acceptance uses normal `SandboxManager`
selection and checks that its run-tracking directory is released without a
generic Docker probe while the script uses and releases a pinned container.
The npm fixture downloader allows two connection-level retries for transient
registry transport errors and still validates exact HTTPS origin, HTTP status
and SHA-512 integrity before staging each package.

SQLite cutover tests verify application connection and schema startup refusal,
writer-lock serialization, missing/replaced source refusal, malformed control
and ordinary self-healing. The PostgreSQL abort/thaw test checks that the
same physical source becomes accessible only after its verified durable thaw
and a copied thawed source cannot inherit that authority.
Configured source cases also exercise strict configuration decoding, external
STAGED and local FROZEN denial, exact abort/thaw, a shared advisory lock held
for the local connection, unavailable target credentials after confirmed thaw,
missing-file denial after a fresh store construction,
successful `DatabaseManager` initialization and ordinary repository reads,
and invalidation of an old abort on an existing manager by a newly staged
cutover. The Direct worker
environment test verifies the authority configuration is stripped from shells.

`test_postgres_backup_recovery.py` uses the disposable CI PostgreSQL container's
native pg_dump/pg_restore tools. It encrypts one staged operational schema
backup with a fresh key, restores into a separately named database, and checks
the exact source digest, STAGED decision, all three recovery hold layers,
tenant RLS and decryption of a synthetic separately encrypted provider credential.

Dependency cache pipe coverage uses a real bounded pipe for gzip, legacy tar,
truncated and oversized entries. The Docker dashboard trial alternates
prefetched and sequential warm input against the same encrypted entry and
records both total time and input completion.
The native npm case vendors the public, hash-pinned `npm_native_cache_lock.json`
set, compiles better-sqlite3 locally with the pinned Node image and headers,
removes compiler intermediates and runs a real SQLite query. Warm runs check
the exact native binding digest from the cache publication.
The native fixture emits a bounded diagnostic if compilation or its
query fails, and the test rejects that result before accepting a sample.
The Dashboard benchmark also compares gzip levels 1 and 6 using separately
scoped cold archives and alternating warm runs on the same Docker host with
identical sources, image and script. The level-6 trial changes only the
test fixture's compression level and records both archive sizes and timings.
The native case asserts actual mount types, uid/mode, nosuid/nodev and the
noexec scratch boundary before loading SQLite. The Python Docker case executes
the cached copied venv interpreter. Invalid executable-mount combinations fail
before any Docker dispatch.

`runner_kvm_probe.c` is a bounded Linux host test for the prospective Kata
runner. It requires the guest vCPU to execute one HLT instruction via KVM.
`runner_kata_acceptance.py` exercises real Kata guest boot and foreground Job
deletion in the named disposable kind cluster. It verifies the guest kernel,
boot ID and UID and observes the Kata QEMU process exit from the node.
The same test exercises the generated deny-all policy on a real Kata guest
with dual-stack Cilium and compares it with unfiltered Kata and runc controls.
The RuntimeClass and the colocated runc control explicitly tolerate the
disposable control-plane node's scheduling taint.
`test_runner_kata_journal.py` starts from the real Kata guest evidence, provisions
the guard bundle through the Runner journal and verifies the signed input receiver,
Ready transition and actual Start Job acknowledgement. The locally built
digest-pinned fixture image runs `kata_workload_client.py`. The guest's actual
bootstrap client fetches the plan-bound input over mutual TLS through an
exec-channel relay. The engine process consumes the verified bytes from
private tmpfs and emits a content-free digest and boot identity. The test
settles signed Running and verifies that the valid bootstrap proof receives
HTTP 403 after Running. The owned Pod stays live for the UID-bound Stop. It verifies
PostgreSQL revocation and the Stop receipt, observes the Job, Pod and QEMU
disappear, and settles separately signed fixture termination. It asserts
the deny-all policy is protected until termination. The owned Pod's Cilium
endpoint and memory-backed scratch volume must disappear. The scoped cleanup
transport then deletes the NetworkPolicy, ResourceQuota, ServiceAccount and
Namespace, checking acknowledged UIDs and live absence. The receiver rejects
the controller identity and a stale revision, then retires the exact capsule
and verifies its signed receipt. The capsule storage test reopens the store
and verifies its durable marker denies republication across instances.
`kata_private_services.py` supplies independent fixture mTLS transport and a
real signed CRL. The revoked-attempt fence and signed CRL deny the workload
while a distinct control certificate still completes the TLS handshake.
`kata_lifecycle_checks.py` observes the live VM and owned resources and
interrupts the actual monitor socket before Running, termination and release
settlement. The unchanged journal and protected guard must survive the
interruption. Settlement proceeds after the scoped monitor reply is available.
The test observes the Cilium agent endpoint and CRI sandbox disappear,
assembles independent release evidence and verifies typed Kubernetes absence
with the read-only observer. The monitor authorizes the exact revision and
cleanup receipts. The Released journal and evidence survive recovery rotation.
Each machine-size label uses its own immutable test profile and isolated
attempt. The fixture rejects a different size at preparation, confirms
live quota usage, CRI-reported container limits and actual Pod CPU and
memory cgroup limits at the owned QEMU process. The guest reports its
online CPU and memory capacity. Each size completes Released before the
next attempt starts.

Runner prerequisite tests query the real kind Job and its unschedulable Pod
using a read-only token. They cover incorrect Job UID and invalid selectors.
Recorded Job conditions exercise terminal and contradictory status categories.
The PodList fixture also covers inherited type metadata and mismatched controller UIDs.
The artifact input integration uses real PostgreSQL and loopback TLS to verify
the diagnostic path, exact Ready cluster binding, successful create effect
requirement, revision and policy changes during observation.

The Direct workflow trace socket test reads multi-page UTF-8 output through the real runtime and checks redaction, model limits, SSE isolation, cross-tenant denial, and invalid step and page positions.

The operational inventory test verifies that populated local tool output rows leave the archive digest and table set unchanged.

`test_workflow_trace_browser.py` runs the built dashboard in Chromium against
real FastAPI, SQLite and the Direct worker. The loopback model fixture releases
each turn when the browser has verified the previous event. Dashboard CI sets
`WORKFLOW_TRACE_DASHBOARD_ORIGIN` (an explicit loopback preview) and
`WORKFLOW_TRACE_PLAYWRIGHT_MODULE` (an installed Playwright module) and requires
the test to run. These variables also enable standalone local execution. The
terminal trace fixture appends 555 events to check history after reload.
It verifies explicitly labeled Markdown code tokens have distinct computed
colors at completion and remain visible after reload.
It also checks the new saved revision after authoring retry options in Chromium.
`test_access_policy.py` checks the step event cursor boundary, ordered pages,
older summaries, filtering of unknown observation fields and revocation.
`test_workflow_evaluation_browser.py` exercises rubric authoring and revision
comparison in Chromium with real workflow executions, SQLite and a scripted
loopback Direct provider. It checks the stored revision scores and one settled
request per judge call. The dashboard CI job requires all four Chromium cases.
`test_mini_chat_trace_browser.py` streams from a real Direct worker through
the selected conversation, switches to a separate reserved session while that
worker is running, and reopens the owning conversation to replay its exact
Read/Edit activity, reasoning timing, diff and completion. The other
conversation retains its original placeholder and no real task or transcript.
The repository browsing Chromium case exercises an exact GitHub App repository in
real FastAPI/SQLite, saves selected branches in individual and shared workspaces,
reopens the shared workspace in Hebrew RTL, and opens the recorded PR changes.
It checks filtered branch suggestions, changed-revision and revoked-access
diff responses and the computed colors of added and removed lines.
The RabbitMQ acceptance also exercises consumer loss before workflow admission
and redelivery of a run already waiting on a DAG approval, with one execution
and one owner step retained respectively.
`test_direct_reasoning.py` covers legacy Claude 3.7 Sonnet thinking configuration,
including the minimum token limit and the unsupported older Sonnet model family.
`test_direct_provider_live.py` is an explicit manual acceptance of the real
Anthropic or OpenAI Chat Completions transport. It requires a dedicated project
key file, exact model prices and an approved total budget. Its isolated
workflow and chat phases use the production worker with per-phase spending
limits. See [operations runbook](../../docs/operations-runbook.md#manual-direct-provider-acceptance).
`test_workflow_evaluation_live.py` separately opts into the real paid provider
and compares two task-backed revisions under an unchanged exact-answer rubric.
Two generation caps and two durable judge reservations share the explicit
acceptance budget. Repeated evaluation must reuse both stored scores.
`test_github_app_live.py` is the explicit manual POSIX acceptance for two
dedicated GitHub App repositories. It exercises real branch discovery and
parallel shallow/sparse checkout and compares both persisted commits with
operator-supplied expected SHAs.
`test_github_app_draft_live.py` separately requires explicit isolated draft
publication authorization and a pinned Docker image. It exercises the real
GitHub App write transport, exact one-file workspace Edit, server-owned draft
publication receipt, authorized pinned diff and confirmed cleanup with a
local model fixture.
`test_workflow_impact.py` verifies the exact PR creation pin from the actual
local Git publication and reads the real changed file patch through the
recorded workflow audit. Repository browsing contracts reject malformed or
mismatched creation pins.
It checks that an anchored page survives a suffix append, rejects a changed
prefix and can be reopened with the refreshed anchor.

`hosted_sdk_container_probe.py` executes the native CLI and SDK connector
in CI with the actual private relay. The scripted broker uses a temporary
Unix socket and returns bounded fixture responses without external inference.
The same probe captures and verifies the sealed native transcript, restarts
the CLI with a fresh configuration directory and verifies identical session
identity, prior messages on the wire and an append-only resumed transcript.

`test_workflow_agent_session_acceptance.py` uses the signed Slack and GitHub
webhook routes, linked identities, the production session consumer, real
Direct subprocesses and a loopback model endpoint. It checks duplicate
delivery, persisted transcript reuse and resumed DAG completion after `/done`.

`test_workflow_script_docker.py` uses real SQLite, signed Workflow routes,
a temporary Git origin and the repository Docker sandbox. The local Git
fixture rewrites the approved repository URL only for this test and disables
Git HTTPS. The script checks the read-only mount, lack of Git metadata and
network isolation, then writes structured output. The DAG uses its exit code
and JSON to select one approval branch, then records the other as skipped
by completion. Malformed output fails the script and releases its workspace.
Run on a disposable POSIX Docker host with the explicit pinned image
in `WORKFLOW_SCRIPT_TEST_IMAGE`.
The installed Python dependency benchmark is in
`test_workflow_python_cache_docker.py`. It shares the same pinned Docker
fixture and supplies the phase measurement helper used by the npm benchmark.
The multi-repository case synchronizes both real Git ref lookups and moves one
origin branch during restoration. The Docker script receives the pinned
contents from both receipts and respects the selected sparse path. A local
signed GitHub App token endpoint confirms a separate read token for each repo
and the case verifies that only its own Git network commands receive that token.
The dependency cache case stages hash-verified pure Python wheels from `uv.lock`
before starting the networkless container. It installs and imports dependencies
in the virtual environment's package directory using the image's interpreter,
and switches fixture versions after a lockfile change. JUnit reports timings
for three runs with caching disabled and three cold/warm pairs. The test times
checkout, container startup, cache preparation, combined restore and script,
and cleanup. Writes to
the restored copy leave the stored archive intact. A lockfile change between
host hashing and container restore fails the run and releases its workspace.
`test_workflow_npm_cache_docker.py` installs checked dashboard tarballs with
offline `npm ci` in the networkless repository sandbox and renders the same
result with restored `NODE_PATH`. An authenticated invalid archive forces a
fresh installation in the same container and the next run restores the repaired
archive. A changed manifest forces a miss. JUnit compares three cache-disabled
runs with three warm runs and records cold and changed-lock workflow times.
The full dashboard case stages the locked Linux x64 package set from the npm
registry after checking each SHA-512 digest. It runs offline with the real
dashboard manifest, checks Vite's relative bin link and Rolldown's Linux binding
path, and reports encrypted archive bytes and the same median time comparison.
`test_repo_deps_cache.py` checks that compressed and legacy tar entries restore
private files. It also covers separate compressed and expanded bounds and a
truncated gzip trailer, which must fail before the destination is released.
Real pipe tests keep the sender open while both archive formats begin
extraction and check that only completed validation publishes the destination.
The compressed case feeds multiple input blocks before withholding the final bytes.
The PAX cases cover long paths, a payload spanning multiple reads, empty files
and the owner-only mode of regular and executable files on Linux. The npm
Docker benchmark records checkout, launch, cache preparation, script and
cleanup timings per sample.
Warm trials report when the host closes stdin. The encrypted archive fixture
also checks that truncation, appended data and an
incorrect authentication tag are treated as cache misses.
The directory-order cases accept implicit parents declared later and reject
file or link collisions in either order.

`test_direct_session_resume.py` uses signed Chat routes, SQLite and two real
Direct subprocesses against a loopback model endpoint. It checks that a tab
switch during inference leaves the new tab empty, the reply resumes the same
task and transcript, and an independent process cannot acquire the active
session lease. The backend matrix runs it on Linux and Windows.

`test_direct_mcp_acceptance.py` runs signed Workflow HTTP routes, the actual
Direct worker, a scripted loopback model endpoint and a real stdio MCP server.
It checks the department's exact resource inventory and durable read receipt,
redaction, credential isolation and denial before transport for an unknown
tool, a different resource and a grant revoked during inference.
Large connector report fixtures use short pytest case IDs so their payloads
fit the Windows test harness without expanding the `PYTEST_CURRENT_TEST` value.
`test_mcp_https_acceptance.py` starts a local TLS FastMCP server for
Streamable HTTP and SSE. It checks the expected GET/POST paths, a bearer
credential and its redaction, refusal with an unrelated CA, blocking
redirects, and refusal of an SSE-provided POST path outside the deployment profile.
It also passes an approved read through the hosted host broker and verifies its
receipt and denial on grant revocation.

`test_workflow_schedule.py` covers scoped schedule changes and SQLite overlap,
leases and stale authority. `test_workflow_cron_rabbitmq.py` follows an enabled
UTC slot through the actual scheduler and disposable broker to the workflow
worker. It checks deduplication, terminal status and one skipped conditional
step without inference. The broker test requires an explicit loopback
`WORKFLOW_CRON_TEST_AMQP_URL` with an empty `cron_acceptance` virtual host.
It also runs debounced webhooks through the worker's durable publisher,
checking that a held resource waits, an unrelated resource progresses and
release dispatches only the latest saved input.

Direct trace acceptance also checks a confirmed first-request 429 retry
with two task identities, rejection of disallowed retry configuration,
optional dependency skips and cancellation during the backoff interval.

`test_direct_trace_acceptance.py` drives signed Chat and Workflow HTTP routes,
the actual Direct subprocess, SQLite checkpoints and a disposable UTF-8 file.
A scripted loopback provider holds the response open while the test observes
a live preview, then drives Read and Edit. The fixture leaves the Anthropic
streaming flag unset and verifies the selected default Sonnet sends summarized
adaptive thinking. A real HTTP disconnect after Read
verifies replay continuity through Edit and terminal closure. The workflow
case verifies that the execution stream and step detail reach completion.
The loopback provider also pauses between a complete reasoning preview line
and the signed block's final frames. Both entry points observe the preview
before the model can finish and match it to the final summary's identity.
They check that only the completed frame has measured thinking-block time.
The harness uses no vendor credentials, Docker or external inference.
`test_chat_completions_trace_acceptance.py` runs the HTTP disconnect and replay
path with a loopback OpenAI-compatible provider. It assembles split tool
arguments and reads the owned file. An interrupted second stream cannot dispatch
its tool or retry. List and detail cost projections retain the known first-turn
charge and mark the total incomplete.
The fixture holds the second visible reasoning delta until the first has
arrived and verifies the completed delivery span in the replayed event.

Tool diff tests use actual temporary UTF-8 files to verify redacted
parameter/output samples, byte limits, private-path suppression and exclusion
of detail from metadata-only replay and global activity.

Task replay cases verify a conversation-bound cursor, denial for a mismatched
conversation, revocation after relinking, and that reading chat history does
not write a stale task snapshot.

`test_runtime_activity_stream.py` uses signed HTTP, real EventBus and temporary
SQLite to verify metadata projection, scoped replay, concurrent sequencing,
bounded-queue recovery and catch-up for events stored without a local wakeup.

`test_task_event_replay.py` uses signed HTTP requests and temporary SQLite to
check replay after duplicate event payloads, active checkpoint delivery,
stale cursors, stream reset, membership revocation and cancellation fencing.

`test_runner_monitor.py` exercises the private route, separate signed evidence,
challenge replay rejection over mutual TLS, and POSIX spool isolation.

`test_runner_cleanup_evidence.py` checks signature purpose, exact binding,
freshness, and the typed NotFound response over loopback TLS. Its isolated
PostgreSQL case covers signed termination before guard removal, an uncertain
cleanup blocking release and a terminal Released state after recovery rotation.

The workload input contract tests exercise the signed engine-start observation,
signature drift and live container comparison. The PostgreSQL input case
includes denied Start and Running observations against a real loopback HTTPS
error endpoint, a no-reset check after durable Job dispatch, and transaction
settlement under isolated signed evidence. The fixtures leave real cluster
acceptance to a separate environment.

`test_runner_readiness.py` covers independent signing keys, installation
scope and time bounds, fresh challenges, and private HTTP peer authentication.
The PostgreSQL input assembly case checks Ready settlement and revocation
before both Start intent and Job dispatch. The Job case also rejects a
different cluster connection digest. The localhost HTTPS test checks the
digest supplied by the actual transport callback.

`test_runner_workload_input.py` checks signed workload proof, live-object
comparison against recorded Kubernetes shapes, HTTP peer spoof rejection
and POSIX capsule read-back. Workload cases cover Job-template and Pod drift
in the command, arguments, environment, resource bounds and other container
settings, as well as accepted API defaults and equivalent quantities.
PostgreSQL input tests exercise exact Start,
delivery and source authority without a real cluster.

`test_runner_input_delivery.py` covers Ed25519 binding, wrong-peer rejection,
wire errors and POSIX encrypted destination read-back.
`test_artifact_input_assembly.py` verifies recipient checks on a real
PostgreSQL journal and source policy with no Kubernetes call.

`test_runner_prepared_input.py` exercises real encrypted temporary-file
write/read-back, corruption, cleanup, revocation and canonical scope.
`test_artifact_input_assembly.py` adds a Preparing check using the
PostgreSQL authority journal and local files without calling Kubernetes.

`test_runner_prerequisite_contracts.py` covers recorded Kubernetes object shapes,
quantity normalization, machine profiles, UID/version drift, extra policies and
an unexpected Job. The separate `test_runner_prerequisites.py` disposable kind
cases use the real HTTPS transport and scoped
read-only RBAC for Standard, Large and X-Large. The fixture also uses server-side
dry-run to check that each profile's admitted Job and Pod specs pass the Runner
comparison and that an extra container environment variable fails it.
The generated profile admission is exercised on the same cluster for each size.
It denies alternate images, RuntimeClasses, profile annotations and CPU requests
including through Pod resize. Equivalent Kubernetes quantity encodings are accepted.
The Standard case also checks that RuntimeClass metadata can be updated while
scheduling edits, overhead edits and deletion are rejected. The Pod isolation
cases deny dry-run requests naming a node or a custom scheduler.
The cases require a controller-reported empty ResourceQuota and reject an
additional NetworkPolicy. No Job is created.

The same module installs the explicit Runner NetworkPolicy admission resources
on disposable kind. It checks the baseline creation, API-denied extra policies
and changes to ingress, egress and Pod selection, and unchanged admission in
an ordinary namespace. These checks exercise API admission; packet filtering
requires the CNI acceptance environment.

`runner_cilium_acceptance.py` requires the explicit loopback `ai56-network`
kind context. The dedicated workflow installs dual-stack Cilium. Fixture Pods
on separate workers prove bidirectional TCP and CoreDNS UDP reachability before
applying the rendered Runner deny-all policy. The same traffic then times out
for the Runner while ordinary-namespace control traffic continues to work.

The disposable kind Job admission case recreates a namespace under the same
name and confirms that a Job carrying the former namespace UID is refused.
It checks missing bindings and plan, profile and deadline annotation drift,
and accepts correctly bound creation and updates. The persisted test Job is
suspended, so the fixture launches no Pods.
The PostgreSQL and kind cleanup test waits on the database clock to expire a
test plan. It verifies that early and unauthorized deadline cleanup leave the
Job intact, and that authorized expiry revokes the attempt and acknowledges
foreground deletion for its exact UID while retaining `Stopping`.
The same suite runs two installation deadline workers against one expiring Job
and checks that they settle one UID-bound claim and stop on the shared event.
The separate running-workload case uses a pinned Python image and a harmless
sleep process under `runc` on disposable kind. Its native Job duration is
longer than the journal deadline to isolate the controller Stop. A fixture-only
Pod finalizer retains the exact container's termination status for observation
before the Pod and Job disappear. The journal must remain `Stopping` without
independently signed termination and release evidence.
The same case installs the Namespace admission policy and verifies that the
API rejects rewrites and removals of plan and Pod Security metadata, permits
unrelated metadata changes, and completes Namespace deletion and recreation.
It also exercises server-observed Job deadlines, including a requested
duration past expiry, an already expired attempt with a client-supplied
backdated timestamp, and UPDATE attempts to extend or remove the duration or
change suspension. Shortening the duration remains permitted.
On Standard, the kind check installs Pod admission and confirms an expired Pod
and a missing UID binding are forbidden. It also observes an actual Job
controller create a bound Pod with no eligible node. The Pod remains unscheduled.
The same controller fixture installs the Pod isolation policy and verifies
that dry-run requests cannot override the command, add an environment entry,
alter the scratch mount, replace the image, or add an ephemeral container. The original
Pod spec and the real Job controller's Pod are accepted.

`test_runner_provisioning.py` covers a TLS read failure with the PostgreSQL
attempt still Preparing.

`test_claude_hosted.py` drives the broker projection along a fragmented
reasoning response against real SQLite accounting. It checks provisional
redaction, final replacement, connector-only suppression and interruption
before settlement, including observed completed block duration. The wire stays
private and unchanged.

`test_hosted_personal_sessions.py` covers the private checkpoint wire,
authenticated encryption, per-task lease contention, tenant budget attribution
and actor/key revocation using isolated SQLite and temporary files.
`test_hosted_workflow_sessions.py` adds signed Slack input with SQLite,
native checkpoint continuity, backend identity, source revocation,
undispatched failure, cleanup gating and cumulative DAG restoration.

`test_workflow_git_clone.py` covers the saved clone contract, sparse tree
validation and same-run consumer pins with isolated SQLite and FastAPI.
Its local Git test materializes selected files from a temporary fixture.
`test_workflow_gitlab_checkout.py` covers the workflow flag, explicit grants,
project and blob integrity, origin fencing and pinned replay. It uses SQLite
and the production HTTPS client with an explicit CA against a loopback FastAPI
endpoint. Both parent and submodule reads exercise the fixed project paths.
Clone tests cover the gitlink graph, nested mount placement and exact child
commit and credential selection. A temporary local Git fixture checks real
gitlink parsing.
`test_repo_deps_cache.py` checks encryption, scope isolation, expiry,
archive validation and cold/warm dependency flows through the workflow engine
with an isolated sandbox protocol fixture. The POSIX lockfile test uses real
files and rejects symbolic links in the selected path.

`test_github_app_auth.py` uses real SQLite connector configuration and
an offline FastAPI replay to verify the RS256 signature, exact requested
scope, receipt validation, key rotation and PAT compatibility.

`test_workflow_agent_sessions.py` uses signed Slack ingress and a real SQLite
session with seeded task evidence. It checks identity binding, deduplication,
claim fencing, `/done`, input text removal and binding revision revocation. It
also drives the persisted checkpoint through the real engine and checks that
FastAPI cancellation is rejected while a turn or sandbox cleanup is unconfirmed.
GitHub coverage issues and confirms a personal challenge through signed PR
comments, checks repository/PR/installation mismatches and duplicates, and
resumes the DAG through `/done` without external calls.

`test_workflow_resource_locks.py` checks key validation, cross-workflow locking
during a real approval wait, simultaneous FastAPI webhook coalescing, durable
offers, latest input and duplicate delivery fencing with SQLite.

`test_workflow_script.py` checks script YAML round trips, unavailable-model and
Playground preflight, current workspace grants and typed output used by a branch.
The tests use SQLite and registered API routes with no provider or Docker execution.

`test_workflow_branches.py` covers the bounded expression interpreter, typed JSON
output matching, real SQLite step rows and a FastAPI approval/resume sequence with
one selected arm, one skipped arm and a conditional join. No agent is invoked.

`test_mcp_profiles.py` exercises the registered connector route, current and
frozen profile scope, explicit department whitelist, exact resource admission and
HTTP/SSE URL policy with a temporary deployment file and SQLite. It uses no provider.

`test_hosted_mcp_shares_direct_scope_and_rejects_revocation` compares the two model
inventories using the same SQLite scope and an explicitly seeded completed receipt.
It checks broker alias, resource denial, credential redaction and current grant
revocation without running Docker, the SDK CLI or a live connector.

`test_workflow_schedule.py` uses SQLite and the registered FastAPI routes to
exercise current manager scope, revision checks, concurrent reservations, busy
skip, confirmation and reuse of the same delivery ID, and revoked authority.

`test_access_policy.py` covers the workflow activity response against isolated
SQLite and registered FastAPI routes, including cursor changes, terminal recovery,
malformed cursors, cross-organization denial and membership revocation during a wait.
A real local Read test checks successful and failed tool phases, cursor change,
and ordered details that omit tool inputs, file contents and file errors.
It also checks exclusive replay pages beyond 500 recent events, metadata
projection, stale position rejection and cross-organization denial.
Reasoning wire-contract tests cover adaptive Sonnet and Haiku 5.5, and the
provider-agnostic policy cases cover the refreshed Claude tier mappings.
`test_anthropic_stream.py` tests the local wire decoder without provider calls.
It covers split UTF-8 and SSE frames, private thinking signatures, assembled
tool input, cumulative usage, and rejection of incomplete or malformed streams.
`test_stream_preview.py` covers split credentials and multiline-secret
suppression. `test_tool_diff.py` exercises real local write/edit operations,
redaction, metadata-only replay and bounded diff omission.
`test_access_policy.py` also checks that graphs use the captured revision
after edits, are absent without provenance, and deny foreign organizations.
Hosted wire tests cover provisional delivery, real SQLite usage settlement
before the terminal event, malformed tails and summary/signature separation.
Workflow SSE cases cover terminal reconnection, cursor validation and
membership revocation after HTTP headers. `test_chat_completion_stream.py`
covers compatible wire framing, private reasoning, tools and terminal usage.
`test_workflow_controls.py` covers operator scope, idempotent queued cancellation,
admission races, terminal-run rerun and stale manual queue revision fencing.
It checks that list and detail agree on queued cancellation and that a cancelled
manual row offers rerun only under current operator scope.
Active-stop coverage verifies sticky cancellation, atomic step admission,
idempotent audit attribution and cleanup-gated acknowledgement.
`test_workflow_active_stop.py` holds a loopback SSE provider response open
while cancelling a real Direct worker through FastAPI. It checks process
exit, sandbox removal, terminal activity and a taskless cancelled successor.
The Chromium harness also clicks Stop on an active row and checks the two
cancelled DAG nodes after the owner acknowledges cleanup.
`test_workflow_script_stop_docker.py` waits for a live script's marker inside
its disposable container, requests a stop through FastAPI, then verifies the
container is absent, the repository workspace is released and the successor
was cancelled without a task.
All three activity cases passed in a disposable Windows source snapshot. The local
audit allowed only the standard library's internal loopback socket pair and
used the available cached HTTPX 0.28.1. Live browser and provider paths were
outside this run.

Fresh chat cases open actual HTTP history before the first send, matching tab usage.
History synchronization is checked against the exact selected task with real rows;
other tasks cannot be copied into the new conversation.

The orphan chat-history regression creates a valid task/message and deletes the task,
exercising real ON DELETE SET NULL rather than inserting an invalid foreign key.

Public HTTP delegation regressions deny a different caller/project before engine
admission, without faking orchestration or starting a worker.

test_chat_principal_boundary.py uses real FastAPI/SQLite, the product memory queue,
EventBus and an actual runtime stopped before start/resume, with no inference/fakes.
It covers implicit/explicit fresh session admission, immutable source-read capture,
different-principal start/resume/link/activate, closed-session non-mutation, selected
pending question isolation, service identity, current role/scope loss, missing legacy
proof/model/transcript rejection, permission gates and exact task-owned model sessions.
Current workflow initiator checks are exercised directly against persisted real scope.
All transitive fixture dependencies are explicitly imported for isolated CI collection.
Required security CI selects it; no tests/imports/builds were run locally.

test_task_read_contexts.py exercises normal authenticated Task HTTP creation through
the real explicit memory transport, durable server capture, source filtering, spoofed
principal input, checkpoint/reopen, revocation, immutable/idempotent capture, delegated/
cyclic/mixed/ambiguous lineage, malformed bindings and real queue/runtime admission
failure. The actual runtime is shut down before start; no execution thread/model runs.
Security CI selects it. test_task_context_migration.py uses actual SQLite/PostgreSQL
to preserve personal/deleted/service identities with archive-only holds and reject
source/supplied-snapshot scope corruption; PostgreSQL CI selects it. Inventory now62.
No local tests/imports/builds/runtime or operator database modification was performed.
Standalone task fixtures copy the memories namespace so composed workflow fixtures
retain independent fields. Service coverage authenticates through the real API-key
HTTP path; an admin case retains the selected-department ceiling.
The normal HTTP-created task also traverses actual ProjectIntelligence/SupervisorResolver,
persisting the authorized answer and EventBus event without inference or a worker.
Archival context coverage rejects existing foreign principal and department references
while retaining genuinely deleted historical principal IDs.

test_runtime_context_access.py selects 38 real SQLite/FastAPI-fixture/files/EventBus/
supervisor cases in security CI, including normal server context capture, no new
connector scope, per-source visibility, principal revocation, content/source mutation,
quarantine, ambiguous/cyclic lineage, service/unbound behavior and human-gate retention.
runtime_context_support.py explicitly registers memories/access_lab dependencies.
No service fakes, inference, worker execution or local tests are used.
Runtime context fixtures keep omitted tags as SQLite/JSON null, covering the
production optional-tag contract in both intelligence and legacy memory matching.
Two real SQLite connections prove revocation committed during a writer-lock wait
cannot admit an APPROVED answer. Invalid authorizer callbacks reject before writes.

test_shared_workspace_pilot_preparation.py covers strict/constructed configs,
no-overwrite evidence packets, sanitized CLI errors, trusted verifier failure/
success/tamper rejection through real Python subprocesses, and normal inactive
creation/YAML reopen/target revocation with real SQLite/FastAPI. Explicitly imports
both authoring and its state fixture dependency. No Docker/model/GitHub calls.

test_memory_migration_lineage.py adds 12 real SQLite/PostgreSQL cases covering both
memory source fields: foreign ownership, wrong project, empty IDs, supplied-snapshot
validation, preserved deleted-source IDs, quarantine/content round-trip and legacy
source-free archival. Required PostgreSQL CI owns execution; no local tests run.

test_portable_configuration.py adds 13 real SQLite/temporary Git and pure-contract cases for explicit
local-discovery roots and mandatory repository-report targets. Core CI selects it.
The hierarchy configuration guard detects arbitrary Windows/macOS home paths rather
than embedding one developer identity. No local tests/imports/builds were executed.

Hosted accounting regressions include equivalent compact data:JSON and spaced
data: JSON SSE fields, without relaxing terminal evidence checks.

test_hosted_usage_evidence.py covers malformed JSON/UTF-8, stream ordering,
duplicate terminal evidence, counter regression and valid cumulative/cache usage.
It explicitly imports hosted and setup fixture dependencies. A real SQLite reservation
case proves unknown evidence retains reserved budget. No provider/network calls.
Combined quarantine/migration regressions round-trip quarantined content and its
revision through real SQLite/PostgreSQL. Corrupt flag/revision values are rejected
before import rather than normalized or omitted. No local execution performed.

Admin review-list coverage asserts a JSON boolean quarantine state.

Quarantine review coverage includes scoped deletion, disabled/demoted personal
admins, real API-key service identity rejection and strict restore extra fields.

test_memory_quarantine.py uses real SQLite/FastAPI and existing memory-source fixtures.
It explicitly registers both memories and its access_lab fixture dependency for isolated collection.
Security CI covers context/runtime/event exclusion, scoped admin review, strict CAS,
concurrent review claims, idempotent audit, source-aware restore, content-free blind
isolation, role/tenant/payload rejection, real SQL-trigger rollback, caller-owned audit
transactions and additive legacy schema initialization. No service mocks or live
provider/agent execution. Local runtime verification remains restricted.
Source-memory regressions include empty author identity before persistence and
selected-department revocation during a stream while another membership remains.
Cleanup review regressions verify per-kind labels/namespace, invalid inputs before
authorization and real pre-Start Namespace deletion without claiming Released.
They also retain guards during an in-flight Start without a Job receipt, and use
a real PostgreSQL rejection trigger to prove CLEANUP_JOURNAL_UNCONFIRMED fencing.
Namespace absence uses a surviving test-cluster observer service account with an
exact namespace grant, distinguishing real404 from revoked/deleted-account401.
Dependabot policy cases exercise collect through an isolated real FastAPI/SQLite
evidence replay, including changes requested and author mutation. These are offline
collector contracts, not live GitHub acceptance. Real persisted review receipts test
the actual tool-call writer's structured arguments contract (no double encoding),
pinned_subjects and the safe API projection for exemption and legacy approval.
Review regressions cover real TLS authorization crossing a second boundary,
using the rejection service's configured status rather than assuming a fixed code,
and an exact pre-admission duration to deterministically detect post-admission replan,
snapshot path depth64/65, cleanup with a replaced stored descriptor, terminal/
UNKNOWN input binding and quarantined idempotent artifact commits. CI only;
no local runtime verification. Existing NOT_DISPATCHED receipt cases stay selected.

test_postgres_policy_capture.py adds unexecuted real SQLite-source/PostgreSQL
capture cases: native shared port, current revisions/virtual defaults, UTC clock,
cross-scope denial, duplicate JSON rejection and actual lock blocking a first
department policy write. Required PostgreSQL CI selects it; not an execution or
GitLab permission test. No test/import/runtime was executed.

test_source_copy.py defines unexecuted real filesystem/PostgreSQL authority
contracts for new independent inodes, no hardlinks/executable modes, data and
inventory tamper, policy revocation, parent privacy/no symlinks and root
replacement preservation. Required PostgreSQL CI selects it. No test, import or
copy was executed; these assertions do not prove a read-only runtime mount.

test_gitlab_snapshot_contracts.py adds pure known Git blob/tampering, path/mode,
submodule/symlink/LFS, pagination, complete inventory and noncircular opaque byte
cases. test_gitlab_read_https.py adds actual TLS error-only tree/raw-blob routes.
Runtime CI selects them; none run. Manual GitLab live source may additionally
read a bounded snapshot only with GITLAB_TEST_SNAPSHOT=bounded-read-only and its
existing isolated-project authorization/settings; never selected in CI.

test_gitlab_read_contracts.py owns pure fixed-origin/ref/identity/JSON cases;
test_gitlab_read_https.py uses real loopback TLS error responses for redirect,
single dispatch, deny-before-HTTP, encoded refs and wrong CA. Runtime CI selects
both; not run. Manual test_gitlab_read_live.py is excluded, requires explicit
isolated project settings and performs only real project/ref/pinned-SHA reads.
No GitLab successes are simulated by integration cases; no test was executed.

test_runner_input_payload.py defines pure canonical opaque envelope contracts;
test_artifact_input_assembly.py adds unexecuted real PostgreSQL/blob cases for
exact plan checksum, explicit bound sources, tampering/omission, current revocation
and exact opaque base lineage. Required PostgreSQL CI selects both. No runtime,
model, restore, test or import execution was performed in this task.

test_artifact_base.py defines unexecuted real PostgreSQL/file cases for pinned
base reads despite a later head, clean base0, mandatory bound-parent/source
authority, missing-version denial, quarantine and private initiator boundaries.
It reuses isolated artifact/access fixtures, never runtime/cluster simulation.
Required PostgreSQL CI selects the module; no tests or imports executed here.

test_runner_provisioning.py defines unexecuted real PostgreSQL + loopback TLS
error-only integration cases for coordinator failure settlement, deny-before-HTTP,
no replay, missing effect provenance and all-prerequisite/no-Job/no-Ready behavior.
Metadata-only DB records are journal contracts, not simulated cluster success.
Required PostgreSQL CI selects it; no tests/imports/runtime were executed here.

test_runner_cluster_failures.py adds unexecuted real isolated PostgreSQL cases
for rejected/ambiguous/committed-not-dispatched fencing, metadata-drift late UID,
recovery, contradictory receipts and SQL-trigger rollback of UID/effect/revocation
together. No simulated cluster success, tests/imports or runtime execution.

test_runner_cluster_receipts.py adds unexecuted real disposable PostgreSQL cases
for ordered UID/effect acknowledgement without readiness, idempotence, late
receipts after revocation/recovery, wrong digest/replacement UID, and a real SQL
trigger failure proving transaction rollback of both UID and effect/history.
No test or cluster execution occurred; required PostgreSQL CI selects the module.

test_runner_cluster_dispatch.py adds unexecuted real disposable PostgreSQL cases
for one concurrent dispatch permission, denial rollback, wrong operation/plan/UID,
resource order, lease/recovery/revocation and durable uncertainty after revocation.
No cluster success is simulated; required PostgreSQL CI selects this module.

AI-56 test_kubernetes_protocol.py covers pure bounded decoding/UID receipts;
kubernetes_https_support.py and test_kubernetes_transport_https.py use a real
loopback TLS error/redirect server for CA rejection, proxy isolation and fresh
credentials. No successful cluster execution is simulated. These cases are
selected in runtime CI but were not run. test_kubernetes_transport_live.py is
excluded from that selection and requires explicit isolated-cluster mutation
opt-in plus endpoint/CA/token-file settings; only unique Namespace/ServiceAccount
creation and UID cleanup are authorized, never Jobs. Ambiguous creates require
operator reconciliation. All remain unexecuted source under current restrictions.
See docs/architecture/ai-56-kubernetes-transport.md for exact gates.

Transport cases exercise real loopback TLS POST/DELETE error responses,
conservative timeout/throttle classification, unknown/malformed Status reasons,
single dispatch and authorization denial before HTTP. The Job duration case
sets the transport clock, checks the SHA-256 of the bytes the loopback server
received and verifies that delayed authorization can cause a no-send outcome.
The fixture serves a Namespace document for the preliminary GET and supplies
only error responses for mutations. Protocol inputs use bounded case IDs.

cutover_test_support.py/test_sqlite_cutover_fence.py/test_postgres_cutover_decisions.py add unexecuted real SQLite/PG source-freeze cases: one-tenant/admin scope, stale preview rollback, DML guards on new/prepared connections, control/trigger tampering, inode-bound copy rejection, actual target/hash/hold checks, CAS and idempotent abort, explicit failed-stage recovery, ABORTED-before-thaw, one staged source, target admin revocation and RLS. They reuse existing initializers and restricted temporary PostgreSQL; no fake effect/readiness or application/provider runtime is supplied. Source review only; tests were not run.

test_postgres_current_authority.py adds unexecuted real PostgreSQL/SQLite cases for current personal role/membership authority, workflow CAS/no-op revalidation and department moves, restriction-only policy edits, exact resources/selectors, inherited GitHub defaults/inactive overrides, denied service/foreign/suspended identities, immutable actor mapping and a real membership-lock wait followed by revocation. Operational archive cases check current task/execution/conversation/budget/connector scope and resource moves; no replay or content export. Strict duplicate connector JSON is denied. The user permits source review only; CI selection is not executed evidence.
The same source file covers PostgresAuthorizedHistory's bound operation-specific validators: manager metadata access cannot select the admin-only private frozen-context validator or inject a caller validator.

AI-52/55 operational_migration_support.py/test_operational_migration.py add unexecuted real SQLite/PostgreSQL contracts for the 61-table v4 operational profile: raw state/token/session preservation, unknown budget holds, task/execution/operational hold consistency and deletion refusal, tenant closure, log ownership/strict JSON, revision pins, target drift, RLS, private metadata exclusion/current reader revocation, incompatible namespace refusal and unknown source tables. Existing initializers and restricted disposable PostgreSQL fixture are reused; no workers/providers/models are invoked. User authorization remains source review only.

AI-52/55 test_agent_migration.py adds unexecuted real SQLite/PostgreSQL cases for the v3 37-table agent/task profile, raw source preservation, metadata-only views, foreign/unowned closure, deleted lineage, cycles, strict JSON, step/task identity, task/execution replay holds, missing-hold retries, preview drift, RLS, reader revocation and refusal to upgrade v2 implicitly. Existing initializers and the restricted disposable PostgreSQL fixture are reused; no agents/models/providers are run. Source review only under the current user instruction.

AI-58/65 test_artifact_access.py adds unexecuted real PostgreSQL/local-file cases for creator-private defaults, explicit audience/source intersection, mixed-source inherited revocation, immutable pre-output inputs, validator omission denial, transitive quarantine, pending parents, tenant RLS and management denial. Transactional test authority tables are not a production adapter. The user explicitly selected implementation/source review only on 2026-11-27; no tests/build/typecheck/runtime verification may be inferred from CI configuration.

AI-56 `test_runner_journal.py` defines real temporary SQLite contract cases for
immutable plan idempotency, tenant-denied cancellation, concurrent single-winner
claims, cancellation with late UID receipts, ambiguous-operation fencing and
preventing not-dispatched settlement from restoring a cancelled attempt. No mock
DB/cluster/provider is used. Source was not executed; no cluster lifecycle claim.
Late UID acknowledgement after UNKNOWN is also covered: provenance is retained
while revocation and the no-replay fence remain in force.

AI-53 `test_sandbox_profile.py` adds offline source cases for unsafe or extended
profiles, strict type rejection, stale profile fingerprints, validation bypass
via model_copy, tenant namespace separation, output mutation isolation and absence
of credential/network delivery paths. No mocks, cluster, provider or database are
needed for these pure contract cases. Tests were not executed and do not establish
Kubernetes admission, runtime or network isolation.
Sandbox profile source cases also cover nonzero VM overhead fitting namespace
quota without expanding the agent container CPU/memory limit.


The user currently prohibits running tests, builds, lint, type checking or application startup. The source refactor described here was not executed and collection/runtime compatibility remains unverified.

## Hierarchical orchestration cases

The former oversized `test_hierarchical_orchestration.py` is grouped by responsibility while retaining test function names/bodies and default function fixture scopes:

- `test_hierarchical_orchestration.py`: delegation/propagation (A), completion guard (C), failure/retry (D), dependencies/concurrency (E), restart recovery (F).
- `test_hierarchy_clarification.py`: supervisor resolution (B).
- `test_hierarchy_governance.py`: reviewer hierarchy/permissions (G), arbitrary department hierarchy and platform-path portability (I).
- `test_hierarchy_completion.py`: root completion (H) and requested complete hierarchy chain (J).
- `hierarchy_test_support.py`: single owners of existing db, mock_runtime and engine fixtures, imported explicitly by each case module. Support filenames do not match `test_*.py` collection patterns.

The mock_runtime fixture predates this refactor and was moved without alteration to preserve existing fixture semantics; its presence is not a claim that it satisfies the platform's zero-mocks invariant. No new mock/fake runtime behavior was introduced.

## Workflow cases

- `test_workflows.py`: YAML/JSON parsing, transitions/triggers and condition matching.
- `test_workflow_execution.py`: execution metrics, step resources/reuse and parallel stages.
- `test_workflow_governance.py`: sandbox lifecycle and budget hard stop.
- `test_workflow_api.py`: webhook trigger and evaluation capture.
- `workflow_test_support.py`: single owner of the existing function-scoped client fixture, preserving TestClient lifespan context behavior.

Each test function appears in exactly one case module; test functions are not re-exported into compatibility modules. New node IDs use the new module paths; selecting the old file alone no longer selects moved cases. Existing `conftest.py`, pytest collection patterns, pythonpath and autouse fixture behavior were not changed. Test files remain in the same directory so relative `__file__` root calculations remain valid. When behavior/schema/API code changes later, update the appropriate source cases and this guide without silently reintroducing duplicated fixtures.
# Runtime-unavailable workflow expectations

The three execution cases in test_workflow_execution.py now exercise explicit missing-runtime failure with the real SQLite-backed engine. They assert a FAILED execution/step, rendered input and agent preservation, zero fabricated usage, and no dependent-stage launch. The original fixture had no runtime but expected invented COMPLETED results; those assertions contradicted the corrected execution contract. DAG fan-out/fan-in planning assertions remain. No test was run, no inference adapter was added, and these cases do not establish successful live execution or metrics accumulation.

The runtime-unavailable execution cases now use a fresh tmp_path SQLite database and an explicit test-local agent capacity, so they do not depend on the application database contents or global capacity occupancy. This source change was not executed.

## Direct API runtime source cases
`test_direct_runtime.py` adds real-file private transcript persistence/fork/provider-model-tenant isolation, SQLite-backed Python-worker command routing/model selection, cross-method resume rejection, and local-tool inventory/workspace/symlink boundaries. `test_workflow_assistant*.py` have been removed alongside Workflow Assistant (2026-10-31). Use --noconftest when execution is authorized. These cases were not executed and do not establish live vendor HTTP, MCP tool inference, rendered setup behavior or budget/cancellation integration.

## New workflow chat source cases
test_workflow_chat.py uses real SQLite and FastAPI with signed JWTs, without calling a model. It covers credential-free allowed repo/channel/tool catalog projection, forbidden resources and cycles, inactive/idempotent creation plus dedicated runner/initial revision, revoked connector rejection, private draft isolation and department API-cost accounting. Persisted candidate fixtures test API/policy behavior, not model quality or live inference. These tests were added but not executed; use --noconftest only after execution is authorized.

Workflow chat source cases also cover rejection of draft-only disclaimers in execution prompts and creation denial without a workflow write. Not executed.

New test_workflow_local_dispatch.py uses real FastAPI/SQLite and a temporary sandbox to cover explicit broker-free local acceptance, reuse of the execution ID, and truthful FAILED state for missing inference. It makes no model calls or mock broker and was not executed under the current restriction.

## Governed connector source cases
test_connector_execution_security.py uses real SQLite, real FastAPI/JWT discovery authorization, actual runtime services and tool inventories, with no model/provider traffic. It covers credential-free narrowed schemas; forged repo/URL/token/identity/oversized arguments; denied-call audits; missing receipt completion; live department/tool/user/tenant/cancellation/expiry revocation; permission growth not widening scopes; agent skip flags not bypassing restrictions; atomic ambiguous channel-send suppression; hashed message audits; no local escape tools; task-bound transcript attachment; Playground exclusion; exact notification targets; and stale-admin/foreign-connector discovery denial. No mocked successful HTTP transport is introduced; actual vendor calls/receipts remain unverified. Updated workflow chat fixtures use implemented canonical tool names and real-format channel IDs. Tests were added/edited but not executed under the current restriction.

Connector security source cases additionally cover invalid optional notification not blocking a GitHub-only explicit resource scope even when legacy mcp_servers contains Telegram; completion still requires a real receipt. No execution verification was run.

Connector security source cases also cover manual channel-test rejection of aliases, foreign connectors and stale administrator claims without outbound I/O. These cases were not executed.

Connector security source includes explicit channel-action destination substitution denial with real SQLite and no outbound call, dependency enforcement, missing output and single-message bounds. Added cases remain unexecuted under repository instructions.

Workflow chat source cases cover real local plugin files + SQLite: skills catalog, proposal validation/native persistence, full scoped instruction resolution, unique relative reference compatibility and revocation after source clearing. Cases were not executed.

Workflow chat source cases now verify workflow-level skill persistence, legacy step promotion, deduplication and mixed attached-object/string inheritance. Cases remain unexecuted.

Workflow chat source cases cover real SQLite/FastAPI creation with no office agents, planned option tool grants, actual runner provisioning/tenant/department binding, inactive workflow persistence without sentinel IDs, invented-ID rejection and revocation before confirmation. Tests remain unexecuted.

Manual workflow creation has a real FastAPI/SQLite source case asserting planned-runner ID replacement and actual department-bound runner creation; not executed.

Connector source tests cover exact long-report preservation, Hebrew/emoji UTF-16 chunk bounds, numbering, whitespace reconstruction and explicit >60000-character rejection. No tests executed.

## Test security environment
pyproject addopts loads `-p tests.platform_test_env`, which setdefaults PLATFORM_DEV_MODE=1 because the app refuses to start without JWT_SECRET_KEY. It works with `python -m pytest` (cwd on sys.path), including --noconftest runs. Never commit a real JWT secret to tests. It also setdefaults PLATFORM_WORKSPACE_ROOTS to the system temp directory so pytest tmp_path project folders pass the runtime workspace allow-list.

## Reasoning log source contracts (2026-11-01)
test_direct_reasoning.py adds pure transformation cases without mocked transports or model calls: visible summary/answer separation, opaque continuation excluded from logs but preserved for resume, phase preservation, legacy and Responses tool history conversion, incomplete responses, missing summaries, compatible detail filtering/deduplication and model-specific thinking budgets. Cases not executed.


test_direct_pricing.py adds unexecuted source cases for missing versus explicit free rates, fixed NVIDIA free-endpoint provenance, exact-model rate separation, reference versus provider charge (including zero), incomplete totals/known spend, invalid rates, real-file session resume/fork/legacy history and legacy workflow zero-cost display. No mocked transports or inference calls; tests remain unrun.


test_workflow_pr_authoring.py adds unexecuted real-SQLite catalog/grant tests (read-only/wildcard PR denial, explicit grant native conversion and revocation) plus pure workspace-required-PR validation and structured blocked/malformed final-outcome cases. It imports only the existing setup fixture. No provider/Docker/model calls or test execution.


test_repo_cache.py adds unexecuted source contracts for tenant/connector/repository cache identity, real local Git checkout materialization, edit/object independence and cache eviction survival, exact commit/detached checkout behavior, alternates/symlink rejection and lazy TTL/LRU cleanup. No mocked HTTP/Git transport or model inference. No tests were run, per explicit user instruction.


test_workflow_notification_modes.py adds unexecuted pure contracts for terminal/start/step selection, disabled and legacy compatibility, and deterministic per-execution/per-event delivery claim IDs. No provider, model, Docker or mocked transport calls; no tests were run.

## Organization provider credentials
test_organization_provider_credentials.py adds unexecuted real SQLite/FastAPI contracts: encrypted organization separation and model defaults, global/environment fallback denial, stale admin/inactive users, secret-safe 422, invalid-batch/missing-encryption-key atomic failure, worker rotation/revocation, AES-GCM organization AAD and command/tool environment hygiene. No mocks or provider requests. Existing global-runtime fixtures need migration to organization-scoped setup. No tests/collection/build/import/runtime verification was performed.

test_direct_runtime.py command-routing fixture now creates an organization and encrypted scoped provider configuration instead of global settings. Not executed.

## Execution backend foundation contracts
test_execution_backends.py adds unexecuted pure-policy and real-SQLite cases for legacy Direct API default, immutable/source-only capability inventory, strict IDs, pending-backend authoring versus execution refusal, YAML/JSON preservation, step override/null inheritance, later-step whole-DAG blocking, deterministic delivery exemption and persisted task lineage/missing-step denial. No fake runtime, Docker or model transport. No tests or collection run.

## Hosted Claude read-only source tests
test_claude_hosted.py adds real SQLite/Unix HTTP source cases for capability/routes, current user/tool/key/cancellation checks, text/model/tool request limits, concurrent department reservations, conservative unknown holds versus actual spend, aggregate deduplication and terminal SSE usage. Existing backend tests accept fail-closed Claude shape/configuration errors now that source integration exists. No SDK/Docker/vendor mocks or calls; tests were not run.

test_sandbox_diagnostics.py adds unexecuted pure startup-error category, secret/path exclusion, exit-code type and classification-priority contracts. No Docker, application or test execution.

test_completion_validation.py adds unexecuted pure contracts for strict final schema/types/required fields, whole-fence compatibility, prose/duplicate-key rejection, blockers, single repair with connector-free inventory, rejection of mixed/external recovery calls, and bounded credential-redacted diagnostics. No mocked transport, provider calls or test execution.

## Initial GitHub CI fixture repair
The origin SSE replay test now assigns the shared agent to a real organization and supplies organization-admin request claims so replay passes current tenant filtering. Live MCP grant tests now create a real organization, department, scoped agent and registered CONNECTED GitHub connector without a grant; they assert the appropriate workflow/step missing-grant denial. No model or connector HTTP call is performed. These repair stale fixtures without relaxing production security. Verification is through GitHub CI only.

Missing-grant cases also assert the persisted error at the actual rejection layer: workflow governance prefix for root MCP declarations, explicit no-active-grant reason for step preflight. Both require FAILED execution and a raised governance exception.

The playground command-inventory case uses a temporary SQLite organization, test-only encrypted provider credential and injected RuntimeServices. It checks command flags only; it performs no model call or subprocess launch. This aligns the fixture with organization-only credential resolution.

The playground command fixture supplies an api_-prefixed prior session, matching its Direct API provider, and still requires no --resume in the resulting tool-free command. Cross-method session rejection remains a separate runtime contract.

## Expanded GitHub CI contracts
CI selects 16 reviewed test files across core, security and runtime groups, covering organization credentials, current connector policy, workflow authoring, execution backend admission, hosted broker/budget limits, completion formatting, diagnostics and local session/tool handling alongside the original six. Real SQLite/FastAPI/local filesystem and Unix HTTP contracts are retained. No production keys, model calls or notifications are supplied. Shared conftest is disabled. Each suite uploads its own JUnit report, and any failure blocks CI required. Unreviewed legacy suites remain excluded pending isolation review. Verification runs on GitHub, not the local application environment.

Expanded-CI fixture corrections: hosted task records explicitly provide project_id=None. Channel-action cases now declare the required connector/resource envelope before testing frozen-destination substitution and delivery text; the missing-envelope denial is asserted separately. Production checks remain unchanged.

## Master CI groups
Master runs 11 reviewed files across core (six), security (connector_execution_security, workflow_chat, workflow_pr_authoring) and runtime (direct_runtime, workflow_notification_modes). Temporary SQLite/local contracts run with --noconftest on disposable runners, without provider keys or live sends. Connector channel tests now declare valid connector/resource envelopes before testing frozen destination and report rules; missing envelopes remain explicitly rejected. Feature-specific organization/hosted tests are introduced only with PR #18.

`test_anthropic_threads.py` covers suffix continuation, interrupted cursor invalidation, resume/fork, changed tools and reasoning on the wire, credential rotation and expiry, cursor clearing and legacy records. The real private-filesystem lease case checks concurrent rejection and loads the saved conversation after reacquiring the lease. It can run without provider credentials or inference.


## Skill relationship evidence
`test_skill_connections.py` adds unexecuted pure source-parser contracts for engineering
review handoffs versus documentation, negation/frontmatter/code/script/non-goal exclusion,
conditions before a sentence boundary, coordinated targets, routing tables, alias collisions,
duplicate IDs, preview-only incompleteness, DAG direction/optional flags/unresolved group
warnings and malformed documents. Fixtures are plain Markdown/JSON data, not mocked API,
database or runtime services. No tests/scanners/application scripts were executed.


The existing real SQLite/FastAPI organization auth case now asserts that an admin's old
token can refresh /auth/me and see a newly created department without membership; foreign
organization departments remain excluded, login agrees, JWT claims remain membership-only,
and invited operators still see only their assigned department. Added assertions were not
executed under the local runtime restriction.


## Current identity/role isolation contracts (2026-11-05)
test_access_policy.py creates real SQLite organizations, departments, users, agents and workflows,
registers the real guarded FastAPI routers and signs real JWTs. It covers read/detail selection,
stale admin claims, disabled users, capped mixed memberships, revocation, nested foreign references,
manager updates versus operator/member denial, own-organization boundaries, unsafe host/queue
operations, unattributed activity, unknown endpoint fail-closed behavior and path/symlink containment.
test_access_lab_setup.py checks additive2-org fixture registration,26 accounts, exact canonical
password verification,0600 output and disabled/inactive resources. These are not provider/runtime
mocks. Existing revision/origin/playground fixtures now create real user identities for the current
DB-based scope contract. New cases are selected in CI but were not executed locally.

Access-policy cases additionally cover engine admission with fresh DB roles, admin rejection of
cross-department step assignments and409 on implicit department/history transfer. These cases
are prepared but not run. Runtime tests/commands remain unexecuted under the project restriction.

Playground diagnostic fixtures now persist agent/task organization and department identity, preserving the intended missing-application-agent failure rather than failing tenant admission earlier. No fixture was executed.

CI repair: provider credential fixtures override the current database authentication dependency; disabled identities expect401. Local plugin fixtures live inside the temporary tenant shared root. Workflow exception compatibility and organization-list isolation remain enforced by existing contracts. No local runtime verification performed.

test_direct_runtime.py covers organization-scoped authoring from an ephemeral non-tenant directory with empty tools or restricted mode: no file/shell inventory or calls, no MCP escape, and local-tool re-enablement still rejects the outside path. No local test execution; GitHub CI verifies the contracts.

Access-policy contracts cover MEMBER/OPERATOR/MANAGER workflow authoring through real registered routes, AI context, forced inactive lower-role workflows, retained execution/activation restrictions, foreign/unassigned departments and immediate membership revocation. No local runtime verification performed.

Member authoring denial contracts accept403/404 (resource concealment) and assert activation remains false; neither denial response authorizes execution.


test_workflow_pr_approvals.py covers rich PR projection, conservative readiness, strict read tool schema/no model merge tool, terminal graph/channel validation, real SQLite/FastAPI personal actor/tenant/role decision and expiry contracts, duplicate claims and explicit merge grants versus wildcard/revocation. No mocks or provider/model calls; local execution not performed.

PR gate fixtures additionally prove failed/missing/partial read receipts cannot pin candidates; only completed full provider-fact records in the source task qualify. No network or model simulation is used.

The explicit-merge rejection fixture uses the canonical stored wildcard string (*), preserving the production distinction from an explicit JSON tool-name list.


## API-only governance audit
By explicit user authorization, local API tests are now allowed without agent/model/provider execution. run_api_audit.py executes an explicit HTTP-node inventory under real FastAPI/SQLite in a disposable tracked-source snapshot, excluding working data/workspaces/env/credentials. api_audit_guard.py disables actual runtime capability and rejects network/DNS/child-process attempts instead of faking responses. test_generic_governance_api.py covers GitHub/Telegram/Slack and descriptive-only Postgres metadata with 2 orgs/3 departments, four roles/mixed/unassigned/disabled users, redaction, grant/revocation/catalog/write boundaries and disabled callbacks. Static agent definitions are authorization records only, never launched. Selected existing HTTP access and report-approval contracts run too; no application lifespan. See docs/architecture/ai-13-api-audit.md for results and limits.


AI-14/AI-15 add UX/ADR artifacts, not executable UI or API behavior. Reuse the 39-case isolated API-only runner as regression evidence; static wireframe/document inspection is not browser/E2E/provider verification. Later tickets must add API tests for actual new routes/state transitions before release.

## AI-16 API-only contracts
run_api_audit.API_CONTRACTS includes test_capability_policy_api.py plus the AI-13 baseline. Real guarded FastAPI routes/SQLite exercise registry honesty, role/tenant/resource isolation, restrictive managers, CAS/history, current/frozen policy, selectors/time windows, channel policy and AI catalog narrowing. Server-seeded execution rows are policy subjects only; no workflow/agent/model dispatch or live provider request occurs. The disposable source snapshot and interpreter guard forbid network/subprocess; service doubles are not used. See docs/architecture/capability-policy-v1.md.

AI-16 destination regression: workflow chat validates channel-only Destination objects without repository/tool fields, then checks exact channel delivery policy and notification-agent permissions. API-only saved-preview tests cover allowed and denied channels on the same connector, with zero executions or sends.

AI-17 adds real HTTP editor-option contracts to test_capability_policy_api.py: secret-free exact projections include currently typed-policy-denied resources, exclude unsupported/foreign resources, honor department grants and deny organization policy reads to managers. The isolated API runner now covers 65 cases with no agent/model/provider execution.

## AI-18 evidence scope
The P01 documentation maps behavior to existing test_capability_policy_api.py/test_generic_governance_api.py and selected access/approval API contracts; AI-17 had 65 passing real HTTP/SQLite cases. The isolated runner/guard boundary, prior CI head and unverified provider/browser/runtime scope are recorded in ../../docs/governance-policy-guide.md. AI-18 changes documentation only and adds no tests that merely mirror prose; new behavior changes still require appropriate real API regression coverage. No new local runtime verification was performed for AI-18.

## AI-19 API-only coverage
run_api_audit includes test_github_pr_governance_api.py: actual guarded FastAPI/SQLite checks PR read/write descriptor schemas, required read dependencies, write wildcard denial, exact resource/current role, no grant backfill, inactive write-plan creation and authenticated merge resolution blocked before I/O when merge is ungranted. Baseline GitHub fixture now explicitly grants narrower read dependencies; existing receipt fixtures carry version2 proof as persisted subjects. No provider responses are mocked, agents dispatched or live PR actions run. Live evidence parsing/write success paths remain unverified. See ../../docs/github-pr-governance.md.

## AI-20 PR scopes and evidence
AI-20 extends test_github_pr_governance_api.py with real FastAPI/SQLite historical audit projection checks across all four roles: exact draft receipt identity, allowlisted output, foreign-connector omission and tenant/selected-department denials. Fixtures are persisted diagnostic records, not provider-response mocks; no agent/model/provider/worker is executed. The existing isolated API audit runner includes this file.

AI-20 also checks nested evidence/reviewer field allowlists and approval GET preservation of STARTED/UNKNOWN/NOT_DISPATCHED/COMPLETED receipts independently of a FAILED batch, with no connector calls.

Checks-only diagnostics preserve files_included=false and explicitly remain incomplete approval proof even when their CI facts pass; the UI never displays a full-review readiness badge for that result. API contracts assert this field survives the safe projection.

## AI-22 channel registry contracts

`test_generic_governance_api.py` exercises real FastAPI routes and temporary SQLite for Telegram/Slack registration, role and tenant isolation, validation, revision conflicts, pagination, independent flags and allowlisted audit details. The existing API CI selection includes these cases.

AI-23 updates the channel registry contract test to require department member read access while preserving administrator-only mutations and cross-department denial.

Channel registry API contracts cover configured-ID enforcement and the credential-free provider catalog for admins and members.

The channel catalog contract checks display labels are limited to configured channel IDs and omitted for member reads.

The channel catalog contract also checks that members can read the name of their exact registered channel.

The isolated API audit exercises AI-25 using signed request fixtures, real FastAPI and temporary SQLite. It covers both providers, unsigned proof rejection, user confirmation and isolation, replay, rotation, unlink and safe audit metadata.

AI-26 real API contracts cover active connector catalog projection and department management, including foreign tenant/department denial, live role downgrade, shared link restrictions and revocation audit.

test_channel_ingress_api.py covers verified Telegram and Slack staging, replay, org/admin scoping, rate limiting, secret-free diagnostics, Telegram identity proof routing and outbox leases using real FastAPI and temporary SQLite.

The channel ingress API contracts also exercise AI-31 revisioned rules, side-effect-free preview, exact replay prevention, revoked sender admission and lease fencing.

The isolated channel ingress API module also checks the real deterministic DAG engine across two approval barriers, including quorum, duplicate decisions, preserved step history and rejection.

AI-31 verifies signed Slack command projection and deduplication through the real ingress API.

The isolated ingress contract includes an authenticated Telegram callback case for exact message matching, duplicate delivery, atomic voting and terminal edit selection.

Terminal Telegram approval contracts verify exact provider message binding, durable callback deduplication and refusal to merge after the original identity link is replaced.

The terminal Telegram contract also checks that the real workflow catalog and native compiler preserve pinned PR merge intent with an exact interactive binding and no dashboard URL.
test_workflow_pr_approvals covers same-tenant GitHub defaults, department overrides, revocation and restoring inheritance with isolated SQLite.
The PR approval contract tests verify that an empty receipt-scoped review completes its terminal gate without an approval record or a notification tool scope.
The PR approval contracts exercise discovery receipt handoff against real SQLite, including empty results, duplicate numbers and rejected closed or wrong-author entries.
The generic governance API tests cover same-tenant GitHub inheritance in the authoring catalog, disabling connector defaults, and denied out-of-scope department selection.
PR approval report regression coverage verifies literal multiline findings and strict integer eligibility.
PR approval tests cover typed connector completion, refusal to select out-of-batch PRs, and report serialization with multiline findings and quotes.
The terminal Telegram approval contract checks that the claimed delivery includes the workflow step key needed to render the card.
The terminal Telegram approval contract also exercises the internal polling ingress path against the persisted connector and verified callback.
The terminal polling callback regression covers channel-attributed messages without a bot from field.
Capability editor tests verify inherited GitHub resources and per-department revocation. Missing-grant execution tests explicitly disable GitHub inheritance to exercise admission with no effective grants.

`test_workflow_pr_approvals.py` covers the persisted successor approval transition, cumulative receipts and rejection of stale round IDs on a real temporary SQLite/FastAPI instance. The case starts from a recorded receipt and does not invoke external providers.

Workflow Chat contract tests cover rejecting tool-only and resource-only proposals even when the same step contains a valid exact pair.

Workflow Chat contract tests cover isolated approval checkpoint compilation and rejection of unauthorized writes even with a checkpoint.

AI-46 migration coverage asserts legacy terminal decisions, provider cards and receipts persist, schema initialization is repeatable, and FK cascade and the one-live-round index hold. A concurrent real FastAPI/SQLite test asserts exactly one of two authorized dashboard decisions claims the gate. Both cases are in the existing PR approval CI selection.

Terminal Telegram callback coverage now distinguishes an identical retransmission from a second user click with a fresh callback ID. It checks a single durable decision and that the card enters DECIDED before GitHub resolution.

AI-46 approval matrix exercises two organizations and three departments with actual authorization on GET and POST, including foreign admin, unassigned manager, read-only roles, and revocation with a previously issued token.

AI-46 ingress concurrency coverage submits two verified copies simultaneously and requires one durable receipt/outbox pair.

AI-49 Workflow Chat confirmation tests an exact Listen-only binding and verifies the server-owned trigger principal and inactive persisted workflow.

Slack channel approval ingress integration covers a valid signed form, wrong original message, repeat delivery and exactly one durable vote with no trigger staging.

The Socket Mode contract test uses real SQLite/FastAPI, checks webhook fencing and shared durable deduplication from trusted internal envelope admission. The live WebSocket transport is outside that test.

test_channel_trigger_relevance.py verifies the deterministic preview, strict confidence threshold, durable single classification claim, one dispatch on MATCH, and hourly capacity. It uses persisted outcome fixtures without calling a provider.

PR approval tests cover recovery from a confirmed final merge receipt with an expired advancement claim without provider I/O.

Confirmed-merge recovery covers revoked channel bindings, retained receipts and failed advancement without opening a provider connection.

Completion validation tests cover bounded per-PR excerpts retained for authorized pull numbers and rejection of out-of-scope excerpts.

The API audit PR write-plan scenario includes the required dashboard checkpoint while verifying the unchanged write grant and inactive creation contract.

AI-authored PR write tests require fixed arguments and verify that changing the body changes the approval fingerprint. API audit verifies independent grant checks and inactive creation with the exact action in the saved revision.

The exact write path rejects a persisted claimed fingerprint mismatch before preparing connector scope or recording any provider call.

Channel relevance tests cover normalization of leading reasoning and a complete JSON fence.

Classifier regression tests exercise the actual tool-free capacity decision before command setup and verify zero-cost settlement in real SQLite releases its budget reservation.

## Review: pre-launch and unknown cost regression source
Channel relevance tests cover malformed selection before worker launch reporting
zero cost, and real SQLite UNKNOWN reservations surviving a later zero settlement.
No tests were run locally; build/typecheck authorization does not run inference.

Sandbox profile denial source now covers tmpfs scratch equal to or above worker
memory. No local test execution; existing runtime overhead cases are preserved.

# Enterprise persistence contract source

## Supplied PR review regression source

test_sandbox_profile.py rejects tmpfs scratch at/above worker memory.
test_channel_trigger_relevance.py covers definite zero cost for malformed selection
before any worker setup and real SQLite UNKNOWN reservation retention after a later
zero-settlement attempt. No tests/browser/typecheck/build/provider calls run.

## AI-52/55 execution evidence profile source

test_execution_migration.py reuses the actual SQLite configuration schema fixture
and explicit disposable PostgreSQL fixture. Cases cover opaque receipt preservation,
safe metadata-only preview, frozen tenant/JSON ambiguity denial, surviving foreign
task references, cross-execution approval steps, exact roundtrip of source states,
ARCHIVE_ONLY/UNKNOWN recovery holds, no hold recreation on retry and current reader
revocation. PostgreSQL cases require RUNNER_TEST_POSTGRES_DSN. No service mocks,
tests/imports/CLI/migration runs or CI registration were performed. Shared engine
configuration-v1 tests remain relevant regression source.

## AI-52 configuration migration and revision operations

test_configuration_migration.py initializes actual SQLite schemas without importing
the persistence singleton. It shares test_runner_postgres.py's real disposable
PostgreSQL fixture and requires RUNNER_TEST_POSTGRES_DSN for connected cases.
Cases cover schema/tenant/history denial, scoped safe reports and encrypted-byte
roundtrip, immutable import retry, changed target/source rejection and constraint
rollback; PostgreSQL workflow CAS/no-op/current-user revocation and policy
two-layer capture/first-write races. No service mocks, tests/CLI/migrations executed
or CI registration added. Preview-only source cases still need explicit execution
authorization under current project restrictions.

## AI-52/55 PostgreSQL source cases

test_runner_postgres.py requires explicit RUNNER_TEST_POSTGRES_DSN, creates a unique
disposable schema and uses real psycopg2 connections without service mocks. It covers
bootstrap repetition, claim races, stale ownership, immutable plans/effects,
IN_FLIGHT/UNKNOWN takeover denial, cross-attempt dedup, revoke/recovery invalidation,
late receipts, terminal receipt immutability and rollback. RLS case requires a
non-superuser/non-BYPASSRLS test role or reports a skip. No default database fallback.
No tests were executed or added to CI by this task.

## AI-51 deployment contract source

`test_deployment_profile.py` covers incomplete inventory, unsupported persistence
and continuity, strict scalar/unknown fields, prohibited content metadata, missing
egress disclosure, external inference under customer-hosted mode, Air-Gap vendor
management denial, fingerprint order stability and forged-instance revalidation.
Pure model contracts; no service mocks, application/database/provider setup.
Tests were not executed under the current runtime verification restriction.

## Telegram direct acceptance (2026-11-21)

`test_telegram_acceptance.py` covers real signed Telegram callback admission on
temporary SQLite/FastAPI: unlinked/self/member/foreign/inactive actors, membership
and binding revocation, wrong channel/message, changed revision, reject/expiry,
concurrent distinct clicks, reopen plus one resume claim and post-vote revocation.
`test_telegram_trigger_acceptance.py` uses the real engine and approval-only DAG to
verify preview creates no run, matching input reaches one WAITING_APPROVAL gate,
duplicate/reopened consumers do not repeat it, hourly capacity, unrelated/bot/unlinked
exclusion and current principal/workflow/binding/revision/lease/text expiry checks.
Both files passed 26 cases under a no-network/no-subprocess audit guard; 39 existing
Telegram/shared cases passed separately. These are direct integration tests, not
provider-originated live events. Private provider readiness and limitations are
recorded in docs/telegram-direct-acceptance-2026-11-21.md.

## Explicit approval policy regression contracts
test_approval_modes.py uses actual SQLite/FastAPI/engine and signed callback fixtures
for explicit/legacy independence, continuation self/author votes, roles/status/quorum,
revocation before resume, invalid policy rejection, Chat compilation/card labels and
protected exact PR-write downgrade denial at authoring/suspend/write authorization.
No mocked services or live provider/model calls. Selected together with the existing
Telegram, ingress, chat and PR approval cases in security CI.

The guarded API audit's PR-write creation case explicitly asserts the compiled
checkpoint mode=INDEPENDENT alongside its TTL, retaining current grant revalidation
and inactive-workflow assertions.


## Scoped ingress verification
test_scoped_ingress_claim.py uses real SQLite/FastAPI to verify exact-event claim/maintenance isolation, unchanged unrelated outbox rows and expired inputs, missing/terminal selection behavior, default global compatibility and targeted worker processing without inference.


## PostgreSQL acceptance CI
PostgreSQL fixture supports RUNNER_TEST_REQUIRE_RLS=1: missing explicit DSN or psycopg2 is failure, and a superuser/BYPASSRLS role fails before schema creation. Non-required local runs retain explicit opt-in/skip behavior. Every test schema is uniquely named and dropped after the case. CI rejects any skipped test in these suites.


## PostgreSQL operation-intent journal
test_runner_postgres_operations.py is selected by real PostgreSQL CI. It covers concurrent operation claims, crash/lease takeover denial, late UID after UNKNOWN/recovery without revival, duplicate/replaced UID, owner-vs-operation tokens, tenant boundaries, definitive not-dispatched recovery and refusal to assert Ready/Running/Released.

test_runner_postgres_cleanup.py is selected by required PostgreSQL CI. Real isolated
schemas verify atomic revocation/intent, exclusive dispatch, exact UID/token checks,
unknown outcome fencing and late acknowledgements after recovery, definite-unsent
retry, expired-attempt cleanup, creation receipt preservation, tenant RLS, SQL-trigger
rollback and new external-effect denial. Fixtures seed acknowledged identities only;
no cluster transport or process termination is simulated or claimed. Local runtime
verification remains restricted.

test_runner_kubernetes_cleanup.py and runner_kubernetes_support.py exercise the
actual TLS Kubernetes API and real PostgreSQL under explicit disposable kind
configuration. Required CI fails on missing kubeconfig/cluster acknowledgement;
fixtures accept only kind-ai56-cleanup on a loopback endpoint and create uniquely
named namespaces plus suspended Jobs. Namespace-scoped RBAC and a namespace-name
limited ClusterRole supply short-lived service-account tokens. Credentials remain
in temporary files outside artifacts. Tests cover acknowledged Stop/Delete, UID
replacement before/after reads, genuine 409/403 responses, policy/recovery changes,
absence, retained protection resources, pre-Start cleanup, installation mismatch,
untrusted CA and endpoint rejection. Teardown uses exact fixture UIDs. These are
API transport contracts; they do not verify Kata/Cilium, running agent termination
or Released. Local cluster/runtime execution remains restricted.

Shared workspace cases cover authoring, run admission, revision capture, verifier receipts, commit construction, Draft PR evidence, independent approvals, reconciliation admission and hosted session identity. Cases were reviewed as source.

AI-81 test_shared_workspace_authoring_api.py uses real FastAPI and SQLite to exercise create, YAML edit, revision history, invalid graphs, target grants, department changes and activation after revocation.

AI-82–86 shared-workspace regression coverage is selected in backend core CI. Local Git and SQLite cases verify pinned bytes, frozen digests, durable ownership, stale verifier receipts, approval revocation and scoped reconciliation. Live Docker, inferred model output and GitHub publication have separate pilot acceptance criteria.

AI-85 HTTP coverage checks path redaction in execution list and detail, scoped manager reconciliation and isolation from cross-tenant requests.

AI-88 hosted regression uses persisted SQLite step and task identities, captured policy, exact lease/receipt generations and private directory fixtures. It covers write vs read role binding and connector revocation without provider calls.

test_memory_source_access.py uses real SQLite/FastAPI, current users/memberships,
AgentRun records, a real isolated EventBus and EventScope. Security CI covers declared
source list/context/count filtering, multi-source membership revocation, selected
department/admin limits, foreign/missing/wrong-project sources, denied create/delete,
source-free compatibility, metadata-only source events, historical event gating and
unscoped runtime omission. No model/provider calls, mocks or active platform data.

Memory source mutation fixtures use organization admins selected into Engineering
to exercise source denials beyond the existing admin-only route gate. Manager
create/delete remain HTTP403, verified as a separate compatibility regression.
`test_dependabot_review_policy.py` covers exact provider Bot identity exemption,
ordinary review counts, legacy receipt compatibility, and retained CI/change-request
blockers through pure policy functions. Tests were not executed.

## AI-52/55 artifact acceptance
test_artifact_postgres.py uses the real disposable PostgreSQL fixture and local files to check manifest visibility, idempotent CAS, concurrent writers, current-policy denial, stale owners/recovery/revocation, corrupted/missing/symlink blobs, tenant RLS, sequential versions, transactional rollback and lease expiration while a head lock is held. Abrupt child exits after blob and metadata commits verify crash boundaries. No mocks, application startup, models, live connectors or customer database. It is selected in required PostgreSQL CI; explicit DSN/restricted-role requirements remain unchanged.

Artifact persistence local acceptance on 2026-11-27: 19 new and36 existing PostgreSQL contracts passed (55 total, zero skips) against disposable PostgreSQL14.18/restricted role and real local files. PostgreSQL17 CI selection is configured but not yet executed for this change.

AI-81 contract coverage in test_shared_workspace_contract.py checks JSON/YAML preservation, all-verifier DAG dependencies, explicit opt-in and fail-closed production/Playground admission. Shared workspace definitions reject both step and flow-edge conditions at authoring with `SHARED_WORKSPACE_DAG`.

The real Kubernetes cleanup TLS rejection test supplies a temporary certificate from an unrelated authority. It satisfies the bounded explicit-CA configuration and asserts that the TLS handshake fails against the disposable cluster with a credential-free diagnostic.

The Direct API session reload contract saves non-ASCII content and checks UTF-8 at the scoped transcript path. It checks POSIX mode bits only on POSIX hosts.

AI-83 test_shared_workspace_tree.py covers path, mode, base and deletion identity, independent verification copies, and rejection of links/tampered content. The tests were not executed.

AI-83 test_shared_workspace_verifications.py adds real SQLite source coverage for latest receipt, missing required receipts and generation change. Unexecuted.

AI-84 test_shared_workspace_commit.py checks exact raw Git commit bytes despite attributes, pinned parent, deletion and secret rejection. Source only, unexecuted.

AI-84 test_shared_workspace_github.py covers exact Draft PR proof and fail-closed head/base, draft, marker and number mismatches. Source only, unexecuted.

AI-87 adds hosted session identity source tests for exact version/cwd/session evidence. No SDK or Docker execution.

AI-88 hosted source tests assert wildcard stays read-only and only explicit Write/Edit enables editing. Tests were not executed.

Shared workflow contract source tests cover opt-in preflight without Playground admission and rejection of conditional required workspace roles. Unexecuted.

AI-85 test_shared_workspace_verifications.py adds evidence projection assertions for tenant scope, latest matching receipt and private host path omission. Unexecuted.

Shared workflow authoring source tests cover bounded verifier argv and rejection of concurrent backend overrides. Unexecuted.

Shared workflow source tests cover the independent approval barrier and reject continuation-mode publication approval. Tests were not run.

AI-86 shared workspace receipt tests contain source coverage for read-only uninstalled-layout rejection and installed-layout recognition. The cases were not executed.

AI-86 test_shared_publication_reconcile_api.py adds HTTP source coverage for manager role, cross-tenant denial, revoked manager role and active-run denial. Unexecuted.

AI-86 SQLite source tests cover unique Docker resource reservation, identity mismatch rejection and exact removal receipt settlement. Unexecuted.

AI-86 test_shared_run_admission.py uses real SQLite and POSIX locks for duplicate admission, wrong-host recovery and active-run lock protection. Source only.

Shared admission source tests cover scope-bound recovery hints before checkout and their dismissal after recovery. Unexecuted.

Shared checkout source tests cover exact pinned blob bytes and executable mode with Git line-ending attributes. Unexecuted.

Shared publication journal source assertions cover duplicate dispatch, mismatched remote commit, receipt settlement after failure and denial of a new PR action on a terminal run. Unexecuted.

Shared approval source coverage exercises an independent vote and claim against real SQLite, then rejects a replaced passing check receipt and a revoked approver role. Unexecuted.

Shared-run admission source coverage checks queued-input mismatch and revision drift before owner registration. Unexecuted.

Shared publication journal source checks cover cancellation of the publishing task while the parent run is still active. Unexecuted.

Shared task source coverage checks that a late cleanup error does not replace a persisted cancellation. Unexecuted.

Shared-workspace SQLite source fixtures include the immutable editor-agent identity used by writer fencing.

Shared run source coverage rejects a replay of a settled editor task and checks that the rejected transaction leaves no writer and no generation advance. Unexecuted.

Artifact crash-boundary tests launch the interpreter from poc so child processes import the same storage packages under root-level CI. The intentional exits and PostgreSQL/filesystem assertions still run against the real test services.


Portable cases also cover configured skill roots without home scanning, absent channel binding without explicit destination, and no fixed display-label alias substitution. Existing connector rejection fixtures use a generic invalid display label.
## Project file-version contracts
test_context_file_versions.py is selected in security CI and uses real project files, SQLite, supervisor/EventBus, symlinks, FIFO and atomic link swaps. It covers exact-byte invalidation, changed-source pending admission, index payload replacement/range bounds, path and byte limits, bounded discovery and exclusion of the reader task result. It invokes no index/provider service and uses no service mocks. Local tests remain unauthorized.

`test_workflow_repository_browsing.py` uses real FastAPI routing and SQLite
with recorded GitHub response shapes at the outbound transport boundary.
It covers department and tenant scope, denied branches, revocation during
provider reads, evidence binding, omitted patches and changed PR revisions.

`test_workflow_impact.py` uses real FastAPI and temporary SQLite to check signed
delivery, arrival before publication settlement, merge timing, review dedup,
tenant isolation and unanchored provider identities.
The publication acceptance case pushes a draft branch through the workflow
publisher to a disposable Git repository and uses a local FastAPI provider.
The required Linux Docker variant starts the saved workflow through the actual
execution API and Direct worker, uses sandbox Edit, checks its diff and server
publication receipt, and asserts workspace release. Both variants deliver a
signed event from the real merge, then reconcile a real revert through the
scoped API. Duplicate deliveries and scans preserve single counts.

`test_github_revert_evidence.py` compares actual local Git objects across
merge, off-branch revert, and exact inverse history. The FastAPI impact tests
exercise reconciliation authorization and distinct merge/revert counts.
Discovery covers a misleading trailer and a recent inverse with custom prose.

`test_workflow_impact_scans.py` covers concurrent claims, abandoned lease
rollback, initiator revocation and the Cron task lifecycle using real SQLite.

`test_workflow_script_docker.py` exercises confirmed script retries using
single-repository and exact checkout inputs, a moving real Git branch,
distinct task attempts and evaluation lineage. An optional validated exit
permits independent downstream scripts; malformed output cannot retry or
become optional. A revoked source grant prevents retry during backoff.
`test_workflow_script.py` also verifies the persisted retry proof rejects
missing exit events and changed workspace cleanup state, commit and image.

`test_workflow_online_evaluation.py` covers strict numeric responses, saved
revision binding, tenant scope, rubric preservation, lack of runtime and budget
denial. The two-revision test executes four task-backed workflows through the
authenticated execution API and Direct worker, updates the saved prompt between
revisions, and grades via the scheduled evaluation poller and API against a
loopback endpoint with real SQLite and FastAPI. It checks the redacted
wire payload, budget hold before dispatch, token accounting, score cohorts, and
repeat-safe charging across the scheduler and API. Repeated one-run samples
reach additional runs in the same revision and eventually report exhaustion
without a new judge request or charge.
`test_direct_trace_acceptance.py` scores a successfully retried step through the
real Direct worker and a loopback judge. It checks that only the completed
attempt supplies output and rejects duplicate attempt numbers and missing retry
evidence in the saved history.

`test_workflow_evaluation_jobs.py` checks deterministic enrollment, stale
lease fencing, current opt-out, revoked initiator and missing judge deferral.

test_workflow_interruption.py uses real SQLite, a subprocess exiting mid-transaction,
Ed25519 keys and competing writers to test retirement, rollback, stale evidence,
pre-dispatch exclusion, unfinished calls and preserved budget reservations.


Access policy regressions cover ordinary task/chat/approval events on an organization-wide agent in another department and reliability metrics projection. Kubernetes fixtures require literal boolean cleanup authority and reject additional Pod-level authority fields. Live cluster verification is performed by the existing isolated CI matrix.

Legacy event replay tests reject an unowned workflow origin even when its task and agent belong to the caller, then verify enrichment once ownership is explicitly established in the fixture. Kubernetes cleanup callbacks return literal True on an authorized path; None, False and truthy non-booleans cannot reserve or mutate cleanup.


The real Kubernetes admission test exercises ordinary native delete authority with impersonation, confirms denial for both protection and Namespace, then grants exact named retire permission and verifies dry-run acceptance. Kata cleanup has narrowly scoped retire grants for verified retirement.


Runner Pod cases verify the manifest's independent deadline, read-back rejection of altered deadlines, an unprivileged Pod writer with a forged owner denied by real admission, missing owner/deadline denied, and immutability of the actual controller owner. The real Job-generated Pod still uses its approved profile cap.


Automatic interruption coverage uses a real SQLite owner, real subprocess termination, filesystem absence and private loopback mTLS. It verifies that active and partially cleaned attempts remain held, fresh signed evidence retires through the CronSchedulerEngine entry point, and stale nonce, changed snapshot, stopped scheduler and absent/unauthorized evidence are denied.

The missing Pod deadline case requires HTTP 403 and one of the explicit Pod/profile admission denial reasons.


Event scope regression counts one resource projection per activity event against real SQLite, and revokes the selected department between events to prove current access is still enforced.
