# GitHub automation

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
covers test_security_audit.py and disposable PostgreSQL restore and epoch tests.

The offline-release backend shard verifies the pinned Helm archive before
linting and rendering. It uses temporary keys, OCI layouts and signed pilot
observations. It never imports registry images or grants release approval.

The runtime shard includes `test_workflow_cleanup_recovery.py` with real
SQLite and loopback Direct subprocesses, including terminal cleanup recovery
and reviewer settlement.

The runtime shard runs `test_direct_budget.py` beside the existing Direct
trace acceptance. It uses disposable SQLite and loopback HTTP only.

Required backend CI runs the native npm build benchmark in an independent
matrix shard using the same pinned Node image as the small and dashboard
cache cases. The native report is `backend-tests-native-cache`; the ordinary
cache timing and runtime regressions remain in `backend-tests-runtime`.
The runtime shard explicitly selects the Python dependency-cache benchmark
from `test_workflow_python_cache_docker.py` alongside the script sandbox cases.
The PostgreSQL shard selects both the recorded Runner prerequisite contracts
and the disposable Kubernetes prerequisite/admission cases.
It also selects the workflow-history v5 preview, exact import/hold/RLS and
versioned source-freeze tests alongside the existing v1–v4 migration cases.

`runner-kata-host.yml` verifies hardware virtualization on a disposable x86_64
Ubuntu runner. It then installs digest-verified Kata 4.4.0 inside a dedicated
kind node and launches the restricted Runner Job template with a fixed guest
probe. The check compares the guest and host identities and independently
observes the QEMU process and owned Pod disappearing after foreground Job deletion.
The disposable node uses a 4 GiB private shared-memory mount for the QEMU backend.
The same workflow installs pinned dual-stack Cilium. It compares a Kata Job
without a policy with the Runner Job behind the generated deny-all policy and
retains an ordinary Pod control on the Kata host node.
The final Kata check uses temporary PostgreSQL with a restricted RLS role and
loopback mTLS. It requires exact Kubernetes guard UID receipts, encrypted input
delivery and signed read-back, durable Ready and acknowledgement of the Start Job.
It stops the live Job through the UID-fenced journal, ties the live QEMU process
to the owned Pod's CRI sandbox and observes workload absence before signing
termination with a fixture key. It observes the owned Pod's Cilium endpoint
and memory-backed scratch volume disappear. After the proof is recorded, the
scoped cleanup transport removes the deny-all policy, quota, service account
and namespace, with matching UID receipts and live absence checks.
The workload fixture is built from pinned Python and lockfile wheel hashes and
published to a disposable loopback registry. A CI-only Kubernetes exec tunnel
relays the encrypted TLS records between the guest bootstrap client and the
private receiver. The fixture engine consumes the verified input in tmpfs,
emits its digest and guest boot identity, and uses the signed Running gate.
The independent fixture monitor serves Running, termination and release
observations over its own challenge-bound mTLS endpoint. At each of the three
settlement gates the fixture interrupts the authenticated connection before the
reply, verifies the unchanged journal, and restores the channel for settlement.
The receiver loads a
signed CRL and demonstrates that the workload certificate is rejected while
the control certificate remains usable. The Cilium agent endpoint inventory,
CRI sandbox, scratch and capsule absence feed a signed release observation.
The distinct read-only observer credential verifies live Kubernetes NotFound
for all owned objects before the journal settles Released.
The lifecycle acceptance runs for distinct Standard, Large and X-Large
profiles (500m/512Mi, 1000m/1024Mi, 2000m/2048Mi) in sequence. It checks
the actual charged quota, containerd OCI resources, QEMU's kubelet Pod
cgroup limits and the guest CPU capacity before completing each run.
The workflow requires exactly the three non-skipped profile cases and uploads
their JUnit results as `kata-lifecycle-acceptance`.

Core backend CI runs `test_workflow_controls.py` for operator list/detail flags,
cancellation races, cleanup fencing and revision-bound rerun. The Chromium
check exercises queued cancellation, an active Direct stop and rerun through
the history table. Core also runs the isolated real-worker stop acceptance.

