# AGENTS.md - Root AI Agents Platform Architecture & Directory Index

AI-73 and AI-64 reserve WORKLOAD_STREAM_RESERVED once per attempt under the PostgreSQL owner lock. Duplicate attachments close without revoking the active stream. See [custom engines](docs/custom-engine.md) and [pilot admission](docs/runner-pilot-admission.md).

AI-63 adds opt-in GitLab draft publication and journal-backed required outcomes. See [publication recovery](docs/workspace-publication-recovery.md) for the credential and reconciliation contract.

AI-63 retains bounded Git patches in the AI-52 archive. AI-62 supports opt-in verified GitLab blob reuse. AI-64 and AI-73 controllers require an attested relay and independent monitor. Live installation acceptance is outstanding.

AI-64 private output transfer requires explicit publication and selection. Current producer authority, signed output, retention and quarantine are checked on consumption.

AI-64 now includes a one-shot guest and private mTLS broker with release-gated settlement.

[AI-64 pilot admission](docs/runner-pilot-admission.md)
PostgreSQL DAG approvals now gate private queue admission on exact reviewed evidence and current voter authority.

The pilot
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

[AI-69 recovery and support](docs/installation-recovery-and-support.md)
covers scoped diagnostics, restored installation epochs and Runner admission holds.

[AI-52 installation authority](docs/architecture/postgres-installation-authority.md)
requires a separately activated v5 epoch and a restricted PostgreSQL role.
Unmapped populated SQLite journals block activation. PostgreSQL mode currently
exposes scoped identity, inventory and support routes and does not run legacy workers.

[Closed network controls](docs/closed-network.md) pin broker TLS, database
and identity routes and require signed flow observations. The
[OIDC installation procedure](docs/installation-oidc.md) covers audited
bootstrap, profile rotation, revocation and temporary recovery.

[AI-61 installation OIDC](docs/installation-oidc.md) uses an operator-activated
profile, one-time browser state and server-owned account bindings. The SQLite
bootstrap and 15-minute recovery path require an authorized local operator.
Disposable PostgreSQL identity tests passed. Live IdP qualification remains open.

[AI-73 custom engines](docs/custom-engine.md) use tenant-scoped offline
OCI enrollment and bounded agents.events.v1 output. The isolated example and
supervisor require installation-specific Runner wiring and live qualification.

[Publication recovery](docs/workspace-publication-recovery.md) documents the
SQLite workspace_effects journal, scoped reconciliation and late draft outcomes.
The [AI-54 benchmark](docs/internal-model-benchmark.md) defines signed pilot.v2
observations. Passing local fixtures cannot qualify a model.

[Closed engine and private MCP decisions](docs/architecture/closed-engine-and-mcp-decisions.md)
cover AI-70–72 and AI-77. PLATFORM_CONNECTIVITY=air_gapped prevents external
engine admission. Private HTTPS MCP requires a pinned installation and tenant
identity. Isolated TLS checks do not establish customer network acceptance.

AI-66/67/74/75 pilot packaging uses `deploy/preflight.py`, the Helm chart
and `python -m deploy.airgap.release`. The [operator runbook](docs/enterprise-pilot-runbook.md)
specifies the independent trust policy, installation inventory and signed
measurement gates. Offline fixture results do not authorize live cutover.

The repository root now directly hosts all platform packages (`backend/`, `storage/`,
`workflows/`, `regression/`, `integrations/`, `runtime/`, `dashboard/`, `tests/`, etc.)
with the legacy `poc/` wrapper directory removed.

Enterprise governance extensions include:
- **Remote MCP SSRF & Schema Drift (`AI-76`)**: `integrations/mcp_ssrf_guard.py`,
  `storage/mcp_tool_approvals.py`, `backend/api/mcp_tool_approvals_api.py`, and
  `dashboard/src/pages/McpToolApprovalsDrawer.tsx`.
- **Persistent Agent Domains & Environments UX (`AI-57`, `AI-68`)**: `storage/agent_domains.py`
  (single-writer fencing + atomic CAS `promote()`), `backend/api/agent_environments.py`,
  and `dashboard/src/pages/AgentEnvironmentsPage.tsx` (`/environments`).
- **Attempt Capability Tokens (`AI-59`)**: `backend/security/attempt_capabilities.py`
  (short-lived HMAC-signed attempt-scoped tokens with immediate revocation).
- **Automated Retrospectives (`O1`)**: `storage/retrospectives.py`, `workflows/retrospective_engine.py`,
  `backend/api/retrospectives_api.py` (`/api/v1/retrospectives`), `backend/scheduler/retrospective_worker.py`,
  and `dashboard/src/pages/RetrospectivesPage.tsx` (`/retrospectives`) — redacted, deduplicated,
  manager-approved proposals only (no auto-apply).
- **Jira/Linear Ticketing & Cross-Workflow Orchestrations (`O2`)**: `integrations/ticketing_connectors.py`,
  `storage/orchestrations.py`, `workflows/orchestration_coordinator.py`, `backend/api/orchestrations_api.py`
  (`/api/v1/orchestrations`), `backend/api/ticketing_ingress_api.py` (`/api/v1/ticketing-ingress`),
  and `dashboard/src/pages/OrchestrationsPage.tsx` (`/orchestrations`).
- **Enterprise Cloud Providers & Coding Harnesses (`O3`)**: `runtime/providers/bedrock_adapter.py`,
  `runtime/providers/azure_openai_adapter.py`, `runtime/direct_config.py`, and
  `runtime/coding_harnesses/` (`contract.py`, `codex_harness.py`, `cursor_harness.py`).
- **Developer CLI (`O4`)**: `cli/` (`agents-platform` entrypoint in `pyproject.toml`) for
  Workflow-as-Code `init`, `validate`, `sync`, and `run`.
- **Enterprise Deployment Readiness (`O5` — `AI-61`, `AI-66`, `AI-67`)**: `backend/security/oidc_sso.py`,
  `backend/api/oidc_sso_api.py` (`/api/v1/oidc-sso`), `deploy/helm/ai-agents-platform/`,
  `deploy/airgap/build_airgap_bundle.py`, `deploy/airgap/verify_airgap_bundle.py`, and
  `docs/enterprise-deployment-guide.md`.

Organizations support 3-tier hierarchical budgets (`DEPARTMENT` → `GROUP` → `TEAM`)
via `departments.unit_type` and `parent_department_id`, enforcing `SUM(child_budgets) <= parent_budget`
atomically and rolling up spend and reservations across the ancestor chain in
`storage/departments.py` and `storage/hosted_budget.py`, surfaced in the
expandable tree view in `dashboard/src/components/org/DepartmentsBudgetTab.tsx`.

The **AI Regression Platform** (`regression/`, `storage/regression_*.py`,
`backend/api/regression*.py`, `backend/scheduler/regression_dispatch.py`,
`dashboard/src/pages/RegressionHub.tsx`) provides versioned suites, environments,
golden AI datasets and impact mappings with CAS and immutability triggers, idempotent
run admission and strict lifecycle state machines (`QUEUED` → `COMPLETED` / `RECOVERY_REQUIRED`),
bounded fail-closed adapters (`json`, `junit`, `api`, `playwright`, `visual`, `database`,
`performance`, `security`, `ai_benchmark`), redacted/quarantinable artifacts, baseline
comparisons, deterministic quality gates with non-destructive waivers, impact-based
selection with full-suite fallback, `pass@k` AI benchmarking, bounded 6-role agentic
triage (Draft PR only; independent manager approval for test/gate edits), CI webhook
deduplication, and PostgreSQL v5 RLS port parity. See
[Regression domain](regression/AGENTS.md),
[Regression ADR](docs/architecture/adr-regression-platform.md), and
[Regression runbook](docs/regression-operations-runbook.md).

Operators can inspect held workflow resource locks, queued webhooks, cleanup
blockers and unknown billing holds through scoped REST and Dashboard views,
retire settled terminal locks atomically, and reconcile stuck interrupted owners
with host-trusted Ed25519 monitor receipts. External startup backend selection
(`storage.backend_selection`), opt-in live PostgreSQL v5 domain ports
(`storage.postgres_live_ports`), and opt-in `sandbox_runner` profile admission
(`workflows.runner_admission`) enforce fail-closed authority and pinned machine
profiles without host fallback.

Deterministic repository scripts use a fresh read-only SQLite authorization
transaction for each periodic scope check, including the exact active task and
workflow revision. See [storage](storage/AGENTS.md).

Slack Socket Mode and Telegram polling share the portable nonblocking
database-local file lease. See [backend contracts](backend/AGENTS.md).

Workflow task completion waits for actual worker exit and finalization. Resource
owners retain confirmed outer cleanup and exact task cleanup observations so a
terminal owner can be retired after a restart once every owned task settles.
Maker-checker reviews and delegated child completion remain inside the active
workflow's lifecycle and budget. See [workflows](workflows/AGENTS.md),
[runtime](runtime/AGENTS.md) and [storage](storage/AGENTS.md).

Trusted departmental Direct API task workers reserve each model HTTP attempt
in the shared durable model-request ledger before dispatch. Current task and
workflow ownership, concurrent reservations and uncertain charges are checked
against the same SQLite transaction. See [runtime](runtime/AGENTS.md)
and [storage](storage/AGENTS.md).

Budget reservation and checks now calculate spend on their own SQLite
snapshot. The v5 archive offers an exact period and manager-scoped budget
projection using the same unbooked charge calculation. See
[storage contracts](storage/AGENTS.md).

The v5 archive exposes current-personal-authority schedule and execution
evidence, plus individual redacted tool-output pages tied to the exact
execution, step, task and observed call. The existing SQLite API shares its
page projection. [History read contracts](docs/architecture/ai-52-workflow-history-migration.md).

The opt-in `workflow-history` v5 migration captures 77 tables, including
Cron, resource/webhook ownership, interactive sessions, PR impact, evaluation
and retained tool-output bytes. Every new record receives an archive-only
hold. A version-2 source freeze binds the expanded trigger inventory and a
v5-specific PostgreSQL stage/abort decision. See the
[workflow history migration](docs/architecture/ai-52-workflow-history-migration.md).

