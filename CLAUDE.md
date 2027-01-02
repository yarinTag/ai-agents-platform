# CLAUDE.md - AI Agents Platform Root Repository Guide

AI-73 and AI-64 reserve WORKLOAD_STREAM_RESERVED once per attempt under the PostgreSQL owner lock. Duplicate attachments close without revoking the active stream. See [custom engines](docs/custom-engine.md) and [pilot admission](docs/runner-pilot-admission.md).

AI-63 adds opt-in GitLab draft publication and journal-backed required outcomes. See [publication recovery](docs/workspace-publication-recovery.md) for the credential and reconciliation contract.

AI-63 retains bounded Git patches in the AI-52 archive. AI-62 supports opt-in verified GitLab blob reuse. AI-64 and AI-73 controllers require an attested relay and independent monitor. Live installation acceptance is outstanding.

AI-64 private output transfer is scoped to one execution with explicit publication and selection. Review authority does not expose private artifact bytes.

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
PostgreSQL and live IdP qualification remain open.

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

For AI-66/67/74/75, follow [pilot release and recovery](docs/enterprise-pilot-runbook.md).
Use protected operator policy and independent reviewer evidence. Only the
explicit import command writes images. Always keep fixture acceptance
separate from an actual customer installation.

Operator resource-lock diagnostics and signed interruption reconciliation are
exposed under `/api/v1/workflows/resource-locks` and the Workflows hub Resource
locks tab using host-configured Ed25519 public keys only. Opt-in PostgreSQL
startup backend selection (`PLATFORM_STORAGE_BACKEND_CONFIG`), v5 live ports,
and `sandbox_runner` profile admission (`PLATFORM_RUNNER_PROFILES_CONFIG`) fail
closed without silent fallback.

Repository script rechecks share one current read-only SQLite transaction for
task lineage, policy, initiator, grants and budget. Each later check opens a
fresh transaction. See [workflow contracts](workflows/AGENTS.md).

Outbound Slack and Telegram workers use the shared portable file lease for
same-host ownership on Windows and Linux.

Terminal workflow resource recovery requires a persisted clean outer boundary,
settled steps/workspaces and current task-attempt cleanup evidence. Reviewers
complete within the owning step's remaining deadline and use its budget scope.
See [workflow contracts](workflows/AGENTS.md).

Set explicit server-side model input/output prices for paid departmental
Direct API tasks. Each dispatch uses the shared durable department budget;
unconfirmed usage retains the reservation. See [runtime contracts](runtime/AGENTS.md).

Use `migrate_configuration.py --profile workflow-history` to preview or
explicitly import P0–P3 workflow evidence into a fresh v5 PostgreSQL schema.
The version-2 source freeze and `profile: workflow-history` external source
authority bind that exact schema and receipt. All imports remain held for
archive inspection and reviewed recovery. See
[migration contracts](docs/architecture/ai-52-workflow-history-migration.md).

Resource-enabled workflow admission atomically claims the lock and execution.
Consume the exact pre-dispatch authority before allocating a sandbox. Never
expire activated or legacy ownership by time alone; release after confirmed
cleanup. See [workflow contracts](workflows/AGENTS.md).

SQLite `ConnectionStore` rejects frozen cutover sources before connection
use and rechecks under a writer transaction before schema initialization.
Previously observed cutover sources cannot self-heal into an empty database
within the same process. Local thaw opens only a matching physical source
receipt. `PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE` explicitly enables the
external PostgreSQL source gate. Keep its configuration and DSN outside tool
workspaces and preserve it across restarts. An installation-wide recovery
epoch and point-of-effect fencing remain production requirements.

Saved workflow tool output is a separate diagnostic record. Keep its bytes out
of runtime activity and event replay, and authorize each page using the workflow
execution, linked task and observed call.

Workflow step retries use the saved opt-in policy and fresh task identities.
Only a clean worker exit after a first-request HTTP 429 qualifies for replay.
See the [workflow engine guide](workflows/AGENTS.md).

Task SSE resumes checkpointed event delivery with `Last-Event-ID` or
`after_seq`. The API rechecks current task scope while delivering events.
The isolated replay suite uses temporary SQLite and signed HTTP requests.
[Task stream contract](backend/api/AGENTS.md)

The isolated Direct trace acceptance suite exercises the real worker through
Chat and Workflow routes using a scripted loopback inference endpoint.
It covers UTF-8 previews, file changes and reconnects over HTTP.
Disposable Kata/Cilium CI exercises signed Runner Ready, Running,
termination and Released on three machine profiles. [Delivery status](docs/architecture/ai-50-delivery-status.md)
records the isolated evidence and installation acceptance gates.
Runtime cancellation marks the task before process termination. A concurrent
worker EOF cannot change an accepted stop into a failed task during finalization.

The global dashboard stream uses SQLite event order for replay and live
catch-up. Runtime activity frames carry scoped metadata, while the task
trace owns the detailed execution content.
[Global event stream contract](backend/events/AGENTS.md)

Online workflow evaluations use a saved rubric, immutable run revision and
the department's metered tool-free Direct API model. Human feedback remains
available through its existing review route. [Evaluation](docs/workflow-online-evaluation.md)
Automatic sampling uses the saved percentage, the original personal initiator,
and durable evaluation claims shared with manual requests.

Workflow impact metrics require an attributed publication and signed GitHub
observations or authorized GitHub reads. Operators can search the target
branch or verify a known candidate by exact ancestry and tree inversion.
Scheduled reads use durable publication leases and personal execution authority.
[Impact contract](docs/workflow-impact.md)