Required Dashboard checks run the Chromium workflow trace, Mini-Chat, evaluation and
repository browsing cases after the Vite
production build on Ubuntu 24.04, supported by the pinned browser package.
The local composite action installs Python dependencies from
`uv.lock` and Playwright 1.59.1 in runner-owned temporary storage. It starts a
loopback preview, runs the real FastAPI/SQLite and Direct worker fixture with
temporary data, and fails if the test is skipped. The preview is stopped on exit.
The repository case uses recorded GitHub responses and ephemeral App credentials
to exercise real branch discovery and revision-bound PR diff endpoints.
The Mini-Chat case verifies real Direct worker streaming, conversation-bound
scope switching and replay in the built dashboard.

The PostgreSQL persistence job also runs an encrypted backup and restore of
one disposable staged cutover schema. Its admin DSN and service container ID
are restricted to the job's disposable PostgreSQL instance. The acceptance
restores into a randomly named database, checks exact rows and recovery holds
as the restricted RLS role, and drops that database on completion.

The Hosted Claude check runs the pinned native CLI, SDK connector and Unix
relay in a network-disabled container. A disposable broker fixture serves
the Messages SSE exchange and checks the exact authorization and tool calls.
The check also restores a private transcript in a fresh CLI config directory,
where the native worker must resume the same session with tool access disabled.

The required Workflow Cron check runs the schedule policy cases and uses a
disposable RabbitMQ service in the `cron_acceptance` virtual host. The test
waits for a real UTC Cron slot, observes the confirmed queue delivery and
sends a duplicate before starting the worker. Both messages drain with one
terminal execution and no dead letter. Only the CI service credentials are used.
The same isolated broker check holds a resource at an approval, lets an
independent webhook finish, then runs the coalesced input after approval rejection.

The isolated security suite exercises task SSE replay, stream authorization
and checkpoint fencing through signed HTTP requests and temporary SQLite.
It also checks the global runtime activity stream with real EventBus delivery
and concurrent persistence.
The isolated security suite checks tool redaction, byte limits and diff
capture using temporary workspace files.
The runtime suite executes Direct API chat and workflow trace acceptance
against a scripted loopback HTTP provider and disposable tenant storage.
It also runs the Direct MCP acceptance and deployment profile cases. The
stdio server is a disposable subprocess using the locked MCP SDK.
The remote MCP acceptance cases use a disposable local TLS certificate and the
locked SDK's Streamable HTTP and SSE transports.
The required backend matrix includes `windows-resume` for Direct Chat resume,
cross-process session locking, and persisted Anthropic thread state. The Linux
runtime suite also runs the Chat resume acceptance.
The core suite includes the raw Anthropic and OpenAI-compatible stream parsing,
redacted preview, and multi-repository checkout contract cases. The Linux
runtime suite includes the personal and interactive workflow Hosted session
cases, including their encrypted checkpoint, identity, and accounting gates.
The Linux runtime suite preloads the pinned Python image for the repository
script acceptance. It uses temporary Git history, a real Docker container
and the saved DAG through approval. The core suite runs branch contracts.
The runtime suite also selects the Docker workflow-impact case, which drives a
sandboxed Direct API edit, draft publication and workspace release before the
real local Git merge and revert reconciliation. The security suite retains the
publisher-only variant.
The Docker stop case verifies a running script via an in-container marker, then
checks container absence, workspace release and cancellation of the successor.
The parallel repository case uses two repository-scoped tokens from a local
GitHub App fixture and verifies token isolation during pinned replay.
Runtime CI checks encryption and cache isolation, then installs and restores a
hash-pinned Python dependency set in Docker. JUnit records three runs with
caching disabled and three cold/warm pairs with timings for each workflow phase.
Runtime CI also preloads a digest-pinned Node image for offline `npm ci` and
restored `NODE_PATH` verification using integrity-pinned dashboard packages.
The dashboard-scale case measures the full locked Linux x64 install against
three restored runs and records the encrypted archive size in JUnit.
Runtime CI runs the interactive session contracts and exercises signed Slack
and GitHub thread ingress, Direct worker resume and DAG restoration.
Direct trace acceptance includes a loopback Chat Completions stream through
the real worker, with fragmented tool arguments, cursor replay and token usage.
It also checks that a missing terminal frame prevents the next tool dispatch
and keeps projected workflow spend incomplete.
Runtime CI also exercises governed GitLab checkout through the actual HTTPS
client against a loopback provider. Security CI selects the GitHub App token
scope and rotation contracts using local signed fixtures.
Security CI checks scoped branch discovery and PR diff reads against recorded
provider responses, including revocation and head changes during a read.