New workflow resource claims carry a bounded pre-dispatch authority. The
engine consumes it before allocating a sandbox. Only expired, unconsumed
claims with no recorded work can be retired automatically. Existing and
activated locks retain the confirmed-cleanup release boundary.

Resource-enabled manual, Cron and channel executions commit RUNNING and
resource ownership together, with current scope and lease checks before
allocation. See [workflow contracts](workflows/AGENTS.md).

Workflow owner terminal settlement records confirmed cleanup and eligible
resource-lock removal atomically with the execution status. See
[storage contracts](storage/AGENTS.md) and [workflow controls](workflows/AGENTS.md).

Ordinary workflow runs use a cleanup tracking directory and their existing
step-specific runtime isolation without starting a separate idle workflow
container. See [workflow execution](workflows/AGENTS.md).

An explicitly configured SQLite source after cutover requires a current durable
PostgreSQL ABORTED decision, exact local THAWED receipt and no other STAGED
decision for the organization. The application holds shared target authority
through each local connection. Missing or replaced sources fail closed even
after restart. See [source authority](docs/architecture/ai-52-source-freeze-cutover.md).

The [P0–P3 acceptance record](docs/platform-upgrade-acceptance.md) maps original
upgrade requirements to implemented contracts, isolated evidence and remaining
live provider and installation gates.

SQLite application connections and schema initialization now consult the
single-source cutover control. An observed frozen or missing authority
source cannot be reopened or self-healed by that process.
See [the source freeze contract](docs/architecture/ai-52-source-freeze-cutover.md).

Workflow Logs can page through saved, redacted Direct API tool output. A checkpoint
publishes availability after the bounded SQLite write, and every page request
uses the exact authorized execution, step and call. See [REST API](backend/api/AGENTS.md).

Disposable Kata/Cilium CI verifies the full signed Runner lifecycle through
Released for three distinct machine profiles, with actual Pod cgroup limits
and guest input consumption. Installation-specific activation gates are
tracked in [AI-50 delivery status](docs/architecture/ai-50-delivery-status.md).

Task SSE reconnects to the retained SQLite trace with a task-bound cursor and
checks current access throughout delivery. Direct and hosted runtime checkpoints
update only the current running attempt. See the [REST API guide](backend/api/AGENTS.md).

Direct and hosted runs publish scoped activity metadata through the global
event stream. The stream resumes persisted events in SQLite sequence order
and uses EventBus notifications to wake readers. See the [events guide](backend/events/AGENTS.md).

Mini-Chat follows only the task confirmed by the selected conversation.
It shares the runtime timeline and aborts stale readers across scope changes.
See the [chat contracts](backend/chat/AGENTS.md).

Workflow Logs and Mini-Chat render assistant prose and previews with a shared
Markdown view with bounded syntax highlighting of labeled code fences. Its
links, images and HTML follow the
[dashboard rendering contract](dashboard/src/components/AGENTS.md).

The shared timeline groups each tool invocation by ID and shows bounded
trace details, outcome and diffs together. It displays the recorded duration
of completed visible reasoning streams. Global and paged activity stay
metadata-only. See the [runtime guide](runtime/AGENTS.md).

Workflows can opt into tool-free model evaluation of selected completed step
outputs. Scores pin the actual run revision and compare by rubric and judge.
Managers can opt into deterministic background sampling against the department budget.
[Evaluation contract](docs/workflow-online-evaluation.md)

Workflows exposes a scoped PR Impact tab built from server-owned publication
receipts and signed GitHub App lifecycle and inline-review observations.
Operators can reconcile missing observations and find or verify an exact
revert against the governed target branch.
The scheduler also retries eligible publications using their original personal
initiator and current policy.
[Impact contract](docs/workflow-impact.md)