The explicit lifecycle monitor fetches independently signed observations over
mutual TLS. The pinned reply key binds responses to the request challenge and
the proof still requires the existing lifecycle authority checks.
[Monitor contract](docs/architecture/ai-56-runner-lifecycle.md#private-lifecycle-monitor)

Runner cleanup treats an accepted delete, verified termination and Released as
separate journal outcomes. The release path requires a pinned independent
monitor, live resource absence and current cleanup policy.
[Release contract](docs/architecture/ai-56-runner-lifecycle.md#verified-termination-and-release)

The explicit Runner Start coordinator observes prerequisites, dispatches one
Job on the pinned cluster and retains the acknowledged UID. Running requires
independent engine-start evidence and exact live workload verification.
[Start contract](docs/architecture/ai-56-runner-lifecycle.md#starting-the-job-and-recording-running)

Runner Ready is an atomic pre-Job transition gated by independently signed
installation acceptance, live prerequisites and a fresh input read-back.
Start intent and Job dispatch both require the durable evidence and current
source authority. [Ready contract](docs/architecture/ai-56-runner-lifecycle.md#verified-preparation-and-ready)

Runner workload input requires a separately signed attestation, the exact
live Kubernetes workload and current Start/source authority. [Workload input](docs/architecture/ai-57-input-assembly.md#workload-input-consumption)

Private Runner input delivery requires a pinned receiver, current PostgreSQL
dispatch authorization and a signed destination read-back. Uncertain sends
stay fenced. [Delivery contract](docs/architecture/ai-57-input-assembly.md#private-recipient-delivery)

Runner input preparation uses only the opaque plan-bound envelope and
disposable host storage. Current source policy is rechecked on each
read-back. [Input contract](docs/architecture/ai-57-input-assembly.md#disposable-host-preparation)

Runner size labels resolve only to explicit installation-owned profiles.
Kubernetes prerequisite observations are read-only while the attempt is
Preparing. See [the Runner contract](docs/architecture/ai-56-runner-lifecycle.md#observing-preparation).

Native personal Claude checkpoints require an authenticated task binding, an
explicit native Claude agent, and private hosted storage. The Linux deployment
gate and per-call tenant budget apply. See [personal task sessions](docs/claude-hosted.md#personal-task-sessions).
Hosted workflow turns also use the persisted revision, conversation identity,
input claim and cleanup receipt. [Workflow sessions](docs/claude-hosted.md#interactive-workflow-sessions)

Chat binds fresh task identity before dispatch and checks immutable current principal/
scope before reuse/resume/link/activation. A model session belongs to its task, not an
arbitrary conversation reference. Missing legacy identity requires a fresh session.
Actual runtime admission precedes success writes/events; unrelated pending questions
are never selected. See backend/chat/AGENTS.md. No local runtime verification.

Standalone task dispatch captures authenticated identity in task_read_contexts before
queue/runtime calls. Model input and queue payloads cannot assign a personal principal.
The binding survives checkpoint UPSERT/reopen and is reauthorized for every private
context read. Operational migration preserves it under archive-only replay holds;
the v4 schema signature changes. See docs/runtime-project-context.md. Local runtime
verification and changes to operator SQLite databases remain outside this task.

Automatic context resolution repeats current source authorization after acquiring
the SQLite writer lock. Denial stores only a PENDING human question, without an
approved candidate, automatic event or runtime continuation.

Runtime project context now reuses declared-source memory policy with current
personal workflow authority, source fingerprints and a final pre-resolution check.
Connector-free personal workflows capture a read_context_only binding without
creating connector tools. Unknown identities remain source-free; private task/docs/
index lookups require personal scope. No schema migration or local runtime checks.
Exact contracts and remaining AI-58 scope: docs/runtime-project-context.md.

PR labels use same-repository pull_request events plus metadata-only post-CI
workflow_run for forks, avoiding the public default pull_request_target block.
No PR code/artifacts are executed by the privileged labeler. Manual metadata
reconciliation is available by positive PR number; see .github/AGENTS.md.

CI action updates retain immutable pins, frozen dependencies and required checks.
The reviewed setup-uv pin selects latest-known with mandatory checksums; PR image
jobs exercise metadata generation without registry credentials. Existing trusted
master publishing is the evidence for registry login/publication compatibility.
See .github/AGENTS.md. No local runtime verification is introduced.

AI-86/89 preparation is an offline explicit file generator in pilot_preparation/.
It emits an inactive normal-API workflow, a fixed disposable-repository fixture,
tamper-checking verifier argv and NOT_RUN evidence worksheet. It does not install
schema, activate execution, change grants or call a provider/GitHub. See the module
guide and docs/architecture/ai-86-shared-workspace-pilot.md. Local runtime checks
remain restricted; CI verifies preparation contracts only.

Operational memory migration validates both source_task_id and source_run_id ownership
and exact project binding. Missing historical IDs remain archive-only evidence with
no replay/cutover authority. See storage/AGENTS.md; required PostgreSQL CI covers
the boundaries. No local runtime verification or active migration is authorized.

Repository examples use generic identities and relative documentation links.
config/projects.json contains relative demo/skills examples to configure before
use. Local Git discovery requires
PLATFORM_LOCAL_GIT_ROOT; repository-report templates require explicit target_repo.
Persisted databases/history are separate operator data, not rewritten by source
cleanup. No local runtime verification is performed under current restrictions.

Hosted usage evidence requires ordered start/delta/stop accounting and nondecreasing
nonnegative integer counts. Invalid evidence remains UNKNOWN with its budget hold.
See runtime/claude_hosted/AGENTS.md. Local runtime verification remains restricted.
The combined operational migration inventory retains AI-65 memory quarantine and
revision, with source/target validation. Existing old-signature v4 staging schemas
remain blocked pending an explicit upgrade/fresh target; nothing is auto-migrated.

Foundation review repairs retain inactive opt-in behavior: native organization
locks precede Runner locks, duration checks precede dispatch admission, artifact
input lifecycle/quarantine gates remain current, and source-copy cleanup is FD-bound.
Cutover max_rows is explicit; unmapped shared workspace tables block migration.
No local runtime verification or production activation was performed.

Inactive PostgreSQL policy capture uses a native same-cursor port in shared
governance.store.capture. No runtime admission/grant or GitLab capability is
enabled; organization→policy locks must precede Runner locks. Source cases only.

Inactive source_copy prepares a fresh private source tree from verified snapshot
bytes, repeatedly checks current authority and preserves root identity during
verification/cleanup. Contract: docs/architecture/ai-62-source-copy.md. No runtime
mount, agent launch or isolation/termination acceptance. Source cases not run.

Inactive GitLab snapshot source reads pinned trees/raw blobs into bounded opaque
untrusted bytes, verifies object identities and rejects unsafe/partial inventories.
docs/architecture/ai-62-gitlab-snapshot.md defines the contract. No filesystem
checkout/mount/cache, active tool or runtime verification. Source cases not run.

Inactive GitLab project/ref reads have fixed root HTTPS origin/CA, exact numeric
project and repeated host authority checks. docs/architecture/ai-62-gitlab-read.md
defines contracts and unexecuted tests. No checkout/cache/write/runtime activation.

Inactive canonical opaque input assembly verifies exact plan checksum and bound
base/source inventory with current access checks. Contract:
docs/architecture/ai-57-input-assembly.md. No file/home/config restore, Job upload,
Ready assertion or runtime verification. Source cases only, not executed.

Inactive PostgresArtifacts.read_base pins input to plan.base_version and requires
bound parent lineage plus current source authorization. Base0 inherits nothing;
read_current remains head inspection. No latest-version fallback, file/home
restore, complete input assembly or runtime verification is provided.

runner.provisioning adds an inactive explicit one-resource Provision coordinator
using concrete PostgreSQL/TLS and atomic receipts. No Job/Ready/retry, active
registration or runtime verification. Pending receipt errors retain private
reconciliation evidence and never authorize resending.

Inactive runner_cluster_receipts.fail atomically handles create rejection or
ambiguity with late UID retention and revoked/UNKNOWN attempt fencing. Committed
NOT_DISPATCHED remains ambiguous; no automatic reset/replay or runtime execution.

Inactive runner_cluster_receipts explicitly settles create UID/effect receipts
atomically after matching original authority. It preserves cancellation and
UNKNOWN operation fences. No readiness/cleanup success or active controller.

Inactive storage.runner_cluster_dispatch binds create permission to current owner,
operation token, mandatory policy reader and durable IN_FLIGHT effects. No active
controller, automatic result handling or cluster acceptance. Source cases only, not run.

Source-only single-organization SQLite freeze and PostgreSQL STAGED/ABORTED cutover decisions are documented in docs/architecture/ai-52-source-freeze-cutover.md and storage/AGENTS.md. They provide no live activation/backend selection, hold release or self-healing fallback after cutover. No database was opened/frozen, initialization/test/build/import/runtime performed; current implementation/source-review-only authorization remains.

Current PostgreSQL personal/configuration/archive-metadata authority adapters are opt-in source only. Exact signatures, organization-first locks and production cutover/effect limitations: docs/architecture/ai-52-current-postgres-authority.md and storage/AGENTS.md. Existing governance validation is reused; no active backend, role/grant changes or runtime execution. Tests/imports/build/typecheck remain prohibited for this work.

AI-52/55 adds separate CLI --profile operational-history (v4, 62 source tables), scoped operational state and immutable replay holds without activating live consumers. Exact contracts: docs/architecture/ai-52-operational-migration.md and storage/AGENTS.md. No tests/imports/build/typecheck/CLI/database operations performed; current source-review-only authorization remains. Prior v1/v2/v3 profiles do not auto-upgrade.

AI-52/55 adds opt-in CLI --profile agent-history (v3, 37 source tables), strict tenant/agent/task closure, immutable import evidence and mandatory replay holds. Source contract: docs/architecture/ai-52-agent-task-migration.md and storage/AGENTS.md. Preview/import/tests were not run; this does not switch the active SQLite backend or authorize runtime verification. Existing v1/v2 profile hashes/signatures remain unchanged.

AI-58/65 artifact lineage/quarantine is an inactive storage source slice; exact contracts and remaining gates: docs/architecture/ai-58-artifact-access.md and storage/AGENTS.md. No enterprise Runner activation or PostgreSQL cutover. The user explicitly selected implementation/source review only on 2026-11-27: no tests/build/typecheck/runtime verification. Prior artifact evidence does not cover this change.

AI-56 source-only Runner contracts are in `runner/` and the opt-in
`storage/sandbox_runner.py` journal. See [module guide](runner/AGENTS.md) and
[lifecycle plan](docs/architecture/ai-56-runner-lifecycle.md). No execution backend,
schema startup hook or live readiness/cleanup claim is enabled. The inactive
[concrete HTTPS transport](docs/architecture/ai-56-kubernetes-transport.md) is not
wired to a journal controller or execution. Cluster-side admission/fencing,
AI-51/52/53/55 and real infrastructure verification remain gates.

Runner mutation errors conservatively retain UNKNOWN for timeout/throttling or
unrecognized/malformed Status reasons, including 4xx. Only reviewed status/reason
pairs are definite REJECTED; neither outcome grants replay. Additional real TLS
error-only source cases remain unexecuted; transport is still inactive.

AI-53 adds offline sandbox profile and manifest contracts in `governance/`.
See [security design and staged acceptance](docs/architecture/ai-53-sandbox-isolation.md).
They are not wired to execution or cluster admission. Product/runtime decisions,
cluster enforcement and live acceptance remain pending; do not infer sandbox
deployment or verification from a rendered manifest. No runtime checks were run.


Welcome to the **AI Agents Platform** monorepo. This platform is an enterprise-grade autonomous agent management, workflow execution, and multi-tenant governance system featuring an interactive pixel office canvas, real-time collaboration war rooms, scheduled cron runners, DAG workflow orchestration, MCP integration hubs, and hierarchical supervisor delegation.

---

## 🏛️ Complete System Architecture

```
                                  [ Enterprise Tenant / Organization ]
                                                  │
                 ┌────────────────────────────────┴────────────────────────────────┐
                 ▼                                                                 ▼
      [ Department A (Budget Cap) ]                                     [ Department B (Budget Cap) ]
                 │                                                                 │
      ┌──────────┴──────────┐                                           ┌──────────┴──────────┐
      ▼                     ▼                                           ▼                     ▼
[ Members / Roles ]   [ Autonomous Agents ]                       [ Members / Roles ]   [ Autonomous Agents ]
(ORG_ADMIN, MANAGER,   (Hierarchy Trees,                           (ORG_ADMIN, MANAGER,   (Hierarchy Trees,
 OPERATOR, MEMBER)      Dedicated wf-agents)                        OPERATOR, MEMBER)      Dedicated wf-agents)
      │                     │                                           │                     │
      └──────────┬──────────┘                                           └──────────┬──────────┘
                 │                                                                 │
                 ▼                                                                 ▼
      [ Department MCP Access ] ─── (Allowed Tools Filtering) ─── [ Catalog & Custom MCP Servers ]
```

### 1. Multi-Tenant Enterprise Organization Hierarchy
* **Organization (`organizations`)**: High-level multi-tenant boundary with dedicated domain routing, global settings, and isolated SQLite/enterprise tenancy.
* **Departments (`departments`)**: Sub-divisions within organizations with dedicated monthly spending budgets (`monthly_budget_usd`), automated cost alerting thresholds (`alert_threshold_pct`), and hard-stop enforcement policies (`HARD_STOP`).
* **Members & RBAC (`users`, `department_members`)**: Enterprise roles:
  * `ORG_ADMIN`: Organization-wide oversight, department CRUD, global MCP grants, and member administration.
  * `MANAGER`: Department supervision, budget monitoring, and workflow authorization.
  * `OPERATOR`: Interactive task dispatching, approval resolution, and agent management.
  * `MEMBER`: Read-only reporting and workspace collaboration.
* **Autonomous Agents (`agents`)**: Autonomous AI entities scoped to organizations and departments with reporting hierarchies (`parent_id`, `allowed_child_ids`), runtime policies, and memory context.

### 2. MCP Hub & Tool Governance
* **Live Repository Discovery**: Live GitHub and GitLab personal access token (PAT) discovery (`/api/v1/mcp/discover-resources`) that scans public and private repositories without local disk cloning.
* **Multi-Channel Arrays**: Native support for array-based dispatch targets (`allowed_channels`) across Telegram chats and Slack channels with live test dispatch verification (`/api/v1/mcp/test-channel-message`).
* **Department MCP Governance**: Fine-grained tool-level permission grants (`department_mcp_access`) allowing organizations to whitelist specific tools (e.g. `["git_status", "git_diff"]`) while blocking dangerous actions (`git_commit`, `push`) for specific departments.

### 3. Plugins Hub (Local Directory vs Git Repository)
* **Strict Source Separation**: Dedicated modes (`local` vs `git`) for plugin skill discovery:
  * **Local Directory Mode**: Discovers skills from a configured local filesystem folder (`plugins_local_path`).
  * **Git Repository Mode**: Scans remote Git repositories (`plugins_git_repo`).
* **Optional Empty Paths**: Explicit support for "Clear Path" / "Clear Repo"; when a source path is empty, the scanner cleanly returns 0 skills without falling back to unintended system directories.
* **In-Memory Zero-Clone Scanning**: 100% in-memory scanning via GitHub REST API tree and blob endpoints (`_scan_git_repo_via_api`, cached in `_GIT_TREE_SCAN_CACHE`) to detect `SKILL.md` and plugin manifests without writing to disk.

### 4. Workflows Engine & Playbooks
* **Declarative Playbooks**: Expressed in YAML or JSON, supporting bidirectional conversion (`/api/v1/workflows/convert-format`).
* **AI Playbook Generator**: Natural language workflow generator (`/api/v1/workflows/generate`) synthesizing complete multi-step playbooks from user intent.
* **Dedicated Runner Agents**: Automatically instantiates isolated background execution agents (`wf-agent-{id}`) with customized skills, environment variables, and sandbox boundaries.
* **Visual DAG Canvas**: Interactive DAG visualization rendering topological steps, parallel multi-agent stages, conditional evaluation, and step status transitions.
* **Multi-Channel Bindings**: Native webhook triggers (`/api/v1/workflows/webhook/{token}`) and two-way channel bindings (`POST/DELETE /{workflow_id}/channel-binding`) to deliver automated workflow status notifications to Slack/Telegram.

### 5. Frontend Dashboard & Robotics
* **Enterprise Organization Page**: `/organization` located under `ORGANIZATION & GOVERNANCE` in `AppSidebar`, providing member management, department budgets, MCP access grants, and audit trails.
* **Robotic Reusable Components**: Standardized UI component kit (`RoboticHeader`, `RoboticCard`, `RoboticButton`, `RoboticBadge`, `RoboticInput`, `RoboticModal`, `RoboticTable`) ensuring consistent sci-fi/enterprise aesthetic across all views.
* **Curated Model Catalog**: Unified model selector with capability tiers across Anthropic Claude 4/4.5, OpenAI GPT-4o/o3, Google Gemini 2.5, and Local Ollama models.
* **Full Internationalization (i18n)**: Comprehensive English (`en.ts`) and Hebrew (`he.ts`) localization covering all navigation items, workflow steps, org governance, and status badges.

---

## 🧭 Monorepo Structure & Quick Navigation

* **Backend Core (`backend/`)**: FastAPI, SQLite3 (WAL), Cron Scheduler, SSE EventBus. See [`backend/CLAUDE.md`](backend/CLAUDE.md) & [`backend/AGENTS.md`](backend/AGENTS.md).
* **REST API Routers (`backend/api/`)**: Organizations, MCP Hub, Skills/Plugins, Workflows, Agents, Tasks, Projects, Filesystem. See [`backend/api/AGENTS.md`](backend/api/AGENTS.md).
* **Security & Auth (`backend/security/`)**: Pure HS256 JWT, PBKDF2 password hashing, rate limiting (2000 req/min), tenant scoping. See [`backend/security/AGENTS.md`](backend/security/AGENTS.md).
* **Workflows Engine (`workflows/`)**: Topological DAG execution, parallel stages, ephemeral/Docker sandboxing, budget caps. See [`workflows/AGENTS.md`](workflows/AGENTS.md).
* **Runtime Abstraction (`runtime/`)**: Provider-agnostic `RuntimeAdapter`, `ModelPolicyResolver`, and `MODEL_CATALOG`. See [`runtime/AGENTS.md`](runtime/AGENTS.md).
* **Orchestration & Hierarchy (`orchestration/`)**: Multi-agent task trees, hierarchy depth validation, `SupervisorResolver`. See [`orchestration/AGENTS.md`](orchestration/AGENTS.md).
* **Frontend Dashboard (`dashboard/`)**: React 19, Vite, Ant Design, TypeScript, Pixel Office Canvas. See [`dashboard/CLAUDE.md`](dashboard/CLAUDE.md) & [`dashboard/AGENTS.md`](dashboard/AGENTS.md).
* **Data & Persistence (`persistence.py`)**: SQLite schema migrations, self-healing connections, and orphaned record claiming.

---

## 📚 Complete `AGENTS.md` Documentation Index

| Layer | Documentation File | Scope / Responsibilities |
| :--- | :--- | :--- |
| **Root** | [`AGENTS.md`](AGENTS.md) | Platform overview, monorepo directory map, system invariants & sync rules |
| **Root** | [`CLAUDE.md`](CLAUDE.md) | Developer guide, architecture breakdown, verification workflows |
| **Backend Core** | [`backend/AGENTS.md`](backend/AGENTS.md) | Backend service architecture, startup lifespan, dependency injection |
| **Backend Core** | [`backend/CLAUDE.md`](backend/CLAUDE.md) | Backend developer guidelines, testing policies, coding conventions |
| **REST APIs** | [`backend/api/AGENTS.md`](backend/api/AGENTS.md) | Complete documentation of all REST routers, endpoints, and schemas |
| **Security** | [`backend/security/AGENTS.md`](backend/security/AGENTS.md) | JWT tokens, RBAC dependencies, rate limiter middleware, error masks |
| **Workflows** | [`workflows/AGENTS.md`](workflows/AGENTS.md) | WorkflowEngine, WorkflowParser, SandboxManager, DAG execution |
| **Runtime** | [`runtime/AGENTS.md`](runtime/AGENTS.md) | RuntimeAdapter protocol, model tiers, and curated `MODEL_CATALOG` |
| **Orchestration**| [`orchestration/AGENTS.md`](orchestration/AGENTS.md)| Delegation rules, supervisor hierarchy, department MCP checks |
| **Messaging** | [`backend/messages/AGENTS.md`](backend/messages/AGENTS.md)| Agent-to-Agent (A2A) threaded communication and message validation |
| **Teams** | [`backend/teams/AGENTS.md`](backend/teams/AGENTS.md) | Multi-agent team coordination, missions, and result synthesis |
| **Memory** | [`backend/memory/AGENTS.md`](backend/memory/AGENTS.md) | Shared project memory (ADRs, conventions, insights, prompt injection) |
| **Chat** | [`backend/chat/AGENTS.md`](backend/chat/AGENTS.md) | Real-time agent chat drawer, blocker resolution, and streaming |
| **Scheduler** | [`backend/scheduler/AGENTS.md`](backend/scheduler/AGENTS.md)| Cron engine, background polling, and scheduled task triggers |
| **Events** | [`backend/events/AGENTS.md`](backend/events/AGENTS.md) | EventBus pub/sub, SQLite event store, persistent SSE streaming |
| **Approvals** | [`backend/approvals/AGENTS.md`](backend/approvals/AGENTS.md)| Human-in-the-loop permission requests and supervisor escalation |
| **War Room** | [`backend/war_room/AGENTS.md`](backend/war_room/AGENTS.md)| Multi-agent deliberation councils, debate rounds, consensus synthesis|
| **UI Dashboard** | [`dashboard/AGENTS.md`](dashboard/AGENTS.md) | Frontend architecture, React 19, AntD theme, state management |
| **UI Dashboard** | [`dashboard/CLAUDE.md`](dashboard/CLAUDE.md) | Frontend guidelines, build rules, strict TypeScript validation |
| **UI Components**| [`dashboard/src/components/AGENTS.md`](dashboard/src/components/AGENTS.md) | Reusable `Robotic` UI component library and layouts |
| **UI Pages** | [`dashboard/src/pages/AGENTS.md`](dashboard/src/pages/AGENTS.md) | Route pages (Organization, Workflows, MCP, War Room, Office) |
| **UI Context** | [`dashboard/src/context/AGENTS.md`](dashboard/src/context/AGENTS.md) | React context providers (AuthContext, OfficeContext, NotificationContext) |
| **UI Hooks** | [`dashboard/src/hooks/AGENTS.md`](dashboard/src/hooks/AGENTS.md) | Custom React hooks (useOfficeEvents, usePermissions, useLocalStorage) |
| **UI i18n** | [`dashboard/src/i18n/AGENTS.md`](dashboard/src/i18n/AGENTS.md) | English & Hebrew translations, RTL layout handling, terminology |
| **Pixel Canvas** | [`dashboard/src/engine/AGENTS.md`](dashboard/src/engine/AGENTS.md) | Virtual office canvas rendering, desk coordinates, agent sprites |

---

## ⚡ Primary Verification Workflows

```bash
# 1. Run all Backend tests (zero mocks, real SQLite)
pytest tests/ -v

# 2. Build Frontend (strict TypeScript compilation & bundle verification)
cd dashboard && npm run build
```

---

## 🛡️ Core System Invariants

1. **Zero Mocks Policy**: We do not use mock database or fake execution layers in tests. All tests run against real SQLite and real FastAPI routers.
2. **Autonomous Execution**: Proactively implement and verify solutions without blocking or asking the user to manually run commands.
3. **Provider-Agnostic Runtime & Model Policy**: Orchestration, hierarchy, and API routers depend strictly on the `RuntimeAdapter` protocol and `ModelPolicyResolver` tiers—never hardcoding provider transport or concrete model names into business logic.
4. **Multi-Tier Clarification Protocol**: If an agent lacks information, it invokes `ask_supervisor`. The system auto-resolves from Project Shared Memory first, routes to the direct manager second, or escalates to the human operator third—never abruptly ending the task as `COMPLETED`.
5. **Self-Healing State & Resumption**: SQLite database connections auto-recreate parent directories and schema if missing. Agent runs capture `session_id` allowing seamless resumption without loss of context.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> **CRITICAL RULE FOR ALL DEVELOPERS AND AGENTS**:
> Whenever ANY code, logic, endpoint, database schema, orchestration flow, or UI component/page/state/i18n is created, modified, or deleted, you **MUST** update the corresponding directory's `AGENTS.md` (and `CLAUDE.md` where applicable) within the **SAME task/commit**.
>
> 1. **Zero Out-of-Sync Code**: Code changes without matching `AGENTS.md` updates are strictly unacceptable.
> 2. **Surgical Accuracy**: Document exact endpoint paths, HTTP verbs, payload models, parameters, state machines, and invariants.
> 3. **Index Maintenance**: If a new submodule or directory with an `AGENTS.md` is added, register it in the root table of contents immediately.

## Modular implementation map
Current refactoring is documented in [the implementation ledger](docs/refactor-implementation.md). SQLite implementation belongs to storage; public persistence methods remain available through DatabaseManager. Runtime, orchestration and workflow engines use composed collaborators and explicit ports. Backend router_registry/dependencies/runtime_wiring connect implementations; optional router/worker failures do not intentionally abort unrelated startup. Frontend api.ts is a public facade over one HTTP client and domain wrappers; views are lazy and errors are contained to features.

PLATFORM_DISABLED_CAPABILITIES selects optional capabilities at startup. GET /health is liveness; GET /health/ready is required-database readiness; authenticated GET /api/v1/capabilities is a sanitized availability report. Readiness does not establish provider connectivity. The user currently prohibits tests/build/lint/type checks/startup; do not infer authorization from historical verification commands above. No automated or live runtime verification has been performed for the combined refactor.
### Playground verification
Run `.venv/bin/python -m pytest --noconftest tests/test_workflow_playground.py -q` for isolated SQLite/FastAPI contract checks without resetting the application's default database. These tests do not perform paid model inference. Playground is an internal tool-free workflow exercise; it uses the same DAG and configured models but cannot validate live tool effects.

Workflow debugging: use the per-workflow Logs page for run/step errors and stdout/stderr runtime events. Isolated regression tests now exercise actual subprocess output pipes without invoking a model. A short tool-free diagnostic workflow can test the configured provider; passing contract tests alone does not establish provider connectivity.

### Office isolation and plugin cache verification
Run `.venv/bin/python -m pytest --noconftest tests/test_workflow_origin.py tests/test_workflow_playground.py -q` for real SQLite/FastAPI origin and playground contracts. In `dashboard`, run `node --test tests/requestCache.test.mjs` (Node with TypeScript stripping) and `npm run build`. Office scoping is presentation separation, not a new permission boundary; normal task authorization remains required.

### Workflow editing verification
Run `.venv/bin/python -m pytest --noconftest tests/test_workflow_revisions.py tests/test_workflow_origin.py tests/test_workflow_playground.py -q`, then `npm run build` in dashboard. Revision tests use real SQLite and FastAPI, including concurrent writers, migration, pagination, actor attribution, extension-field preservation and tenant isolation.

### Shared assistant authoring verification
Run `.venv/bin/python -m pytest --noconftest tests/test_workflow_assistant.py -q`. The suite uses real SQLite/FastAPI and signed JWTs, plus concurrent save/update requests. It checks stale-token privilege reduction, tenant/department isolation, exact resource approval, client scopes, history, no executable workflow creation, and idempotency. The module's README documents the structured API; no provider/model calls are needed for this backend phase.

## Workflow Assistant model generation
Workflow Assistant model/chat verification: run .venv/bin/python -m pytest --noconftest tests/test_workflow_assistant.py tests/test_workflow_assistant_generation.py -q and npm run build inside dashboard. Generation contracts use real DB/FastAPI and real subprocess lifecycle tests; they do not establish successful live-provider inference. Never run authoring through ordinary tool-enabled task execution.

## Model-only YAML authoring and internal MCP
Model-only/YAML/MCP verification: run .venv/bin/python -m pytest --noconftest tests/test_workflow_assistant.py tests/test_workflow_assistant_generation.py tests/test_workflow_assistant_yaml.py tests/test_workflow_assistant_mcp.py tests/test_workflow_revisions.py tests/test_workflow_origin.py tests/test_workflow_playground.py -q, then npm run build inside dashboard. MCP SDK is pinned >=1.28,<2 in pyproject.toml/requirements.txt; pydantic>=2.11 is required. No mock adapter or destructive shared conftest is used. Native YAML exports do not authorize execution.

Master 523913e was merged into codex/platform-modular-refactor by explicit user request, including queue/revisions/assistant/playground. Source-only review and Git operations were authorized; no tests/build/lint/typecheck/application startup were performed and commit hooks were disabled. See docs/refactor-implementation.md for current contracts and unverified runtime evidence.

## Direct API runtime configuration
The platform default can use CLI backends or direct Anthropic/OpenAI/NVIDIA NIM HTTP inference. Runtime settings remain server-wide; authenticated non-admin users cannot change the default. API credentials and token prices come from the server environment; model IDs are non-secret saved settings. See [setup instructions](docs/runtime-provider-setup.md). Do not run tests, builds, lint, type checking, application startup or paid inference under the current task restriction.

Direct API session resume uses private scoped transcript files and a host-local lease. The transcript store uses atomic UTF-8 writes with short temporary names on Windows and POSIX. See the [runtime contract](runtime/AGENTS.md).

## New workflow chat
Workflows → Create with AI opens a friendly chat/preview dialog powered by the configured runtime model. It is a new implementation, independent of the removed assistant. It uses current DB permissions and credential-free allowlists, offers no model tools, and creates inactive workflows only after an explicit click. See docs/workflow-chat.md for lifecycle and verification limits. No tests, builds, type checking, application startup or live inference were run.

## Governed workflow connector tools
Integration modules now implement fixed-origin GitHub activity reads and strict channel sends with current-policy checks and audited no-retry claims. All connector workflow steps run in connector-only/model-only mode, not through local shell/file tools. Supported-provider metadata is registered without creating grants; explicit tool whitelists remain authoritative. Telegram display labels such as Example_display_label are not accepted as executable chat IDs. The MCP Hub's admin-only Telegram fetch now reads real recent bot updates without sending or consuming messages. Read docs/connector-execution.md before extending tool implementations. Runtime verification remains prohibited for this task.

## Sandboxed repository workspaces
Clone only for steps that run or change code: declare params.workspace on the step. The backend clones on the host (git metadata outside the mount, token only in git's env) and runs every model tool in a no-network Docker container. This requires a Direct API provider and a digest-pinned PLATFORM_SANDBOX_IMAGE, and fails closed without Docker. Write mode opens only a new-branch draft PR; it never pushes to existing branches and never merges. See docs/repo-workspaces.md. No tests, builds, startup, Docker runs or live GitHub calls were performed.

## Security configuration (fail closed)
The server requires JWT_SECRET_KEY (>= 32 chars) unless PLATFORM_DEV_MODE=1. API keys need PLATFORM_API_KEY_ORG_ID. Approval callbacks need TELEGRAM_WEBHOOK_SECRET / SLACK_SIGNING_SECRET. CORS uses PLATFORM_CORS_ORIGINS. SSE and stats are organization-scoped, and task resume never infers permission grants from text. See docs/security-configuration.md. No tests, builds or startup were run.

## Workflow settings (model, machine size, network, secrets)
Each workflow's definition.settings selects a model (default, tier or catalog ID; it overrides the agent model for step tasks), a sandbox machine size (small/medium/large) and an HTTPS egress allowlist enforced by a per-step proxy container. Write-only secrets are stored AES-GCM encrypted (PLATFORM_SECRETS_KEY) or as allowlisted AWS Secrets Manager ARNs, injected only into repository sandboxes as env vars and redacted from tool output. Managing them requires a DB-verified org admin or department manager. See docs/workflow-settings.md. No tests, builds, Docker or AWS calls were run.

Local launch: `uv run python start_api.py` loads repository-root .env through Uvicorn before application import. Configure a persistent random JWT_SECRET_KEY (>=32 chars) in ignored .env; changing it invalidates existing login tokens. Do not print or commit the key.

Provider-visible reasoning summaries are recorded per completed API response and shown in Workflow Logs events; missing summaries are explicit. Encrypted continuation stays in private session transcripts. OpenAI reasoning families use Responses; known Claude families request thinking. Exact contracts: runtime/AGENTS.md. No tests/build/typecheck/startup/provider calls performed.


Workflow/session pricing uses explicit per-call usage events, recorded provenance, additive API cost_summary and private session ledgers. Unknown is not free; actual/reference estimates remain distinct; department accounting retains API_KEY cost_source. NVIDIA hosted prototyping free rates are sourced in runtime/direct_pricing.py. No tests/build/typecheck/startup/inference run.


PR workflow correction: author typed workspace + required_outcome=pull_request, require explicit department write grants and pinned sandbox configuration, and retain receipt-based publication. Governed connector finals use a completed/blocked envelope and blocked work fails rather than triggering success notifications. No tests/build/startup/PRs/message sends performed.


Repository workflow implementation includes manual step mode/connector/repository/ref/PR-title controls, department-scoped catalog loading and static sandbox readiness warnings. Source review only: user explicitly reiterated not to run tests; no tests/build/typecheck/startup or Docker commands were executed.


Workflow authoring is generic and follows the current user request: changes, deliverables, acceptance criteria, dependencies and requested notifications. No version-bump defaults, release policies or fixed notification sequence are imposed. Execution inspects real files and repository instructions, preserves unrelated work and clarifies material missing requirements. Changes sharing a checkout remain in one workspace step because separate steps use independent clones; dependencies do not transfer uncommitted files. Requested PRs use write workspaces with required PR receipts and remain drafts. Notifications report actual exposed milestones and returned URLs. Workspace repository references stay separate from connector resources. This supersedes the earlier version-bump-specific guidance. No saved workflow/grants were modified and no tests/build/typecheck/startup/model calls were performed.


Channel action configuration now requires exactly one matching step mcp_servers connector and authorized_resources destination/tool (send_message or post_chat_message), in addition to its explicit source dependency. Workflow execution preflight checks every channel action before any steps, preventing a malformed final notification from being discovered only after a PR is published. The saved Core plugin patch PR workflow notify_done scope was repaired with an immutable configuration revision; historical failed execution status/PR receipts were retained and nothing was retried. No tests/build/startup/provider calls or messages were performed. Repository workspaces still use per-step shallow clones cleaned up afterward; a shared Git-object cache is not implemented by this repair.


Repository cache implementation: integrations/repo_cache.py, default database-adjacent repo_cache, configurable path/TTL/entry count/retained entry size. Each workflow still gets a fresh independent checkout; no offline stale fallback, shared edits or cached credentials. Existing policy rechecks and audit contracts remain. User prohibits tests: only source review and diff whitespace checks were performed; no runtime/application/Docker/Git/model execution.


Notification configuration change: use existing Channel Binding cadence, not synthetic start/middle/done work stages. Engine lifecycle hooks, per-event audit claims, best-effort delivery warnings and typed chat/UI modes are implemented. Existing workflow revision migration preserves historical run failures and PR receipts. No tests/build/typecheck/startup or message sends performed.

## Organization provider credentials
Organization execution no longer consumes global provider keys/defaults or host CLI/gateway auth. Configure PLATFORM_SECRETS_KEY and re-enter keys/defaults per organization in Runtime settings; existing plaintext globals are not auto-migrated or deleted. See docs/organization-provider-credentials.md for schema, API, rollout and deferred verification. No tests/build/typecheck/startup/provider calls were performed.

Execution backend foundation: definition.settings.execution_backend defaults to direct_api; step params can override. Claude Code uses Agent SDK as the planned transport. All non-direct engines remain explicitly blocked until hosted isolation/credential-proxy/policy integration exists. See docs/execution-backends.md. No SDK install/tests/build/startup/Docker/model calls performed.

The local `uv run python start_api.py` launcher passes the absolute repository-root `.env` path to Uvicorn and defers application import until environment loading. This includes JWT_SECRET_KEY; shell environment values retain precedence. Direct Uvicorn invocations must provide their own environment or --env-file. No startup or tests were performed.

Claude Agent SDK read-only workflow integration is implemented in source, disabled by default. Native Linux/local Docker and a digest-pinned SDK image are required; no Docker Desktop claim. Real Anthropic keys stay in a host broker accessed through a private Unix socket relay. No shell/writes/PR/resume support yet. See docs/claude-hosted.md. Do not enable on the strength of source review; no tests/build/SDK/Docker/startup/inference executed.

Sandbox startup failures now surface sanitized Docker category/exit/reference diagnostics; raw stderr is not echoed into workflow errors. The reported failed PR execution was not rerun or modified. Root Docker cause still requires server evidence; no Docker/tests/startup run.

Explicit diagnostic exception: Docker info/image inspection and one network-disabled sleep-0 container probe were authorized and completed successfully. No test suite, workflow, model or message was run. The broader runtime restriction remains; see docs/workflow-repairs.md.

Governed connector finals now use strict schema-backed internal completion and at most one formatting-only pass without connector tools. It is not an external-action retry; it adds accounted model usage only on a future run when needed. Rejected candidate previews are bounded/redacted and remain scoped to authorized logs. See docs/connector-completion.md. No inference/workflow/tests/build executed for this fix.

## GitHub Actions
See [.github/AGENTS.md](.github/AGENTS.md) for CI triggers, isolated backend contracts, dashboard checks, gated container publishing and PR labels. Workflow creation authorizes future GitHub CI; this task did not run local tests/builds or deploy anything. Branch protection requires repository administration after check names appear.

Initial CI diagnosis: use only contract files versioned on master; branch-local tests cannot be referenced by master workflows. Frontend type checking is mandatory and exposed existing Department/Ant Design option compatibility issues, repaired without suppressing errors. Local runtime checks remain unrun.

## CI safety policy
CI required aggregates backend core/security/runtime, dashboard checks and PR-only container builds. Test suites use disposable runners and --noconftest, without production credentials or live inference. All external Actions use immutable SHAs; Dependabot proposes weekly updates. Merge enforcement still requires a GitHub plan supporting private branch protection. See .github/AGENTS.md.

## Repository-wide Actions
All PRs trigger CI using isolated backend tests, dashboard checks and build-only containers. CI required fails when any required check fails/cancels; publishing calls the same CI first. Actions use immutable SHAs. Master contains only master-available suites; branch-specific features/tests remain in their PR. See .github/AGENTS.md.

Optional Anthropic Message Threads is configured per organization in API provider settings. Keep durable local history, current credential/policy checks and bounded recovery; never retry external tools or infer cheaper token usage from smaller HTTP payloads. See docs/anthropic-message-threads.md. Runtime verification remains unauthorized.

## Unified Actions execution
CI runs backend/frontend checks once per trigger and then either validates images without publishing (PR/default manual) or builds/publishes after the aggregate gate (main/master/v* push). Manual publication needs publish=true and a supported ref. ci.yml replaces the duplicate images.yml orchestrator; .github/AGENTS.md owns the exact contracts. No local runtime verification performed.


## Access policy and explicit test organizations
Security policy now uses current database identities and capped membership roles via
backend/security/{identity,route_permissions,request_policy,resource_access,response_policy}.py.
Do not bypass the registry guards, restore stale JWT authorization or auto-claim orphaned
records. See docs/access-control-audit.md for exact role boundaries and legacy restrictions.
create_access_lab.py is an explicit additive setup command requiring --database,
--credentials outside the checkout, and --apply; it calls the single demo_data registration
entry. It never runs on startup or copies credentials from an existing organization.
Local runtime verification remains restricted; data maintenance is explicitly user-authorized.


Workflow PR review and merging now use explicit terminal human_approval gates and server-only merge authority. Do not add model-callable merge tools or treat a notification as approval. Read docs/workflow-pr-approvals.md before changing these contracts.


AI-13 defines the generic connector baseline in docs/architecture/connector-governance-contract.md. Explicit user authorization now permits local API-only verification: use tests/run_api_audit.py with an external --report-dir. It isolates legacy import-time singletons in a source snapshot and blocks network/child processes inside pytest. This does not authorize agents, models, provider actions or startup.


P00 generic connector work is governed by docs/architecture/adr-ai-15-generic-connector-governance.md and docs/design/governance-ux.md. Implement only trusted, advertised adapter capabilities within central current resource policy. Model proposals/channel membership/URLs are never grants or human decisions. Documentation of planned capabilities does not activate them; agent prompt/schema updates must accompany actual implementations. User-authorized local API-only checks remain separate from agents/models/live providers/startup.

## AI-16 policy development
Preserve the legacy ceiling AND current/captured typed policies through governance.policy; typed allow never creates missing authority. Managers may append restrictions only; all effective edits and history are atomic/CAS. Register adapters in implementation code, never connector metadata. See docs/architecture/capability-policy-v1.md and governance/AGENTS.md. Local verification for this task is the isolated real-FastAPI/SQLite API audit only; no agent/provider calls.

AI-17 uses the existing /organization route and header department. Preserve read-only member journeys, manager restriction-only editing, explicit review/CAS save and scope-keyed cancellation. Policy options are secret-free configuration projections, not permissions. See docs/design/capability-policy-editor.md; no local UI/build/runtime verification is authorized.

## AI-18 authority contract
Use docs/architecture/p01-policy-algebra.md for precise intersection/validity semantics and docs/architecture/p01-governance-api.md for HTTP/schema. JWT role claims are not authority; a catalog/decision/resource option is non-executable. Approval is an extra condition, not a grant. Agent/contributor work must not expand departments/resources/tools, rewrite captured scope/history, fabricate receipts or weaken the requested approval to make a workflow pass. Missing implementation/grant/setup must remain explicit. See docs/governance-policy-guide.md for safe CAS recovery and rollback limits; reverting to an older binary may ignore typed restrictions. Documentation is not permission to deploy, run agents or call providers.

AI-19 PR operations: use docs/github-pr-governance.md. Read dependencies must not be bypassed via the aggregate tool; comment/review require explicit department/action grants and pinned HEAD. Model review cannot APPROVE. Merge stays behind a live persisted personal claim, exact subject, fresh version2 evidence and audit reservation before PUT. Unknown/unsupported rules or write outcomes fail closed; no automatic backfill/retry, branch-rule changes or fallback writes.

## Channel registry

Use [the AI-22 channel registry contract](docs/channel-bindings.md) for route scope, exact provider channel identities, and audit behavior. Registration and its three independent use flags do not create connector grants or activate inbound workflows or approvals.

Use [the channel identity and sender policy](docs/channel-identity-policy.md) when extending channel providers or planning workflows. Select exact IDs from the current authorized catalog. Future inbound routing must verify provider identity and apply explicit sender and action policy.

AI-25 uses connector-scoped provider proof and explicit platform-user confirmation. See [external identities](docs/external-identities.md) before consuming linked identities in authorization.

AI-28 and AI-29 use the [channel ingress contract](docs/channel-ingress.md). Verify before normalizing, store only projected event metadata, and keep workflow dispatch behind a future authorized consumer. Keep configured endpoint, point-in-time TLS result, and observed provider delivery distinct in diagnostics.

See [AI-30 webhook operations](docs/webhook-ingress.md) for proxy requirements, provider verification, retry semantics and incident recovery.

Use [the channel trigger policy](docs/channel-trigger-policy.md) for AI-31–33. Trigger events supply data only. The saved rule, fixed principal and current authorization decide whether the engine starts.

Follow [the DAG approval contract](docs/dag-approvals.md). Agents must never simulate or self-grant human approval. Preserve atomic checkpoint transitions and skip completed effects on continuation.

For the governed workflow release, record evidence against docs/governed-workflow-release.md and reconcile post-backup provider effects before any approval-schema rollback.

Supplied stacked-PR review dispositions: docs/pr-stack-review-followup.md.
Local fixes reset channel editor request state, stabilize mapping row identity,
bound tmpfs below worker memory and distinguish pre-launch zero cost from unknown
post-launch charges. No tests/build/browser/provider execution or PR publication.

AI-52/55 adds --profile execution-history to the explicit migration CLI. It imports
an archive-only version2 snapshot, never upgrades v1 in place or resumes imported
work. PostgreSQL evidence views reject writes and live policy capture. Every imported
execution has a CHECK-enforced replay_allowed=false hold. Full source contracts and
remaining migration gates: docs/architecture/ai-52-execution-history-migration.md.
No tests/imports/CLI/database/provider or startup operations were performed.

AI-52 configuration migration CLI is migrate_configuration.py: explicit source
and organization, preview by default; --apply requires a dedicated schema, preview
hash and CONFIGURATION_MIGRATION_DSN. No production fallback or application import.
storage/postgres_configuration_store.py provides inactive scoped workflow and policy
operations with mandatory validators, not a full DatabaseManager replacement.
See docs/architecture/ai-52-configuration-migration.md. No CLI/tests/migration run.

AI-52/55 opt-in PostgreSQL Runner source: storage/runner_postgres.py,
runner_postgres_effects.py and companion SQL; optional project extra postgres.
See docs/architecture/ai-52-55-runner-persistence.md. No DATABASE_URL auto-switch,
live migration or startup wiring. Attempts/effects are tenant scoped with RLS,
leases/epochs and conservative UNKNOWN replay fencing. Tests remain unexecuted;
full workflow/policy migration and broker/lifecycle integration are still gates.

AI-51 offline deployment declarations live in governance/deployment_profile.py.
See docs/architecture/ai-51-deployment-contract.md for exact modes, residency
declarations, PostgreSQL target and AI-52/55 ownership. These models neither
activate a deployment nor verify real endpoints, isolation or Air-Gap. No runtime
verification, migrations or startup were performed for this source slice.

The opt-in shared workspace pilot, SQLite installer and Linux Docker prerequisites are documented in docs/architecture/ai-86-shared-workspace-pilot.md. Default mode is off.

AI-55/56 PostgreSQL cleanup intents are implemented in storage/runner_postgres_cleanup.py.
Use exact acknowledged resource UIDs and atomic execution revocation. Preserve
unknown creation/cleanup receipts. REQUEST_ACCEPTED is transport acknowledgement;
process termination and Released require future verified adapter evidence. See
docs/architecture/ai-55-postgres-operation-intents.md. The module remains opt-in.

AI-56 adds explicit Kubernetes cleanup HTTP transport in runner/kubernetes_api.py
and journal-bound dispatch in runner/kubernetes_cleanup.py. Supply the exact HTTPS
server/CA/installation and current token/authorization callbacks. Foreground UID
deletion produces request-acceptance evidence; process/VM termination and Released
need separate verification. Recovery and unknown outcomes fence further dispatch.
Required CI uses only a disposable kind API and suspended Jobs. No active Runner
or production cluster is configured by this implementation.
AI-52/55 artifact persistence is opt-in and inactive: local immutable blobs → manifest commit → fenced environment-head CAS. No default database/startup/workflow changes. See docs/architecture/ai-52-artifact-promotion.md and storage/AGENTS.md for transactional policy, retention and crash boundaries; full production cutover and cluster acceptance remain open.

AI-81 shared workspaces are authorable with a versioned GitHub target and an edit/verify/publish DAG. Runtime admission remains blocked pending the owning lifecycle and publication gates. See docs/architecture/ai-81-shared-workspace.md.

AI-82 adds source-only run workspace ownership, host-local checkout and single-writer lease contracts. The SQLite schema installer is opt-in and unexecuted. See docs/architecture/ai-82-shared-workspace-ownership.md.

AI-83 source-only freeze contract records a generation-bound exact file revision after trusted writer stop proof. Verification receipts and active runtime remain separate.

AI-83 source-only verifier receipts require exact generation/base/digest, trusted process outcome and termination evidence. See docs/architecture/ai-82-shared-workspace-ownership.md.

AI-84 source-only candidate construction uses a verified workspace copy and a private Git index. The publication journal is opt-in and does not dispatch outbound mutations.

AI-84 source-only shared publisher uses create-only branch dispatch, Draft PR creation and exact positive remote reconciliation. Approval-required policy stays fail closed pending revision-bound approval.

AI-87 checks the SDK/CLI pin and requires the official SDK session-init evidence and exact Docker exit. No image, Docker, SDK or provider execution was performed.

AI-88 source-only hosted workspace bindings validate the current writer or verifier reservation on every broker request. Shared DAG dispatch and runtime verification remain pending.

AI-88 synchronous hosted dispatch reuses TaskExecutor and normal finalization; an exact returned attempt and cleanup proof gate freeze and verifier receipt. Runtime admission remains disabled.

Shared workspace dependency-ordered dispatch and final close are wired behind explicit controller injection. Default backend assembly is unchanged. Runtime verification was not performed.

Shared verifier command is an explicit saved argv action. It is tied to the exact frozen revision and uses Docker exit and cleanup evidence under the inactive opt-in controller.

Shared Direct API source dispatch reuses the model worker and sandbox tools, with a bound mount, ambient shell disabled, periodic current policy checks and exact exit/cleanup evidence. No live validation.

Shared publication revalidates the claimed independent approval against exact repository, base, frozen digest and check receipt IDs before dispatch. Source only.

AI-86 shared workspace rollout is opt-in via PLATFORM_SHARED_WORKSPACE_MODE. The server checks a separately installed SQLite layout, private owning-host root and explicit local Docker socket. No schema or live state was changed.

AI-86 reconciliation is explicit and restricted to scoped personal managers on the owning host. The action records remote evidence only.

AI-86 shared Docker launch persists the exact resource identity before start. Recovery retains fences when creation or cleanup cannot be proven. Source only.

AI-86 shared dispatch locks an owning run and stores one durable host/revision admission. Recovery requires a free run lock and exact owner before failing an orphaned RUNNING state. Source only.


Skills discovery retains environment/configured organization paths and repository-local roots; it no longer scans home project folders or named sibling repositories. Generated workflows omit channel_binding without explicit channel_id. Existing operator data is not rewritten.
## Project-file context verification
Project docs/index context uses bounded verified regular files and exact byte-version references, with current authorization/version checks before automatic resolution. Index payload text and symbol labels are not trusted as source content. Security CI selects test_context_file_versions.py; local runtime verification remains unauthorized. Durable provenance/replay is not delivered by this slice.

Interrupted SQLite resource owners can be retired offline with independent
signed cleanup evidence. See [operator recovery](docs/operations-runbook.md#interrupted-resource-owners).
The command never replays work or clears uncertain billing reservations.


Review hardening uses authorization headers for dashboard SSE, scoped conversation clear, host-only cancellation signaling, atomic approval budget checks and fail-closed Kubernetes cleanup decisions. Unknown external effects continue to hold ownership.


Runner deny-all NetworkPolicy and Namespace DELETE admission require a resource-scoped retire permission for the trusted cleanup principal. The namespace controller can finish terminating namespaces. The dedicated Kata fixture grants the additional permissions and exercises the journal-backed cleanup path.


Runner workload manifests now carry the profile's activeDeadlineSeconds in the Pod template. Job duration may be shortened to fit remaining absolute lifetime. The Pod admission binding requires trusted Job-controller creation authority and an immutable Job owner; workload read-back validates exact Pod cap and bounded Job duration.


The optional workflow interruption worker uses PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG for explicit host-owned mTLS trust and pinned monitor key. A fresh v2 nonce and independently signed evidence digest bind every retirement to the current SQLite snapshot. No automatic replay or production activation.