Isolated API CI exercises the Workflow Impact contracts with real temporary
SQLite and FastAPI and locally signed GitHub App payloads.
The Impact publication case also creates an actual Git branch, merge and revert
in a temporary repository and reads their objects through a local provider.
The repository suite verifies revert proof against real disposable local Git history.
The isolated API suite also covers impact scan leases and Cron integration.
It checks online evaluation revision provenance, scope, score validation and
budget refusal on temporary SQLite. A two-revision test runs the Direct worker
against a loopback endpoint and checks redacted requests, budget settlement and
score comparison without external credentials.
The API suite also checks the automatic evaluation queue and lease fencing.

Runner CI selects the private monitor's loopback mutual TLS, challenge replay
and POSIX evidence spool contracts without starting a Runner deployment.

Disposable PostgreSQL Runner CI selects the signed termination and release
contracts, typed TLS absence and atomic cleanup journal settlement.

Disposable PostgreSQL Runner CI selects `test_runner_readiness.py` for
signed Ready evidence and private endpoint contracts. The selected input
assembly cases cover atomic settlement and current source authority.

Disposable PostgreSQL Runner CI selects workload proof, Kubernetes
ownership comparison and POSIX capsule read-back tests. No deployment
or workload attester is enabled by the tests.

Runner CI selects the signed delivery contracts and the POSIX encrypted
capsule read-back case in the disposable PostgreSQL job. It also covers the
destination's current PostgreSQL dispatch authorization. No application
startup or deployment acceptance depends on a synthetic receiver response.

Runner CI selects `test_runner_prepared_input.py` for real temporary-file
read-back and existing PostgreSQL input assembly tests for live source policy.

Runner CI selects recorded prerequisite cases and verifies Standard, Large and
X-Large guard observations through the disposable kind TLS API with a read-only
service account. An extra NetworkPolicy must fail observation. The cases do not
start a Job or advance the Runner lifecycle.

Security CI additionally selects test_chat_principal_boundary.py for actual chat HTTP
creation/reuse/resume/session actions with real SQLite/EventBus and the actual runtime
stopped at admission. No model, worker or service mocks are used. Existing task context
and PostgreSQL archival suites remain selected without changing the62-table inventory.

Security CI additionally selects test_task_read_contexts.py for normal HTTP task
admission with real SQLite and the product memory transport. PostgreSQL CI selects
test_task_context_migration.py for task identity archival/holds and strict scope
validation. No faked services, workers, model or provider calls are introduced.

Security CI additionally selects test_runtime_context_access.py for real SQLite,
filesystem, EventBus and supervisor current-initiator/source checks. Existing HTTP
memory source/quarantine suites remain selected; no model/provider calls or workers.

## Metadata-only labeling events
Public-repository default policy blocks pull_request_target; labeling instead uses
pull_request for same-repository branches and workflow_run after PR CI completion
for forks. The privileged workflow_run executes default-branch inline code only:
no checkout, downloaded artifacts, cache restore, PR scripts or shell evaluation.
It resolves PR numbers from run metadata or GitHub's commit association API, then
freshly reads the PR and requires matching base repository, current head SHA and
head repository. Obsolete/closed run associations are ignored. CI success does not
grant approval, merge, publication or application permissions through labels.
Manual workflow_dispatch takes one positive integer pull_request_number to repair
labels from current metadata, including a closed PR for operator reconciliation.
Permissions are contents:read, pull-requests:write and issues:write. GitHub requires
pull-requests:write to label a PR even through its issues label endpoint; an actual
remote 403 verified that read-only PR permission is insufficient. Fork pull_request
jobs skip the read-only token and use the metadata-only workflow_run fallback.
Current title/file metadata drives only the existing managed area/type labels;
repository event policy and application authorization are not changed.
See https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target.