The opt-in Runner can fetch signed engine, termination and release evidence from
an independent mTLS monitor. It verifies the challenge-bound reply and sends
the underlying observation through the current journal and cluster gates.
[Monitor contract](docs/architecture/ai-56-runner-lifecycle.md#private-lifecycle-monitor)

The opt-in Runner gates protection-resource removal on independent termination
evidence after Start. Release also requires settled cleanup, authenticated live
resource absence and signed infrastructure-removal evidence.
[Release contract](docs/architecture/ai-56-runner-lifecycle.md#verified-termination-and-release)

The opt-in Runner can submit one Job from Ready and retains its validated UID.
Running requires a separately signed engine-start observation, the exact live
container and current input authorization. [Start contract](docs/architecture/ai-56-runner-lifecycle.md#starting-the-job-and-recording-running)

The opt-in Runner records pre-Job Ready only after approved installation
evidence, current cluster ownership and fresh recipient read-back agree.
Start intent and Job dispatch recheck the receipt and current source access.
[Ready contract](docs/architecture/ai-56-runner-lifecycle.md#verified-preparation-and-ready)

The inactive Runner now has a workload input broker for a separately
attested Pod under the exact current Start operation. It opens the signed
encrypted capsule under current policy. [Workload input](docs/architecture/ai-57-input-assembly.md#workload-input-consumption)

The inactive Runner delivers prepared opaque input through an explicitly
authenticated private recipient. A signed encrypted-storage read-back settles
the durable send while the attempt stays Preparing.
[Delivery contract](docs/architecture/ai-57-input-assembly.md#private-recipient-delivery)

The inactive Runner now verifies opaque planned input through encrypted
disposable host staging and current PostgreSQL source authority.
[Runner input preparation](docs/architecture/ai-57-input-assembly.md#disposable-host-preparation)

The inactive Runner can resolve operator-owned Standard, Large and X-Large
profiles and observe its exact Kubernetes prerequisites in Preparing.
[Runner lifecycle](docs/architecture/ai-56-runner-lifecycle.md#observing-preparation)

Personal Claude Hosted tasks use immutable authenticated admission and an
opt-in encrypted native session checkpoint. See [Claude Hosted](docs/claude-hosted.md#personal-task-sessions).
Workflow `agent.session` also accepts Claude Hosted for verified Slack and
GitHub replies. [Workflow session contracts](docs/claude-hosted.md#interactive-workflow-sessions)

Workflow editing can discover authorized GitHub branches. Workflow run and approval
views can open bounded GitHub changes from immutable, server-recorded PR evidence.
See [repository workspaces](docs/repo-workspaces.md#branch-selection-and-in-app-pr-diffs).

`git.clone` prepares independently governed GitHub repositories in parallel.
`script.run` can consume the exact recorded commits in a read-only
multi-repository sandbox. See [repository workspaces](docs/repo-workspaces.md).
GitLab project snapshots can join that source set when explicitly enabled,
using the same bounded tree/blob transport as the Runner reader.
Declared submodule paths resolve through independently authorized source
aliases at the exact gitlinks recorded by their parents.
`script.run` can reuse encrypted, lockfile-scoped installed dependencies
through an owner-private executable dependency tmpfs in its networkless
read-only container. General scratch stays noexec.

Governed GitHub Git and PR operations support repository-scoped installation
tokens from host-managed GitHub App profiles alongside connector PATs. See
[repository credentials](docs/repo-workspaces.md).

Interactive workflows can wait for signed Slack thread replies or GitHub App PR
comments, resume the exact private Direct API task and continue after `/done`.
Enable the worker with `PLATFORM_WORKFLOW_AGENT_SESSIONS=1`. See the
[workflow guide](workflows/AGENTS.md) and [ingress setup](docs/channel-ingress.md).

Department-scoped workflow resource locks fence competing executions. Resource
webhooks use a durable coalescing queue. See [workflow contracts](workflows/AGENTS.md).

Deterministic `script.run` steps run a saved Bash or Python file in the governed
repository sandbox and return validated JSON for later DAG steps. See the
[repository workspace guide](docs/repo-workspaces.md).
Explicit script retries reuse the original commits and image only after a
validated unsuccessful exit and a released workspace receipt.

Workflow DAGs support validated step and edge conditions with persisted `SKIPPED`
decisions and approval continuation. See the [workflow guide](workflows/AGENTS.md).

Deployment-managed MCP profiles bind exact read recipes to organizations and
connectors with stdio, Streamable HTTPS or HTTPS/SSE transport. See the
[integration contracts](integrations/AGENTS.md).

Direct API and opt-in hosted Claude connector steps use the same scoped connector
executor. Hosted connector reads use a private in-process MCP proxy and an empty
read-only workspace. See the [hosted runtime guide](runtime/claude_hosted/AGENTS.md).

UTC workflow Cron binds an active department workflow revision to a signed-in
manager and durably reserves each occurrence before RabbitMQ delivery. See
[scheduler contracts](backend/scheduler/AGENTS.md) for activation and replay.

Workflow Logs watches the selected execution through a scoped SSE activity cursor.
It refreshes the detail view when persisted lifecycle, event count or usage changes.
Direct API tool activity records paired start and finish observations in the
existing task event store, with scoped step history beyond the recent diagnostics
window. See [the runtime contract](runtime/AGENTS.md).
Direct API file edits can attach bounded unified diffs. Direct Anthropic
repository sandbox runs can display redacted text while the model responds.
Workflow Logs can show the dependency graph of the captured run revision.
The opt-in Hosted broker can forward provisional model SSE and withholds the
terminal frame until usage settlement. See [Hosted runtime](runtime/claude_hosted/AGENTS.md).
Unthreaded Direct Anthropic streams by default with an explicit JSON opt-out.
Direct Chat Completions supports opt-in streaming.
Workflow operators can cancel before admission, request a stop for an eligible
active run, or rerun a finished manual execution with its stored input.
Explicit runtime cancellation marks the attempt before process termination and
survives concurrent provider EOF during task finalization.
See [execution controls](backend/api/AGENTS.md).
See [the REST API contract](backend/api/AGENTS.md) and [the dashboard behavior](dashboard/src/pages/AGENTS.md).

Chat task creation/reuse/waiting resume and session link/activation now enforce the
fresh authenticated principal against immutable task/workflow lineage. Unknown legacy
model/transcript state cannot be promoted; only the selected conversation's question
can be answered. See [chat contracts](backend/chat/AGENTS.md) and runtime context.

Standalone task HTTP admission captures immutable server-owned task_read_contexts
before queue/runtime dispatch. Current personal project reads reuse that binding
across checkpoints and delegated lineage; conflicting origins fail closed. The v4
operational inventory preserves the metadata as archive-only held records (62 tables,
new schema signature). See [runtime context](docs/runtime-project-context.md).
No local database, runtime, test, build or provider execution was performed.

Runtime project context binds personal workflow reads to server-persisted initiators,
current department/source access and content references before auto-resolution.
Unbound reads retain only source-free memory sharing; they do not retrieve private
task results or local docs. See [runtime context contracts](docs/runtime-project-context.md).

## Portable repository content
Committed source, examples and documentation use generic identities and relative
links. Never embed a developer name, home directory or personal repository as an
execution default. Historical evidence retains roles, dates, PR/run IDs and outcomes.
Local Git discovery requires explicit server PLATFORM_LOCAL_GIT_ROOT.

AI-59 hosted broker accounting rejects malformed or contradictory streaming usage;
unknown dispatched charges retain durable reservations. See hosted runtime guide.
No general attempt-capability broker, Vault integration or live inference is added.
Workflow AI authoring opens at `/workflows/create-with-ai` from the top menu or
the Workflows hub. The page preserves URL-based job recovery and explicit
inactive creation. See [the dashboard guide](dashboard/AGENTS.md).

Inactive PostgreSQL policy capture now plugs into governance.store.capture on
the same cursor with tenant, strict JSON and parent-row insertion fencing. This
does not activate the runtime evaluator or register GitLab capabilities; the
existing SQLite path and policy algebra are preserved. Source review only.

Inactive AI-62 [private source copy](docs/architecture/ai-62-source-copy.md)
prepares independent fd-anchored files and verifies contents/inodes/current
authority. No Job mount, engine launch, read-only isolation or lifecycle success
is implied by host file modes. Source contracts only, not executed.

AI-62 Runner [opaque snapshots](docs/architecture/ai-62-gitlab-snapshot.md)
read pinned GitLab trees/raw blobs with integrity/size/pagination checks and no
links/submodules/LFS or unsafe paths. No checkout, cache, mount or activation.

AI-62 Runner [GitLab metadata/ref reader](docs/architecture/ai-62-gitlab-read.md)
binds exact numeric project/plan/connector and explicit HTTPS CA, with repeated
authority checks and pinned commit projection. No checkout/cache/write, tool
registration or runtime activation. Existing GitHub paths remain separate.

Inactive AI-57/58/65 [input assembly](docs/architecture/ai-57-input-assembly.md)
now verifies canonical opaque bytes against plan.input_sha256 and exact bound
base/source inventory with current access/quarantine checks. No restore/upload,
Job profile expansion, Ready transition or runtime activation is supplied.

AI-57/58 inactive artifact read_base now supplies only an immutable plan's exact
promoted base after bound-parent/current-source/lineage/quarantine checks.
read_current is head inspection, not execution input. No home/config restore,
input-staging/Ready assertion or runtime activation. See storage guide.

Inactive runner.provisioning now composes one prerequisite create with durable
authority and atomic success/failure receipts. It validates acknowledged-prefix
effect provenance, never creates Job or advances Ready, and has no startup/
workflow registration or retry loop. Real infrastructure gates remain open.

Inactive cluster receipt failure settlement now atomically records effect
FAILED/UNKNOWN, retains ambiguous late UIDs and revokes/fences the attempt.
Committed NOT_DISPATCHED cannot reset an intent. No cleanup/lifecycle success,
active controller or runtime verification is implied.

Inactive storage.runner_cluster_receipts adds atomic host-validated create UID
and effect acknowledgement after original dispatch identity checks. Late results
retain attempt revocation/UNKNOWN fences. No lifecycle success or active wiring.

Inactive create-dispatch authority now reuses the PostgreSQL effect journal:
storage.runner_cluster_dispatch commits IN_FLIGHT before HTTP permission after
current ownership/operation/policy and ordered resource checks. No runtime wiring,
automatic result handling or lifecycle success; cluster-side fencing is required.

AI-52/55 adds opt-in source-freeze and staged/aborted cutover code for a single-organization installation, with SQLite DML guards, exact source/target receipt verification and durable target abort before thaw. [Source freeze/cutover](docs/architecture/ai-52-source-freeze-cutover.md) documents contracts and the still-open live-backend/backup/recovery gates; [storage](storage/AGENTS.md) owns implementation. No source database was frozen, startup changed, test run or activation authorized.

AI-52/55 now includes opt-in same-cursor current PostgreSQL personal identity/resource validators, shared policy-edit validation and authorized configuration operations. [Current PostgreSQL authority](docs/architecture/ai-52-current-postgres-authority.md) documents APIs/locks and remaining live execution/artifact/cutover gates. [Storage](storage/AGENTS.md) owns the adapters; no active backend or schema is switched, and source-only verification remains in force.

AI-52/55's separate opt-in `operational-history` v4 profile includes 62 source tables, preserving channel/identity/budget/session/schedule/memory/collaboration and scoped event/audit evidence with three replay-hold layers. [Operational migration](docs/architecture/ai-52-operational-migration.md) defines exact contracts, exclusions and remaining live-policy/cutover/restore gates; [storage](storage/AGENTS.md) owns the implementation. CLI preview/import and all runtime verification remain unexecuted under the source-review-only instruction.

AI-52/55's opt-in `agent-history` migration profile now includes explicit agent/project/skill/connector-permission/task/tool-call/catalog-ownership evidence in one 37-table source snapshot, with task and workflow replay holds. Source contracts: [agent/task migration](docs/architecture/ai-52-agent-task-migration.md), owned by [storage](storage/AGENTS.md). No active database cutover, runtime wiring or verification; v1/v2 profiles remain separate and unchanged. CLI changes are documented in the same guide.

AI-58/65 adds inactive artifact input lineage, creator-private defaults, intersected audiences, per-consumption current-source authorization and sticky transitive quarantine. Contracts and remaining policy/input-broker/operational gates: [artifact access](docs/architecture/ai-58-artifact-access.md), owned by [storage](storage/AGENTS.md). No API/runtime/startup wiring or executable restore. Tests/build/typecheck/runtime verification were explicitly declined on 2026-11-27; configured CI selection is not execution evidence.
AI-50's active delivery goal, local infrastructure inventory and remaining gates are recorded in [delivery status](docs/architecture/ai-50-delivery-status.md).

AI-56 inactive Runner source foundation: [module guide](runner/AGENTS.md),
[lifecycle contract](docs/architecture/ai-56-runner-lifecycle.md). Strict immutable
plans, opt-in SQLite claims and read-only Kubernetes ownership inspection are not
registered with startup/workflow execution. An explicit opt-in cleanup transport
is documented below. Verified Ready/Running/Released transitions remain open.
registered with startup/workflow execution. An inactive explicit-CA HTTPS mutation
transport now has [source contracts](docs/architecture/ai-56-kubernetes-transport.md).
No journal controller or verified Ready/Running/Released transitions are wired;
cluster admission/fencing and prerequisite gates remain open.
Transport failure classification retains UNKNOWN for timeout/throttling and
unrecognized/malformed 4xx reasons; definite REJECTED requires an exact reviewed
status/reason pair. No automatic retry, operation replay or runtime evidence.

AI-55/56 now includes opt-in PostgreSQL UID-bound cleanup intents in
storage/runner_postgres_cleanup.py. Stop/Delete reservation atomically revokes
execution, preserves creation receipts and fences unknown cleanup dispatches.
The [operation-intent contract](docs/architecture/ai-55-postgres-operation-intents.md)
defines transport acknowledgements and the remaining cluster-termination gates.

AI-56 Kubernetes Stop/Delete cleanup now has explicit TLS/UID-bound transport in
runner/kubernetes_api.py and runner/kubernetes_cleanup.py. Current authorization,
namespace/target identity and recovery fencing precede mutation; protection-resource
removal after a possible Start requires independent termination evidence. Real
disposable Kubernetes API/PostgreSQL CI is separate from production isolation and
activation. See the [Runner guide](runner/AGENTS.md).

AI-53 sandbox security planning and initial offline profile/manifest contracts are
documented in [sandbox isolation](docs/architecture/ai-53-sandbox-isolation.md) and
owned by [governance](governance/AGENTS.md). No Kubernetes Runner/admission path
is activated. AI-51 pilot decisions are recorded in docs/architecture/ai-51-pilot-decision.md; real cluster acceptance remains outstanding.
No runtime verification was performed.

[AI-45 workflow operations](docs/operations-runbook.md) and [credential and state recovery](docs/disaster-recovery.md) cover ingress incidents, stalled approvals, unknown PR outcomes and credential rotation.

[AI-37–39 interactive channel approval design](docs/interactive-channel-approvals.md) specifies provider boundaries, decision fencing, expiry and original-message updates.

[AI-31–33 channel trigger policy](docs/channel-trigger-policy.md) defines workflow rules, verified sender and fixed principal checks, and the untrusted input boundary.

[AI-34–36 DAG approvals](docs/dag-approvals.md) defines dashboard decisions, checkpoint continuation, quorum and recovery.

[AI-27 identity proof and recovery](docs/identity-proof-runbook.md) documents challenge and confirmation, approver identity boundaries, and response to compromised credentials.

[AI-28 and AI-29 channel ingress](docs/channel-ingress.md) documents verified provider intake, durable event staging and the MCP webhook diagnostics view.

[AI-30 webhook operations](docs/webhook-ingress.md) covers deployment topology, provider verification, receipt semantics and incident recovery.

[AI-22 channel registry](docs/channel-bindings.md) adds tenant-scoped Telegram/Slack configuration, independent use flags, and audited administrator changes. Verified ingress, identity and runtime use remain separate stages.

## 1. Platform Identity & Architectural Mission
AI-51's [pilot decision packet](docs/architecture/ai-51-pilot-decision.md) records
the accepted reference profile, information routes, operating responsibilities and
numeric acceptance targets. the product owner approved them and independent architecture
source review was recorded on 2026-11-20;
no runtime/deployment acceptance or active defaults are implied.
The **AI Agents Platform** is an enterprise multi-tenant autonomous agent orchestration and governance platform. It blends agent hierarchy management, visual DAG workflow execution, real-time collaboration war rooms, scheduled background cron execution, and a virtual pixel office with enterprise multi-tenancy, per-department monthly spending limits, and tool-level Model Context Protocol (MCP) governance.

---

## 2. Platform Architecture Overview

```
                                  [ Enterprise Organization ]
                                               │
               ┌───────────────────────────────┴───────────────────────────────┐
               ▼                                                               ▼
    [ Department A (Budget Cap) ]                                   [ Department B (Budget Cap) ]
               │                                                               │
    ┌──────────┴──────────┐                                         ┌──────────┴──────────┐
    ▼                     ▼                                         ▼                     ▼
[ Members / Roles ] [ Autonomous Agents ]                       [ Members / Roles ] [ Autonomous Agents ]
(ORG_ADMIN,          (Hierarchies,                               (ORG_ADMIN,          (Hierarchies,
 MANAGER,             Dedicated `wf-agent-{id}`)                  MANAGER,             Dedicated `wf-agent-{id}`)
 OPERATOR, MEMBER)                                                OPERATOR, MEMBER)
    │                     │                                         │                     │
    └──────────┬──────────┘                                         └──────────┬──────────┘
               │                                                               │
               ▼                                                               ▼
    [ Department MCP Access ] ──── (Tool-Level Whitelisting) ──── [ MCP Hub & Servers ]
```

### Core Architecture Pillars
1. **Multi-Tenant Enterprise Hierarchy**:
   * **Organizations**: Root tenant domain with separate administrative control, plugin configuration (`plugins_source_mode`, `plugins_local_path`, `plugins_git_repo`), and member directories.
   * **Departments**: Logical operational units with monthly budget limits (`monthly_budget_usd`), alert thresholds (`alert_threshold_pct`), and `HARD_STOP` policy enforcement.
   * **Members & Roles**: Enterprise RBAC hierarchy (`ORG_ADMIN` ➔ `MANAGER` ➔ `OPERATOR` ➔ `MEMBER`) governing system administration, task approval, and workflow execution.
   * **Autonomous Agents**: Org- and department-scoped AI workers organized into reporting chains (`parent_id`, `allowed_child_ids`) with specialized skills and tool access.
2. **Model Context Protocol (MCP) Hub**:
   * Pre-configured connector catalog (`CATALOG_MCP_SERVERS`: GitHub, Trello, Telegram, Slack, PostgreSQL, Brave Search, Filesystem).
   * Live remote repository discovery (`/api/v1/mcp/discover-resources`) via GitHub/GitLab personal access tokens across public and private repositories without disk cloning.
   * Multi-channel destination arrays (`allowed_channels`) for Telegram chats and Slack channels with live verification dispatch (`/api/v1/mcp/test-channel-message`).
   * Department MCP governance (`department_mcp_access`) enforcing granular tool whitelisting and blocking unapproved tool invocations.
3. **Plugins & Skills Hub**:
   * Strict separation between **Local Directory Mode** and **Git Repository Mode**.
   * Optional empty paths support ("Clear Path" / "Clear Repo") that safely return 0 plugins without falling back to unintended system folders.
   * 100% in-memory zero-clone GitHub REST API scanner (`_scan_git_repo_via_api`) that parses remote repository trees and blobs into plugin skill definitions.
4. **Workflows Execution Engine**:
   * Declarative YAML/JSON playbooks with bidirectional format conversion (`/api/v1/workflows/convert-format`).
   * AI-powered natural language playbook generator (`/api/v1/workflows/generate`).
   * Dedicated **Workflows Hub** (`/workflows` under `OPERATIONS` in `AppSidebar`).
   * Automated provisioning of dedicated execution runner agents (`wf-agent-{id}`).
   * RabbitMQ distributed queue dispatching (`platform.workflows.execution`) with SHA-256 payload deduplication, smart caching, and Concurrency group serialization.
   * Topological DAG execution, parallel multi-agent stages, conditional triggers, maker-checker human evaluations, and multi-channel notification bindings.
5. **Modern Dashboard & UI Toolkit**:
   * `OrganizationPage` (`/organization` under `ORGANIZATION & GOVERNANCE` in `AppSidebar`).
   * Reusable `Robotic` component kit (`RoboticHeader`, `RoboticCard`, `RoboticButton`, `RoboticBadge`, etc.).
   * Curated unified `MODEL_CATALOG` across Anthropic, OpenAI, Google Gemini, and Local Ollama.
   * Complete English (`en.ts`) and Hebrew (`he.ts`) internationalization with RTL support.

---

## 3. Master Index of Directory Documentation

* [**Pilot preparation**](pilot_preparation/AGENTS.md): Offline AI-86/89 fixture, inactive workflow packet and NOT_RUN evidence worksheet; no execution or activation.

* [Gemini review configuration](.gemini/AGENTS.md): automatic non-draft PR summaries/reviews; separate Google Cloud activation required.

### Backend & Service Guides
* [**Root Guide**](CLAUDE.md): Platform overview, verification commands, and operational rules.
* [**Root Architecture**](AGENTS.md): Monorepo architectural map, system invariants, and master documentation index.
* [**Backend Core**](backend/AGENTS.md): FastAPI service architecture, lifespan startup, and dependency injection.
* [**Backend Guidelines**](backend/CLAUDE.md): Backend development standards, test requirements, and conventions.
* [**REST API Routers**](backend/api/AGENTS.md): Complete guide to all backend REST API routes, models, and endpoints.
* [**Security & Hardening**](backend/security/AGENTS.md): HS256 JWT, PBKDF2 hashing, RateLimiterMiddleware (2000 req/min), tenant scoping.
* [**Capability Governance**](governance/AGENTS.md): Versioned policies, exact resources, effective catalogs and repeated current/frozen authorization.
* [**Workflows Engine**](workflows/AGENTS.md): WorkflowEngine, WorkflowParser, SandboxManager, DAG execution, and budgets.
* [**Hosted Claude SDK**](runtime/claude_hosted/AGENTS.md): Isolated read-only SDK worker, private credential broker and request budgets.
* [**Runtime Abstraction**](runtime/AGENTS.md): RuntimeAdapter protocol, model tiers, and curated `MODEL_CATALOG`.
* [**Orchestration & Hierarchy**](orchestration/AGENTS.md): Multi-agent task trees, supervisor chain resolution, and department MCP checks.
* [**Agent-to-Agent Messaging**](backend/messages/AGENTS.md): Peer communication, structured message types, and thread tracking.
* [**Multi-Agent Teams**](backend/teams/AGENTS.md): Dynamic agent squads, missions, and deliverable synthesis.
* [**Project Shared Memory**](backend/memory/AGENTS.md): ADRs, conventions, insights, lessons, and dynamic prompt injection.
* [**Interactive Chat**](backend/chat/AGENTS.md): Agent mini-chat drawer, blocker resolution, and streaming output.
* [**Scheduler & Cron**](backend/scheduler/AGENTS.md): Background cron polling loop, croniter forecasting, and scheduled tasks.
* [**Events & Streaming Bus**](backend/events/AGENTS.md): In-memory EventBus pub/sub, SQLite event store, and persistent SSE stream.
* [**Approvals & HITL**](backend/approvals/AGENTS.md): Human-in-the-loop permission requests, supervisor escalation, and dual-channel Telegram/Slack ChatOps callbacks.
* [**Distributed Queues**](backend/queue/AGENTS.md): RabbitMQ AMQP message broker, priority task queues (1-10), durable queues, and dead-letter exchanges (DLX).
* [**Database & Postgres RLS**](backend/db/AGENTS.md): Enterprise PostgreSQL schema with kernel-level Row-Level Security (RLS) tenant isolation.
* [**War Room Deliberation**](backend/war_room/AGENTS.md): Multi-agent deliberation councils, debate rounds, consensus synthesis.

### Frontend & UI Guides
* [**Frontend Core**](dashboard/AGENTS.md): React 19, Vite, Ant Design, TypeScript, pixel canvas integration.
* [**Frontend Guidelines**](dashboard/CLAUDE.md): Build verification, component standards, strict TypeScript typing.
* [**UI Component Library**](dashboard/src/components/AGENTS.md): Standardized `Robotic` UI component kit and layouts.
* [**UI Pages & Routes**](dashboard/src/pages/AGENTS.md): Application route pages (Organization, Workflows, MCP, War Room, Office).
* [**UI Context & State**](dashboard/src/context/AGENTS.md): React context providers (AuthContext, OfficeContext, NotificationContext).
* [**UI Custom Hooks**](dashboard/src/hooks/AGENTS.md): Custom hooks (useOfficeEvents, usePermissions, useLocalStorage).
* [**UI Internationalization**](dashboard/src/i18n/AGENTS.md): English (`en.ts`) and Hebrew (`he.ts`) translations, RTL handling.
* [**Pixel Canvas Engine**](dashboard/src/engine/AGENTS.md): Virtual pixel office canvas, agent sprites, desk coordinates.

---

## 4. Platform Invariant Rules & Guardrails

AI-65 project-memory quarantine adds personal-admin CAS review/restore, atomic
content-free audit and default context/runtime/event exclusion. Legacy rows start
active. Current source policy governs restoration and explicit admin review listing.
See [memory contracts](backend/memory/AGENTS.md) for the single-record boundary
and remaining descendant/snapshot gates.

AI-58 declared task-source project memory is governed through current request
Actor/Resources on list/context/create/delete and live/replayed memory events.
Unscoped runtime memory reads omit task-sourced rows. Existing source-free sharing
is retained. See [memory contracts](backend/memory/AGENTS.md) for supported source
identities and remaining automatic-lineage/runtime gates.

1. **Zero Mocks Invariant**: All automated integration tests run against real SQLite databases and real FastAPI instances.
2. **Provider-Agnostic Intelligence**: Orchestration and APIs depend on the `RuntimeAdapter` protocol and `ModelPolicyResolver` tiers rather than vendor-specific model strings.
3. **Resumable Execution**: Every agent run captures `session_id` allowing seamless continuation via `resume_task` without loss of execution history.
4. **Self-Healing Persistence**: Database connections automatically recreate directories and schema if the database file is removed at runtime (`persistence.py`).
5. **Multi-Tier Clarification**: Ambiguous tasks invoke `ask_supervisor` (Tier 1: Shared Memory ➔ Tier 2: Manager ➔ Tier 3: Human Operator) and never falsely conclude as `COMPLETED`.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> **MANDATORY POLICY FOR ALL DEVELOPERS AND AGENTS**:
> Whenever ANY code, logic, endpoint, database schema, orchestration flow, or UI component/page/state/i18n is created, modified, or deleted, you **MUST** update the corresponding directory's `AGENTS.md` (and `CLAUDE.md` where applicable) within the **SAME task/commit**.
>
> * **No Out-of-Sync Code**: Submitting code modifications without corresponding updates to the relevant `AGENTS.md` files is strictly prohibited.
> * **Precise Technical Contracts**: Document exact routes, request/response models, database columns, enum values, and state transition rules.
> * **Master Directory Registration**: If a new submodule or directory is created with an `AGENTS.md`, immediately register its link in this root table of contents.

## Modular refactor source policy
Owned source files must remain at most 500 physical lines, including comments and blank lines. Split by responsibility and preserve public contracts. Third-party dependencies and generated build outputs are excluded. See [refactor roadmap](docs/refactor-roadmap.md) and [SQLite storage components](storage/AGENTS.md), which owns composed repositories, records, connections and the legacy persistence facade. Runtime verification is not authorized in the current task.

## Refactor implementation index
* [Plugin discovery](plugins/AGENTS.md): HTTP-independent metadata, local and Git adapters.
* [External channel adapters](integrations/AGENTS.md): acknowledged Telegram/Slack delivery, no simulated success.
* [Test source organization](tests/AGENTS.md): existing cases/fixtures split by responsibility; not executed.
* [Implementation and code review ledger](docs/refactor-implementation.md): ownership, source evidence, intentional corrections and unverified runtime requirements.

Demo registration is implemented once in demo_data.py and imported by both explicit demo/setup entry points. No demo registration was executed during this refactor.
## Internal Workflow Playground (2026-10-24)
`POST /api/v1/workflows/{workflow_id}/playground` runs the existing DAG with fresh tool-free model inference. Runs use `PLAYGROUND`, `pg_exec_` execution IDs, `pg_task_` task IDs, and a separate deduplication hash namespace. No channel notifications, automatic reviewer tasks, supervisor escalation, or production completion callbacks run. This is a prompt/data exercise, not a full container security boundary or live integration test. See workflows and runtime guides. Contract tests: `tests/test_workflow_playground.py` use real SQLite and FastAPI; run with `--noconftest` to avoid the shared default-database reset fixture.

`DatabaseManager.update_workflow_execution` accepts `sandbox_path` so pre-created QUEUED execution records capture their workspace when execution starts.

Per-workflow run diagnostics are available at `/workflows/:workflowId/logs?execution=<executionId>`, using scoped execution details and persisted runtime events. The Workflows table exposes a Logs link per workflow.

## Workflow/office execution visibility and catalog caching
Workflow task origin is resolved through workflow_step_runs and task parent/root lineage, without changing shared agent definitions or adding schema columns. Office and Live Flow request office-scoped task/activity snapshots and ignore workflow-tagged SSE events; the global Tasks view still shows all runs. See backend API/events and dashboard guides. Plugins use a bounded session-memory client cache with explicit invalidation and manual refresh; the application shell uses independent navigation/content scrolling.

## Workflow editing and revision history
Existing workflows can be edited in the shared visual/YAML builder and inspected through History. SQLite workflows.revision starts at 1; workflow_revisions stores full configuration snapshots and actor/change metadata. Each effective update appends a revision in the same BEGIN IMMEDIATE transaction; expected_revision provides optimistic concurrency. Existing records receive one Legacy baseline; earlier edits cannot be reconstructed. See backend API and workflow guides. Execution deduplication includes the saved revision so edits cannot reuse outputs from an older definition.

## Shared workflow authoring foundation
The protected `/api/v1/workflow-assistant` service reads current database user/membership/role policy, returns a sanitized organization/department resource catalog, validates strict proposals and stores non-executable drafts separately from workflows. Invalid proposals return structured errors; explicitly opted-in blocked proposals remain authoring records, never active workflows. Draft revisions/idempotency and current-policy revalidation are transactional. Chat generation and internal MCP authoring are implemented; external OAuth/MCP installation, publication and activation remain future work. Details and schema are in the module guide.

## Workflow Assistant model generation
Workflow Assistant phase two adds /workflow-assistant chat and isolated asynchronous model generation; its backend contract is documented in backend/workflow_assistant/AGENTS.md. Configured runtime model/provider routing is reused without agent tasks or Office events; the internal MCP tool inventory is limited to catalog/schema/YAML validation. Draft save remains explicit and versioned; External MCP login/transport and workflow activation remain future work.

## Model-only YAML authoring and internal MCP
The Workflow Assistant now selects model_id/provider_id directly, uses an internal process-bound MCP server (catalog/schema/YAML validation only), and emits inactive native workflow YAML. Historical schema (removed2026-10-31): workflow-authoring.schema.yaml was generated from workflows.authoring_schema.WorkflowDocument. Current authoring is documented in [Workflow chat](docs/workflow-chat.md). Execution agents remain per-step assignments; no planning agent is selected or persisted. The external installable OAuth MCP server remains future work.

The model returns a generation-scoped validation_id for a server-stored YAML candidate instead of regenerating the document after validation; current permissions and candidate integrity are rechecked before presenting/saving.

## Master merge composition (2026-10-29)
The refactor now includes master 523913e. Workflow revision/history, assistant/internal MCP, playground, queue, Office task-origin scoping and plugin cache remain available through extracted modules. backend/queue_lifecycle owns independent broker/worker startup; backend/workflow_wiring injects policy/output and optional human-approval delivery into workflow execution. No tests/build/application were executed during integration.

## Direct HTTP API providers and provider-scoped models (2026-10-31)
Runtime execution now uses Direct HTTP API calls (`runtime.direct_worker` across `direct_nvidia`, `direct_anthropic`, `direct_openai`, and `direct_openrouter`) instead of spawning the `claude` CLI binary. `RuntimeSetupModal` allows configuring API providers, API keys, and per-provider default models, and `GET /api/v1/models` dynamically returns only the models belonging to the configured/enabled provider(s).

## Workflow Assistant full removal (2026-10-31)
All Workflow Assistant modules, routes, and schemas (`backend/workflow_assistant/`, `runtime/authoring.py`, `workflows/authoring_schema.py`, `workflows/workflow-authoring.schema.yaml`, `dashboard/src/pages/WorkflowAssistant.tsx`, `dashboard/src/services/assistantApi.ts`, `dashboard/src/types/assistant.ts`, `assistant.*` i18n keys, `workflow_assistant_*` SQLite tables, and `tests/test_workflow_assistant*.py`) have been completely removed so all workflow creation and AI generation are consolidated in `/workflows`.

## Friendly workflow creation chat (2026-10-31)
The new workflow chat lives inside the Workflows hub (Create with AI), independently of the removed Workflow Assistant. Backend contracts, policy and strict reply models live in backend/api/workflow_chat*.py; model-only transport lives in runtime/workflow_chat.py. The configured model receives only current department-authorized resource IDs (repositories/channels/tools/agents). Human-confirmed creation revalidates the stored preview and provisions an inactive workflow through shared creation logic. See the [REST API guide](backend/api/AGENTS.md) and [chat implementation notes](docs/workflow-chat.md). The removed assistant, internal MCP transport and schema are not restored. Runtime verification remains unauthorized.

Workflow chat recovery uses a private workflowChat query ID to restore stored conversation/results after refresh. Polling HTTP success is distinct from job completion; transient reconnect errors clear on success. See docs/workflow-chat.md.

Manual workflow execution now offers explicit local-server background dispatch alongside RabbitMQ dispatch. The /execute API adds background=false; use_queue=false&background=true creates a real queued record and invokes the same governed workflow engine without a broker. It is process-local, not durable, and supplies no additional MCP tools.

## Governed connector execution (2026-10-31)
Production workflow steps now use server-owned tool scopes for GitHub.com read operations and exact-ID Telegram/Slack sends through Direct API workers. Each actual call intersects its frozen step resources with current tenant/department/agent permissions, user status, budget and run lifetime. Connector-backed workflows (including analysis steps and reviews) have no shell/file/delegation tools; Playground and workflow chat receive no live connectors. Successful audited receipts are required for completion. The known exact legacy preview sentence is removed from production step input without rewriting saved workflow revisions. See [connector execution](docs/connector-execution.md) and integrations/runtime/workflow guides. No tests, live connector/model calls or message sends were executed.

Optional completion delivery is separate from required workflow work: invalid Telegram/Slack targets are blocked and surfaced as notification_error warnings, while authorized data steps can continue. Explicit channel-send steps remain required and fail closed.

Explicit workflow channel delivery uses params.channel_action (send_channel_message, connector_id, channel_id, source_step) and the governed tool executor rather than model-selected calls. Chat proposals expose send_output_of. See workflow/API guides; Playground performs no sends.

AI workflow chat now catalogs current organization plugin skills, validates and preserves ChatStep.skills, and shows selected skills in preview. Workflow execution resolves full skill instructions within the organization source, without global skill-cache fallback. See plugin/API/workflow guides.

Workflow Skills is now a single shared selection inherited by every AI step. Legacy step skills are promoted/deduplicated; deterministic delivery actions do not load skills. AI chat and the visual builder save shared root skills. See workflow/API/dashboard component guides.

Workflow AI chat exposes an explicit planned dedicated-runner option, materialized only during confirmed creation. It does not require an Office agent or reuse other workflow runners. Current department/resource grants still govern all steps; unknown IDs are rejected.

Local API launcher start_api.py passes the repository-root .env to Uvicorn when present and defers application import until after environment loading. JWT_SECRET_KEY remains mandatory outside explicit dev mode; local keys belong only in ignored .env, never source control. No server startup was executed.

## Provider-visible reasoning logs (2026-11-01)
Direct API runs persist reasoning_summary events per completed model response, separate from final answers, with explicit not_returned status. Workflow Logs renders these through StepEventTimeline. Known Claude families request thinking; OpenAI reasoning families use stateless Responses with private continuation replay; compatible provider visible reasoning excludes encrypted fields. See runtime/component guides. No live token streaming or runtime verification performed.


## Explicit workflow/session pricing (2026-11-01)
Direct API calls now emit per-call usage/pricing provenance and run/session cumulative summaries. Private session ledgers survive resume; forks start a new spend ledger. Workflow list/detail exposes cost_summary plus per-step session totals without a schema migration. UI distinguishes confirmed free, estimated, provider-reported and unavailable prices; optional configured reference estimates are separate from charged costs. NVIDIA fixed hosted prototyping endpoints use documented free pricing, not missing-rate zero. Legacy unpriced usage stays unknown. See runtime/API/dashboard guides. No tests/build/startup/provider calls performed.


AI workflow chat now supports governed repository workspaces and explicit required PR outcomes. Current write grants are exposed separately from read-only tools; wildcard grants cannot publish. Declared PR completion requires a backend receipt; connector models return explicit completed/blocked final outcomes. Static pinned-image preflight runs before workflow steps. Existing workflow/grants were not changed or rerun. See runtime/API/integration/workflow guides. No runtime verification performed.


Visual workflow editing now supports governed repository read/write workspaces and required draft-PR outcomes, alongside the AI authoring path. Authorized catalog choices and configuration-only sandbox readiness are shared across step editors; no per-step requests, implicit write grants or execution. Pinned proxy setup is checked during preflight when network access is configured. No tests/build/typecheck/startup/Docker or external actions performed.


Workflow authoring is generic and follows the current user request: changes, deliverables, acceptance criteria, dependencies and requested notifications. No version-bump defaults, release policies or fixed notification sequence are imposed. Execution inspects real files and repository instructions, preserves unrelated work and clarifies material missing requirements. Changes sharing a checkout remain in one workspace step because separate steps use independent clones; dependencies do not transfer uncommitted files. Requested PRs use write workspaces with required PR receipts and remain drafts. Notifications report actual exposed milestones and returned URLs. Workspace repository references stay separate from connector resources. This supersedes the earlier version-bump-specific guidance. No saved workflow/grants were modified and no tests/build/typecheck/startup/model calls were performed.


Channel action configuration now requires exactly one matching step mcp_servers connector and authorized_resources destination/tool (send_message or post_chat_message), in addition to its explicit source dependency. Workflow execution preflight checks every channel action before any steps, preventing a malformed final notification from being discovered only after a PR is published. The saved Core plugin patch PR workflow notify_done scope was repaired with an immutable configuration revision; historical failed execution status/PR receipts were retained and nothing was retried. No tests/build/startup/provider calls or messages were performed. Repository workspaces still use per-step shallow clones cleaned up afterward; a shared Git-object cache is not implemented by this repair.


Repository workspaces now reuse a backend-only persistent Git object cache, scoped by tenant/connector/repository, with current remote-ref refresh and independent per-run object/filesystem copies. Locking, lazy TTL/LRU retention and oversized-entry eviction are owned by integrations/repo_cache.py. Cache provenance is recorded in existing workspace/audit JSON. No schema changes or cached authorization. See integrations/workflow guides. No tests or live operations performed.


Workflow progress notifications are now metadata.channel_binding configuration: COMPLETION_ONLY, START_AND_COMPLETE, EACH_STEP, NONE, with legacy mode compatibility. The engine sends actual lifecycle updates through governed optional delivery, with independent deterministic event audit claims and no model calls or notification DAG stages. Latest core-plugin workflow migrated to one work step plus EACH_STEP binding (revision3); no execution/messages/tests performed. See workflow/integration/API/dashboard guides.

## Organization-owned model credentials (2026-11-03)
Runtime setup, model discovery, normal/Playground task execution and workflow creation chat now use organization-scoped provider settings and AES-GCM encrypted keys. No global/environment/FCC credential fallback is used for organization execution. Rotation/revocation is checked before each worker HTTP request; in-flight calls cannot be recalled. See [credential contracts and migration](docs/organization-provider-credentials.md), storage/runtime/API guides. Existing organizations must re-enter their own keys with PLATFORM_SECRETS_KEY configured. No runtime verification performed.

## Execution backend foundation (2026-11-03)
Workflow settings now separate execution_backend from model/provider: direct_api (existing), claude_code (planned Agent SDK transport), codex_cli and antigravity_cli. Step params.execution_backend overrides workflow settings. Known pending engines are authorable but blocked at whole-DAG preflight and runtime admission with no fallback; UI marks them unavailable. No CLI/SDK runtime has been activated. See [backend contracts and milestones](docs/execution-backends.md). No runtime verification performed.

The local `uv run python start_api.py` launcher passes the absolute repository-root `.env` path to Uvicorn and defers application import until environment loading. This includes JWT_SECRET_KEY; shell environment values retain precedence. Direct Uvicorn invocations must provide their own environment or --env-file. No startup or tests were performed.

## Hosted Claude Agent SDK read-only slice (2026-11-03)
claude_code now has an opt-in source integration for read-only repository analysis. SDK/CLI runs inside a restricted container; a relay and private Unix socket reach the host credential/policy/budget broker. Native Linux/local Docker, pinned SDK image and explicit flag are required. Only Read/Glob/Grep; no shell/writes/PRs/connectors/secrets/resume. Separate durable hosted request reservations are included in budget checks, without claiming atomic reservations for existing Direct API calls. Disabled by default; no runtime verification or environment changes. See [hosting module](runtime/claude_hosted/AGENTS.md) and [deployment/limitations](docs/claude-hosted.md).

## Saved workflow configuration repairs (2026-11-03)
Two inactive saved workflows were repaired by explicit user request with atomic revision/audit entries: skills activity uses its existing workflow-owned runner (revision7); PR-review Telegram resource declares its already-authorized send_message tool (revision4). No permissions expanded, histories rewritten, workflows activated/retried, PRs or messages sent. Docker startup cause remains unresolved pending permitted diagnostics. See docs/workflow-repairs.md.

By later explicit exception, read-only Docker inspection and one disposable cached-image sleep-0 diagnostic container were authorized. The minimal sandbox startup probe passed (exit0); no workflow/model/test/message execution occurred. This does not authorize subsequent runtime verification or establish the old failure cause. See docs/workflow-repairs.md.

## Connector completion schema and format recovery
Governed Direct API connector runs now expose a server-only platform_workflow_finish schema tool, require strict status/output/blocker envelopes and permit one formatting-only model pass with all connector tools removed. Current policy/required successful receipts remain mandatory; blocked/malformed outcomes never become implicit success. Sanitized bounded completion_validation diagnostics are checkpointed and shown in Workflow Logs. No historical run/config changed or retried. See docs/connector-completion.md. No tests/build/model calls executed.

## Repository CI and image publishing
[GitHub automation](.github/AGENTS.md) documents PR checks, gated GHCR image publishing, and metadata-only generic PR labeling. Deployment and branch protection are not configured. CI starts with an isolated contract subset, not the full backend suite. No local runtime verification performed.

## Initial CI failure repair
CI now selects only six contract files present on master. Dashboard Department declares optional department_id (existing API/hydration alias), grouped model filtering narrows value access, and Telegram tag titles use native spans. No checks disabled; no local runtime verification.

CI regression fixtures for event replay and missing MCP grants now supply tenant identity and configured subjects before asserting the intended policy behavior. Production security is unchanged; GitHub checks are the verification environment.

## PR CI synchronization
The organization-credentials/runtime branch incorporates master CI workflows and type/fixture repairs. Documentation-only merge conflicts retain both branch contracts and automation guidance. PR checks require a conflict-free merge. Current labels use metadata-only same-repository pull_request and post-CI workflow_run events; the blocked pull_request_target path is superseded. See the GitHub automation guide for fork and stale-run handling.

## Hardened CI coverage
[GitHub automation](.github/AGENTS.md) defines isolated core/security/runtime test groups, PR container builds, named frontend checks, immutable Action pins, weekly reviewed dependency updates and the CI required aggregate. Publishing requires CI success. Private-repository plan restrictions still prevent enforcing merge protection; no deployment/automatic merge is enabled. GitHub-only verification preserves local runtime restrictions.

## Repository-wide CI hardening
[GitHub automation](.github/AGENTS.md) defines core/security/runtime backend groups, frontend checks, PR-only Docker build checks and CI required aggregation. External Actions are pinned to immutable SHAs and updated via weekly Dependabot PRs. Master selects 11 existing backend contract files; PR #18 adds five further contracts with its implementation. No feature branch implementation is required for master CI. Private-plan merge enforcement remains unavailable.

## Anthropic Message Threads opt-in
Direct Anthropic API sessions support organization-enabled beta create/continue with private transcript-backed recovery and session leases. Default disabled; no SDK/backend routing change, streaming or prompt caching. See docs/anthropic-message-threads.md and runtime/API/UI guides. No tests/build/startup/model calls performed.

## Frontend logic regression suite
[Dashboard logic tests](dashboard/tests/AGENTS.md) documents direct Node22 tests for workflow editing, settings/secret validation, cost display, connector resource projection, shared skills, cache races, partial loading, model labels and office activity/coordinates. The standalone frontend PR contains no organization-runtime implementation. Existing master Actions discover all *.test.mjs files. No external API keys or provider calls.

## Unified repository CI
ci.yml now owns tests, PR/manual build-only validation and gated main/master/v* image publishing; images.yml is removed to avoid running tests twice per master push. One image plan owns the component matrix. Registry write access remains exclusive to the trusted publishing job. Manual runs default to build-only; publishing requires explicit opt-in on a supported ref. PR labels remain a separate privileged metadata-only workflow.

## PR #18 master synchronization (2026-11-05)
Documentation conflicts retain organization-scoped Anthropic Message Threads contracts and master frontend regression/unified-CI guidance. The unified workflow keeps the branch-specific 16-file backend suite and all frontend tests. No feature was activated; local runtime verification remains unperformed.

## Generic Connection Canvas Diagram for Organization Workflows & Skills/Plugins (2026-11-03)
`dashboard/src/components/common/ConnectionCanvas/` (`ConnectionCanvasDiagram.tsx`, `ConnectionCanvasNodeCard.tsx`, `connectionCanvasTypes.ts`) provides a generic, domain-agnostic pan-and-zoom connection canvas with strict text-overflow containment (`ContainedTag`, `wordBreak: 'break-word'`, `WebkitLineClamp`). It powers both the **Workflows Canvas** tab in `OrganizationPage.tsx` / `OrgHierarchyModal.tsx` (`OrgWorkflowsCanvasTab.tsx`) and the **Skills & Plugins Canvas** tab in `SkillsCatalogTabs.tsx` (`PluginsConnectionCanvas.tsx`).

## Generic Connection Canvas & Multi-Stage Plugin Skill Flow (2026-11-03)
`dashboard/src/components/common/ConnectionCanvas/` provides a domain-agnostic connection canvas engine with zero-re-render GPU pan/zoom (`translate3d` + `requestAnimationFrame`), memoized native HTML/CSS node cards (`ConnectionCanvasNodeCard`), per-group expand/collapse, multi-stage horizontal columns (`useStageColumnsLayout`), and interactive upstream/downstream hover highlighting. Mounted in `/organization` (`OrgWorkflowsCanvasTab`) for Organization ➔ Department ➔ Workflow connections and in `/skills` (`PluginsConnectionCanvas` + `pluginsFlowModel.ts` + `plugins/packages.py:_enrich_skill_connections`) under the single **Skills & Plugins Canvas** tab to visualize multi-stage skill pipelines (e.g., `core` plugin routing ➔ discovery/research ➔ PRD/design ➔ architecture/review ➔ implementation ➔ QA/governance gates).


## Evidence-backed plugin skill canvas (2026-11-05)
The plugin canvas separates explicit/conditional instruction handoffs, declared lifecycle
transitions and optional ordinary references, each with source evidence. Strict package
selection clears prior focus and its pending reveals. The source audit of the configured
Git repository and limitations are in [Plugin skill flow audit](docs/plugin-skill-flow-audit.md);
projection/scanner contracts are in the plugin and dashboard component guides. No local
runtime verification performed; no plugin instructions were edited or executed.


## Tenant and role enforcement audit (2026-11-05)
[Access-control audit and role matrix](docs/access-control-audit.md) records the explicit
route inventory, current-database identity/membership checks, selected-department scope,
collection/stream filtering, credential redaction and guarded tenant workspaces. New endpoint
names fail closed until registered in backend/security/route_permissions.py. Organization
admins never acquire platform-wide access. Legacy global queue/native picker/ChatOps approval
operations are restricted as documented. Explicit isolated test data registration is owned
by demo_data.setup_access_lab, delegated to storage/access_lab.py and invoked only by
create_access_lab.py --apply. This authorized data setup does not authorize tests/startup.

The two isolated Access Lab organizations were explicitly registered by user request (marker
10da4d25): Engineering/Finance/Operations and13 role/edge-case accounts each. No existing records,
model keys, live sends or executions were changed/created. See the access-control audit.


## Governed PR review and terminal human approval
New read tools list_open_pull_requests and get_pull_request_review expose bounded PR identity/diffs/checks/reviews with incomplete evidence blocking readiness. AI authors explicit terminal human_approval steps; approvals persist WAITING_APPROVAL and are resolved in Workflow Logs by authenticated managers/admins. Optional server-only SHA-pinned squash merges require explicit merge_pull_request grants (wildcards denied), fresh evidence/current authority, and durable per-PR receipts. Telegram/Slack deliver authenticated links; bot callbacks remain disabled. See docs/workflow-pr-approvals.md. No saved workflows/grants/provider keys changed; no runtime/live actions performed.


## AI-13 generic connector governance baseline (2026-11-06)
[Shared contract and source audit](docs/architecture/connector-governance-contract.md) distinguishes implemented, partial and missing capabilities across identity, action/resource policy, adapters, channels, triggers, approvals and receipts. It is a proposed provider-neutral contract, not new executable APIs/schema. [API audit evidence](docs/architecture/ai-13-api-audit.md) records isolated HTTP verification. By explicit user authorization on November6, local API-only tests against disposable real FastAPI/SQLite are allowed; agent/model/provider execution, server startup and unrelated runtime verification remain restricted. Tests must not touch the working database.


## AI-14 governance UX baseline (P00)
[UX specification and role journeys](docs/design/governance-ux.md) and [static wireframes](docs/design/governance-wireframes.png) map the generic AI-13 contract to proposed department capabilities, channel triggers, workflow preview and human decisions. No production FE changes or new capabilities are introduced; AI-15 records the cross-module architecture decisions.


## AI-15 P00 generic governance decision record
[Governance ADR](docs/architecture/adr-ai-15-generic-connector-governance.md) records the shared engine/trusted-adapter boundary, central current policy, separate channel uses, verified identity/ingress, exact-action human approvals, checkpointed continuation and receipts/reconciliation. This is a planning decision with P01–P11 release gates, not shipped future capability. [AI-14 UX](docs/design/governance-ux.md) is the FE integration contract; [AI-13](docs/architecture/connector-governance-contract.md) remains the source-backed baseline. All three form P00; implementing tickets publish exact new APIs/schema before FE integration.

## AI-16 capability policy backend
[Capability governance](governance/AGENTS.md) owns provider-neutral versioned policy and repeated authorization. [Exact P01 contracts](docs/architecture/capability-policy-v1.md) document additive policy/history tables, protected governance APIs, admin expansion versus restrictive manager edits, frozen/current policy intersections and implementation-only descriptors. AI catalogs and existing tool/workspace/notification/merge adapters share the evaluator. Existing grants/credentials/workflows are not migrated or broadened. Only isolated HTTP/SQLite API verification was performed; no local agents/providers/messages. AI-17 UI and later event/generic approval phases remain separate.

## AI-17 capability policy interface
The /organization route now presents capabilities/resources to all department readers and policy editors according to effective role, reusing AI-16 APIs. Admins can edit organization/department policy; managers append department restrictions only. Protected policy GET adds credential-free resource_options for exact configured resources, never grants. See docs/design/capability-policy-editor.md. Local verification is API-only; UI validation is through GitHub CI, without local startup/browser/provider execution.

## AI-18 P01 documentation and authority instructions
[Policy algebra/role matrix](docs/architecture/p01-policy-algebra.md), [exact API/schema](docs/architecture/p01-governance-api.md) and [configuration/rollout guide](docs/governance-policy-guide.md) consolidate the AI-16/17 implementation. Contributor agents MUST use current DB Actor/Resources plus current/captured policy and existing adapter guards; never authorize from stale JWT roles, model text, channel membership or editor options. Approval never creates a missing grant. Do not widen scope, rewrite frozen context/history or fall back to shell/another connector to satisfy a blocked request. P01 source/CI evidence is not deployment or provider/browser verification. AI-18 changes documentation only; no credentials/grants/workflows, runtime prompts, schema or executable code changed.

## AI-19 governed PR adapter operations
The existing generic policy/descriptor layer now exposes separate GitHub PR metadata/diff/check reads and explicit head-pinned comment/review writes. Aggregate read dependencies intersect policy; no write wildcard or legacy resource-only step acquires new writes. Server-only merge requires version2 evidence, a persisted personal approval claim, strict protected-base enforcement and one-attempt audit receipts. Exact contracts/compatibility and unverified live paths: docs/github-pr-governance.md. No saved grants/credentials/workflows or branch protection changed; API-only local verification, no agents/live providers.

AI-23 adds the Channels tab to Organization. See [the registry and dashboard contract](docs/channel-bindings.md).

AI-24 documents [channel identity and sender policy](docs/channel-identity-policy.md), including the boundary between MCP configuration, registry intent and verified action authority.

[AI-25 external identity linking](docs/external-identities.md) defines the proof and confirmation API, identity lifecycle and diagnostic contracts.

ConduitCross is the product display name. Repository and API identifiers retain their existing contracts.

Department plugin sources resolve within the organization. Custom skill storage enforces organization ownership, and the authenticated dashboard exposes workflow reliability metrics. See the storage, plugin, REST API and dashboard guides.

The Workflows inbox and Execution Logs show pending and historical checkpoint and final approvals.

AI-38 adds Telegram destination setup and previews to the approval step editor. AI-39 documents callback verification and recovery in docs/interactive-channel-approvals.md.

AI-43/44 execution audit projection and recovery limits are documented in docs/workflow-run-audit.md.

## Sequential PR approvals within one execution

Terminal PR merge gates now pin and approve one PR at a time. Each acknowledged merge advances to a fresh GitHub evidence check and a new approval ID in the same execution. Dashboard and Telegram decisions bind to the displayed approval. Earlier receipts remain visible if a later PR is blocked, rejected or expires. See the workflow, storage and API guides. No runtime verification performed.

The [AI-47 browser verification matrix](docs/governed-workflow-browser-verification.md) covers governed workflow authoring, role boundaries, channel linking, and approval journeys.

[AI-48 governed workflow release checklist](docs/governed-workflow-release.md) indexes administrator/operator guides and tracks migration, CI, browser, provider and independent review evidence for AI-12.

[Supplied PR review follow-up](docs/pr-stack-review-followup.md) records verified
local fixes and dispositions for PR49/50/51/57/58. Channel editor state/keys,
scratch memory relation and definite pre-launch cost outcomes are corrected in
local source. Post-launch unknown costs and Runner ambiguity fences stay intact.
No tests or PR updates were performed; local source differs from published heads.

AI-52/55 execution evidence migration is documented in
[archive-only history contract](docs/architecture/ai-52-execution-history-migration.md).
The explicit version2 profile preserves 29 configuration/history tables and adds
per-execution replay-denial holds; no automatic approval/dispatch/resume or source
status changes. Read-only PostgreSQL views require current authorization callbacks.
No runtime verification or database migration performed; active storage is SQLite.

AI-52 configuration migration now has an explicit read-only SQLite preview and
hash-bound transactional PostgreSQL import for 15 configuration tables, plus scoped
workflow revisions and capability-policy operations. See
[configuration migration contracts](docs/architecture/ai-52-configuration-migration.md).
No active database switch or real migration was performed; executions, approvals,
budgets and remaining resources must move before cutover. Source tests are unrun.

AI-52/55 adds opt-in PostgreSQL Runner ownership and logical-effect persistence;
see [Runner contracts](runner/AGENTS.md) and
[storage implementation and migration gates](docs/architecture/ai-52-55-runner-persistence.md).
RunnerPlan is reused from AI-56; no active journal/backend, schema migration or
platform PostgreSQL switch is introduced. Real PostgreSQL test source is unexecuted.

AI-51 deployment declarations and the joint AI-52/55 implementation boundary are
documented in [deployment contract](docs/architecture/ai-51-deployment-contract.md).
Governance owns offline customer_hosted/vendor_hosted_dedicated placement models,
explicit egress and metadata-only management declarations. No active deployment,
PostgreSQL migration, registry or network enforcement is introduced; source-only
contract tests remain unexecuted. Open operational decisions are listed in the ADR.

[AI-45 workflow operations](docs/operations-runbook.md) and [credential and state recovery](docs/disaster-recovery.md) cover ingress incidents, stalled approvals, unknown PR outcomes and credential rotation.

[AI-37–39 interactive channel approval design](docs/interactive-channel-approvals.md) specifies provider boundaries, decision fencing, expiry and original-message updates.

[AI-31–33 channel trigger policy](docs/channel-trigger-policy.md) defines workflow rules, verified sender and fixed principal checks, and the untrusted input boundary.

[AI-34–36 DAG approvals](docs/dag-approvals.md) defines dashboard decisions, checkpoint continuation, quorum and recovery.

[AI-27 identity proof and recovery](docs/identity-proof-runbook.md) documents challenge and confirmation, approver identity boundaries, and response to compromised credentials.

[AI-28 and AI-29 channel ingress](docs/channel-ingress.md) documents verified provider intake, durable event staging and the MCP webhook diagnostics view.

[AI-30 webhook operations](docs/webhook-ingress.md) covers deployment topology, provider verification, receipt semantics and incident recovery.

[AI-22 channel registry](docs/channel-bindings.md) adds tenant-scoped Telegram/Slack configuration, independent use flags, and audited administrator changes. Verified ingress, identity and runtime use remain separate stages.

## 1. Platform Identity & Architectural Mission

## Telegram live-group acceptance evidence (2026-11-21)
[Provider input and isolated engine results](docs/telegram-live-group-acceptance-2026-11-21.md)
complement the 65 direct cases and earlier active-installation Telegram card49 vote.
Actual matching/nonmatching commands produced one completed lab execution with no
model tasks; no production trigger binding, grants or worker was activated.

A later explicitly authorized active-database Telegram trigger test reached one
WAITING_APPROVAL checkpoint and denied self-approval403 with no inference. Its gate
expired during an interruption; audited cleanup restored the connector and disabled
the temporary workflow/user/binding. See the later active-admission evidence section.

## Explicit checkpoint approval policies
[Approval mode contract](docs/explicit-approval-policy.md) defines CONTINUATION
versus default/legacy INDEPENDENT across authoring, frozen decisions, callbacks and
resume. Exact governed GitHub writes require independent approval server-side.
No existing pending policy or active workflow/grant was changed.


## AI-47 component locale boundary
I18nProvider now wraps LocalizedApp so the shared Ant Design ConfigProvider receives the selected EN/HE locale and direction, including table pagination, empty states and confirmation controls. AuthProvider remains inside the same UI boundary; no authentication or permission contract changes.

AI-81–89 adds opt-in GitHub shared workspaces with a run-owned checkout, frozen verification, revision-bound publication and per-step Claude Code or Direct API. See the [pilot and recovery guide](docs/architecture/ai-86-shared-workspace-pilot.md). Default mode is off. Implementation review was source only.

Manual workflow creation opens a step-first editor in the Workflows hub. New definitions request inactive creation explicitly. See the dashboard and REST API guides.

## AI-52/55 artifact promotion foundation
Backend-only immutable local blobs, tenant-scoped manifests and fenced environment-head CAS reuse the PostgreSQL Runner ownership journal. Current-policy callback is mandatory; no active workflow/runner wiring or restoration. Contract and remaining gates: [artifact promotion](docs/architecture/ai-52-artifact-promotion.md).

AI-81 adds the shared GitHub workspace authoring contract and an execution admission guard. See [AI-81 workspace contract](docs/architecture/ai-81-shared-workspace.md).

AI-82 adds an inactive execution-owned GitHub checkout and writer lease. See [workspace ownership](docs/architecture/ai-82-shared-workspace-ownership.md). Runtime admission remains blocked.

AI-83 adds inactive shared-workspace file capture with exact base-bound canonical digest and independent integrity-checked copies. No verifier dispatch or publication authority is enabled.

AI-83 adds inactive shared workspace verification attempt receipts bound to the current frozen generation and exact required verifier tasks.

AI-84 adds inactive exact-file Git commit construction and an opt-in durable push/PR intent journal. See [AI-84 publication contract](docs/architecture/ai-84-shared-workspace-publication.md).

AI-84 adds inactive server-owned GitHub publication and read-only reconciliation from exact verification and journal evidence. No workflow runtime registration.

AI-87 adds source-level Claude Agent SDK 0.2.177 and bundled Claude Code CLI 2.1.317 identity checks inside the read-only hosted worker. See [hosted Claude](docs/claude-hosted.md).

AI-88 adds inactive Claude Code editing and read-only verification bindings for the exact shared workspace generation. See [hosted Claude](docs/claude-hosted.md).

AI-88 adds a source-only hosted edit/verify/publish dispatcher using exact lease-bound Docker exit and cleanup evidence. Shared workflow preflight remains disabled.

The shared workspace engine now supports explicit controller injection for the same database. The default application supplies no controller and shared execution stays disabled.

AI-85 adds English/Hebrew shared GitHub workspace fields to the Workflow builder, preserving the versioned repository target and per-step roles through YAML and saved revisions.

AI-85 adds scoped execution-detail evidence for the shared workspace base, frozen digest, current checks and durable Draft PR state, plus a localized Workflow Logs panel.

Shared workspace verification now supports saved argv on a private frozen copy in a digest-pinned no-network sandbox. No deployment or process was executed.

Shared workspace source dispatch now supports both per-step Claude Code Agent SDK and Direct API, with Direct API tools confined to the leased checkout container or exact verifier copy.

Shared publication supports an independent human approval of the exact pinned revision and check receipts. The default application still keeps shared execution disabled.

AI-86/89 adds explicit pilot/drain/off assembly and a standalone SQLite installer. Default off, no installation or live execution performed. See [pilot and recovery](docs/architecture/ai-86-shared-workspace-pilot.md).

AI-86 adds an authenticated, audited read-only GitHub reconciliation action for terminal shared-workspace executions.

AI-86 adds durable Docker ownership records before shared resource creation and a host-only stopped-workspace recovery primitive.

AI-86 adds run-wide lock and durable shared dispatch admission, and scoped stopped-workspace recovery for interrupted runs.

AI-86 adds an audited dashboard recovery action for interrupted shared runs, including crashes before checkout creation. Source-only verification remains in force.

Manual workflow creation opens a step-first editor in the Workflows hub. New definitions request inactive creation explicitly. See the dashboard and REST API guides.
## Versioned project-file context
Project intelligence now reads bounded regular UTF-8 files under a canonical project root and attaches exact byte hashes plus relative paths to server-local read references. Index entries supply candidate paths/line ranges only; exposed snippets and labels come from current verified files. Current authority and file versions are rechecked before automatic-answer admission. See docs/runtime-project-context.md. Durable derived-copy provenance and model replay remain unfinished AI-95 work; no operator databases or local runtime verification were touched.

Interrupted SQLite resource owners can be retired offline with independent
signed cleanup evidence. See [operator recovery](docs/operations-runbook.md#interrupted-resource-owners).
The command never replays work or clears uncertain billing reservations.


Review hardening binds every task-bearing global event and chat selection to current resource scope, separates hosted reader shutdown from cancellation, and rechecks budget before consuming a DAG approval. Clean sandbox failure and human approval settlement can release resource ownership when cleanup and effect receipts are confirmed.


Runner network protection and Namespace removal now require an exact additional Kubernetes RBAC retire permission at admission. The controlled cleanup path still enforces independent termination evidence and UID-bound deletion. See the [isolation contract](docs/architecture/ai-53-sandbox-isolation.md#runner-networkpolicy-admission).


Runner Pods carry an independently bounded, profile-pinned deadline and require an immutable Job owner and trusted controller authority. Job admission and read-back retain the absolute attempt bound and spot duration drift.


An opt-in workflow scheduler now polls consumed SQLite resource owners through a private challenge-bound mTLS interruption monitor. Exact signed snapshots and evidence digests settle the same atomic retirement path as the offline CLI. See [automatic interruption reconciliation](docs/operations-runbook.md#optional-continuous-interruption-reconciliation).


Global event activity now reuses one fresh current resource projection within each event. Account, department and exact task authority are reloaded on subsequent events, avoiding duplicate SQLite reads during replay.