## Reviewed action refresh
Immutable pins use checkout7.0.1 (3d3c42e), setup-uv10.4.0 (1db35dd),
setup-buildx4.4.1 (f87e599), login4.8.0 (8aa5831) and metadata6.2.0 (dc80280).
Their exact tag commit identities were checked against official repository refs.
setup-uv resolves latest-known with require-checksums=true, so its pinned action
must contain trusted checksum evidence for the selected uv binary. Existing frozen
dependency installs, nonprivileged test databases and no-skips gates remain required.
Each required PR container job actually runs metadata-action with a generic image
name and rejects empty tag output, without registry credentials or publishing.
login-action remains exclusively in the existing trusted post-CI publication job;
master publication evidence is required before claiming registry compatibility.

Core CI selects test_shared_workspace_pilot_preparation.py: offline packet safety,
real Python verifier processes and real SQLite/FastAPI inactive authoring/revoked
target checks. It does not enable or execute the live AI-86/89 pilot.

Required PostgreSQL persistence contracts select test_memory_migration_lineage.py
for project-memory task/run provenance and archive-only preservation. It uses the
existing disposable PostgreSQL namespace fixtures; local execution remains restricted.

Core CI selects test_portable_configuration.py for explicit server local-Git roots
and required repository-report targets, using real SQLite and temporary Git repos.

Runtime CI includes test_hosted_usage_evidence.py: strict terminal accounting and
real SQLite preservation of UNKNOWN hosted budget reservations, without provider calls.
Security CI additionally selects test_memory_quarantine.py for AI-65 real SQLite/
FastAPI quarantine, restoration, CAS/audit rollback, legacy schema and context/event
exclusion contracts. It uses the same disposable job and existing CI required gate.
Required PostgreSQL selection includes test_postgres_policy_capture.py for
same-cursor current ceiling capture and actual lock ordering. Configured only;
no local tests/imports/build/CI execution in this source-only task.

Required PostgreSQL selection adds test_source_copy.py, using real private files
and transactional authority for inactive source preparation. Configured only;
not run and not evidence for a runtime mount, VM or cleanup acceptance.

Runtime selection adds test_gitlab_snapshot_contracts.py; existing GitLab TLS
negative cases include pinned tree/raw blob routes. No local/CI execution.
The separately opted-in manual real-project snapshot test remains excluded.

Backend runtime selection includes test_gitlab_read_contracts.py and
test_gitlab_read_https.py (pure contracts and actual TLS error-only cases).
test_gitlab_read_live.py remains manual/excluded, with explicit isolated-project
authorization/settings. No CI push/run, local tests or GitLab calls performed.

Required PostgreSQL selection includes test_runner_input_payload.py and
test_artifact_input_assembly.py for canonical envelope and real input-authority
contracts. Configured only; no tests, builds or CI runs were performed here.

Required disposable PostgreSQL selection additionally includes test_artifact_base.py
for exact planned-base input reads. Configuration only; no CI/local test execution.

Required PostgreSQL CI selects test_runner_provisioning.py for real database/TLS
negative coordinator contracts, without successful cluster simulation. Configured
only; no CI/local execution, deployment or cluster activity in this task.

Required PostgreSQL selection adds test_runner_cluster_failures.py for atomic
failure fencing and late UID source contracts. No CI push/run or local execution.

Required PostgreSQL selection adds test_runner_cluster_receipts.py for atomic
create UID/effect settlement and real SQL-trigger rollback cases. Configured only;
not executed or pushed under current source-only authorization.

The required disposable PostgreSQL selection additionally includes
test_runner_cluster_dispatch.py for inactive create-dispatch fencing. Configured
only; no CI/local tests or database operations ran in this source-only task.

AI-56 runtime selection additionally includes test_kubernetes_protocol.py and
test_kubernetes_transport_https.py: pure wire contracts and real loopback TLS
negative cases. Manual test_kubernetes_transport_live.py is deliberately excluded;
it needs separately authorized isolated-cluster mutation settings. No CI push/run,
local tests/imports/build or cluster calls occurred in this source-only task.

## Gemini PR reviews
.gemini/config.yaml enables automatic summaries and reviews for non-draft PRs.
There is no Claude review workflow or Claude credential requirement.
The Gemini GitHub App already includes this repository. Historical reviews in
Law-Firm-server PR16 were posted March 20, 2026; they do not prove current service
availability. Google sunset the consumer GitHub review service July 17, 2026.
Current setup requires the Google Cloud connection and its billing/Secret Manager
prerequisites. No review has yet verified this repository's activation.

## Required checks and execution boundaries
`workflows/ci.yml` runs on pull requests, main/master pushes, v-prefixed tag pushes and manual dispatch. Read-only GitHub permissions, disabled checkout credential persistence, job deadlines
and fail-fast:false preserve independent failure evidence. No production secrets, cloud
credentials, provider keys or live notification destinations are supplied. Python uses 3.11,
frozen uv.lock with the dev extra and --no-install-project. All backend tests use --noconftest
to avoid the shared default-database reset hook. Each matrix job has its own disposable runner.

Backend tests are selected explicitly after source review:
- core: workflow_revisions, workflow_origin, workflow_playground, direct_reasoning,
  direct_pricing, repo_cache (six test_*.py files).
- security: organization_provider_credentials, connector_execution_security, workflow_chat,
  workflow_pr_authoring (four files).
- runtime: execution_backends, claude_hosted, completion_validation, sandbox_diagnostics,
  direct_runtime, workflow_notification_modes (six files).

Real SQLite, local Git/files, FastAPI/JWT and local Unix HTTP contracts are used. Hosted SDK
contracts do not start the SDK or Docker or call a provider. Other unreviewed legacy suites
remain outside CI; this is not full-system or live integration coverage. JUnit artifacts have
unique per-suite names and 14-day retention, uploaded even on test failure.

Dashboard checks use Node22/npm ci, named lint/TypeScript/unit-test/build steps. All
`tests/*.test.mjs` files run, rather than only one named file. Build does not replace tsc.
Container build validates API/worker/dashboard images without login or publishing on PRs
and non-publishing manual runs. CI required aggregates Image plan, all backend suites,
dashboard and the applicable build checks; failures/cancellations/unexpected skips fail it.
Publish runs skip build-only checks because the gated publishing job builds each image once.
The image matrix is defined once in Image plan and shared by build/publish jobs.

## Immutable Actions and updates
All external uses references are pinned to full commit hashes with readable version comments.
Dependabot checks github-actions weekly and opens reviewable update PRs; no automatic merge.
Pinned commits were resolved from the upstream GitHub API. No untrusted PR text is interpolated
into shell or script source. The matrix test list is passed as environment data.

## Unified image publishing
ci.yml owns checking, building and publishing; images.yml is removed. A main/master or
v* tag push runs tests once and publishes only after CI required succeeds. Manual dispatch
builds without publishing by default; publish=true opts in only on main/master or v* refs.
Other refs cannot publish, even with that flag. PR code never runs in a packages:write job.
Only Publish image receives packages:write and GHCR login; read-only Container build
uses push:false and pr-* cache scopes. Publishing uses separate component cache scopes.
Images retain lowercase ghcr.io/<owner>/<repository>-<component> names, sha-<fullcommit>,
branch/tag tags and no implicit latest. Tests do not run twice on master anymore.
New PR runs cancel older runs for the same PR; publishing runs are not cancelled mid-push.
No deployment or automatic merge is configured.

## PR labeling
pr-labels.yml uses same-repository pull_request opened/reopened/synchronize/edited/
ready_for_review, post-CI workflow_run for forks, and manual PR-number reconciliation.
It reads current metadata/files through GitHub API, never checks out or executes PR content.
Only it receives issues:write and pull-requests:write. Missing managed labels are created;
managed area/type labels are synchronized while unrelated labels remain. Areas: backend,
frontend, tests, docs, ci, infrastructure, dependencies. Types use conventional PR titles.
Renames consider old/new paths. Same-repository metadata labels can run during merge
conflicts; fork labels require an associated completed PR CI run. Labels are not CI evidence.

## Merge enforcement limitation
The current public repository reports master protected=false. Earlier HTTP403 evidence
concerned its former private-repository plan and does not establish a current plan limit.
CI required remains a reporting/publishing gate until protection is actually configured.
A separately configured protection policy should require CI required with an up-to-date branch and pull-request-only changes,
apply restrictions to administrators, prohibit force pushes/deletion, and configure appropriate
review requirements. Preserve existing rules when applying protection. Do not claim labels,
CODEOWNERS or an Actions workflow can substitute for server-enforced branch protection.

## Verification
CI hardening is verified on GitHub in the organization runtime PR. No local model calls,
application startup, Docker execution or local test/build/lint/typecheck is performed.

## Master Actions synchronization
Master now owns the hardened workflow baseline and runs 11 backend files available there.
This branch preserves all 16 contracts because its five feature-specific files are present.
The November5 master synchronization includes the merged frontend tests from PR #24
and the unified ci.yml publishing path. This PR retains its 16 backend contract files;
images.yml stays deleted. Feature-specific Anthropic Message Threads documentation is
preserved alongside master frontend-test guidance. Syncing master does not merge this PR.


The security matrix now additionally selects test_access_policy.py, test_access_lab_setup.py and
test_skill_connections.py (19 backend files total on this branch). They use actual temporary SQLite,
FastAPI/JWT, Markdown/JSON inputs and private filesystem fixtures, without application lifespan,
provider calls or live messages. Existing current-identity fixtures are aligned with DB-backed scope.
No CI dispatch or local test/build/typecheck/lint was performed in this task.


Security CI additionally runs test_workflow_pr_approvals.py: pure PR projection/configuration and real temporary SQLite/FastAPI approval ownership/roles/expiry/write-grant contracts. No provider network or model calls. Local execution remains restricted.


The backend matrix adds suite=api, running run_api_audit.py in a disposable source snapshot with the no-network/no-child-process guard and runtime disabled. Its reviewed HTTP selection uses temporary SQLite/real FastAPI/JWT and produces JUnit/summary artifacts under RUNNER_TEMP. Existing core/security/runtime suites are unchanged. The existing backend aggregate includes the new matrix member, so API failures fail CI required.

AI-28 adds signed Telegram and Slack webhook ingress contracts to the isolated API suite. Tests use temporary SQLite and exercise persisted deduplication and retry state without contacting a provider.

AI-46 security CI also selects test_channel_ingress_api.py for verified ingress, channel trigger and approval callback contracts on temporary SQLite/FastAPI, without sending live provider actions.

Security CI includes the real SQLite/FastAPI relevance admission, deduplication and capacity contracts.

Telegram-only acceptance CI additionally selects test_telegram_acceptance.py and
test_telegram_trigger_acceptance.py. Actual temporary SQLite/FastAPI and the real
workflow engine verify negative actors/scopes, rejection/expiry, restart fencing,
concurrent callbacks, preview, deterministic trigger dispatch, bot/unlinked exclusion,
capacity and post-reservation policy checks. No Telegram credentials or model calls.

Security CI additionally selects test_approval_modes.py: actual SQLite/FastAPI/engine
checkpoint mode compatibility, authority and protected-write fencing without live
Telegram, model credentials or application lifespan.


Security CI selects test_scoped_ingress_claim.py to ensure exact-event claims and scoped maintenance/consumer processing never advance unrelated pending work. These contracts use actual temporary SQLite/FastAPI with no provider or model calls.


## PostgreSQL acceptance CI
PostgreSQL persistence contracts is a required CI job, using an isolated postgres:17 service and disposable runner_ci NOSUPERUSER/NOBYPASSRLS role with namespace-creation rights only in its test database. It installs the locked postgres extra and runs runner/configuration/execution migration suites with --noconftest. RUNNER_TEST_REQUIRE_RLS=1 forbids missing DSN/dependency or privileged-role evidence. Empty/skipped JUnit evidence fails; CI required includes this job. No production credentials, migrations, provider calls or application workers.


## PostgreSQL operation-intent journal
The required PostgreSQL job also selects test_runner_postgres_operations.py; no skip or privileged-role acceptance is allowed.

AI-55/56 additionally selects test_runner_postgres_cleanup.py in the same required
PostgreSQL job. It uses the existing real disposable server and restricted role for
cleanup intent/revocation atomicity, tenant RLS, concurrency and uncertainty contracts.
Existing skip rejection and CI required aggregation apply to the new file.

AI-56 PostgreSQL CI also runs test_runner_kubernetes_cleanup.py against a real
disposable kind cluster named ai56-cleanup. kind v0.31.0 is verified by its pinned
SHA-256; the Kubernetes 1.35 node image uses the release-published immutable digest.
RUNNER_TEST_REQUIRE_KUBERNETES=1, explicit temporary kubeconfig and disposable
cluster acknowledgement fail closed. Test Jobs are suspended and run no agent
image. Existing no-skip/JUnit aggregation covers these cases. Always-run teardown
deletes only the named CI cluster. No production kubeconfig or provider credentials
are used, and this API acceptance does not certify Kata/Cilium isolation.

The core backend suite runs AI-81 shared workspace definition tests and HTTP authoring regressions using the real FastAPI router and SQLite revision history.

Backend core CI runs the shared-workspace real Git, SQLite, POSIX run lock, revision-bound approval and reconciliation admission suites alongside authoring. It requires no live provider or Docker socket.

The required Hosted Claude SDK and CLI job builds the existing hosted Dockerfile from a digest-pinned Python image and runs the production bundled CLI version check with networking disabled. It mounts `worker.py` and its `session_wire.py` dependency read-only under `/app`, matching the production worker import layout. It uses no deployment or provider credentials and publishes no image.

Security CI selects test_memory_source_access.py for AI-58 declared task-source
memory access using real isolated SQLite/FastAPI, EventBus and EventScope. Membership
revocation, source boundaries, historical event visibility and unscoped runtime
omission are covered without live models, workers or provider actions.
The security suite includes test_dependabot_review_policy.py for exact provider identity and retained review and CI blockers.

The required PostgreSQL job selects test_artifact_postgres.py for real local blob/manifest/promotion contracts, including controlled child-process crashes and concurrent CAS. Service remains postgres:17 with the restricted disposable role, --noconftest and no-skips gate. No live provider credentials or production migration.

The same job selects test_artifact_access.py for source/audience/lineage/quarantine cases against real temporary PostgreSQL schemas/files. Selection is source configuration only; this change was not executed under the user's source-review-only instruction.

The job also selects test_agent_migration.py for v3 source-preserving agent/task import and both replay-hold types using real temporary PostgreSQL/SQLite. No execution evidence is claimed for this source-only change.

The same required PostgreSQL job selects test_operational_migration.py for v4 scoped operational history, budget preservation and three replay-hold layers. Source selection only: no CI/local execution, new credentials or live services are authorized by this change.

The job selects test_postgres_current_authority.py for concrete personal current-role/resource/policy adapters on real temporary PostgreSQL/SQLite, including actual lock-wait source cases. Configured only; no local/CI execution is claimed.

The same PostgreSQL selection includes test_sqlite_cutover_fence.py and test_postgres_cutover_decisions.py, using real single-tenant SQLite and disposable target schemas for freeze/abort/thaw contracts. No source DB freeze, target initialization or test execution was performed for this change.
## File-context security regression coverage
The security suite additionally selects tests/test_context_file_versions.py for real SQLite/files/supervisor/EventBus version admission, symlink/FIFO/link-swap rejection and current index hydration. Existing security and PostgreSQL suites remain selected unchanged; no local verification was performed.

## Runner Cilium network verification

`runner-cilium.yml` runs the isolated dual-stack packet contract for Runner
sandbox and network admission changes. The job creates and removes its own
loopback kind cluster with the default CNI disabled, installs the pinned Cilium
release and runs `tests/runner_cilium_acceptance.py`.

The runtime shard includes test_workflow_interruption.py for offline signed
retirement and competing SQLite writers. It needs no deployment key or cluster.
