# CLAUDE.md - Backend Guidelines (FastAPI & Services)

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
requires personal admin scope for audit reads and local support downloads.

[Closed network controls](../docs/closed-network.md) pin broker TLS, database
and identity routes and require signed flow observations. The
[OIDC installation procedure](../docs/installation-oidc.md) covers audited
bootstrap, profile rotation, revocation and temporary recovery.

[AI-61 installation OIDC](../docs/installation-oidc.md) uses an operator-activated
profile, one-time browser state and server-owned account bindings. The SQLite
bootstrap and 15-minute recovery path require an authorized local operator.
PostgreSQL and live IdP qualification remain open.

[Publication recovery](../docs/workspace-publication-recovery.md) documents the
SQLite workspace_effects journal, scoped reconciliation and late draft outcomes.
The [AI-54 benchmark](../docs/internal-model-benchmark.md) defines signed pilot.v2
observations. Passing local fixtures cannot qualify a model.

Use the shared `runtime.file_lock.file_lease` for database-local outbound
channel worker ownership on Linux and Windows. Keep locks held through
dispatch and release them during worker cleanup.

Keep saved tool output behind the workflow step authorization route. Check the finished event and task creation identity on every page request.

Keep runtime session capture bound to the task and agent with a compatible
conversation project. Chat admission may link a task before dispatch, while
runtime capture owns publication of its saved session ID.

The workflow session worker resumes the persisted backend with an exact
claimed input. Hosted costs already booked in the ledger are excluded from
the continuation budget increment. Runtime cleanup receipts gate settlement.

Keep GitHub App signing keys in host-managed organization and connector profiles.
Connector APIs select the credential mode. Repository actions own scoped issuance
after authorization.
Keep GitLab checkout credentials in the deployment profile and run the shared
transport only after exact current and captured workflow authority checks.

Route interactive Slack and GitHub replies from verified provider ingress and
resolve a current linked initiator. An owned Slack thread consumes the event
before generic channel workflow matching. GitHub PR comments use the session
mailbox exclusively.
Keep interactive continuation behind `PLATFORM_WORKFLOW_AGENT_SESSIONS=1`.
Require a current one-time claim and settled turn evidence before advancing
the DAG or treating a waiting execution as safe to cancel.

Keep the durable webhook payload authoritative for resource-scoped queue delivery.
Resource ownership spans approval checkpoints and releases after cleanup evidence.

Keep `script.run` inside the governed repository sandbox. Filter and validate the
JSON result and confirm sandbox cleanup before recording a successful step.

Keep branch expressions scoped to trigger data and dependency ancestors. Persist
skipped work without a task ID and carry skipped step keys in approval checkpoints.

Keep generic MCP connector configuration limited to a deployment-authorized
profile ID. Tool credentials, commands, network locations and fixed arguments
belong to the deployment profile, outside tenant-managed configuration.

Workflow Cron requires a signed-in manager to enable the saved active revision.
Resolve the durable broker capability per poll. At execution, derive the scheduled
input and current actor from SQLite rather than accepting authority from the message.

Workflow execution activity uses an eight-second bounded wait with current
execution authorization on every observation. Keep the activity response limited
to the cursor and active flag. Use the scoped detail API for logs and outputs.
Linked task event counts require the same task scope as execution details.
Step tool replay pages use the same current resource checks and project the
tool activity fields explicitly before serialization.
Older step diagnostics use exclusive `before` pages from the same authorized
task snapshot. Reuse the recent-window event projection and current resource checks.
Anchored history validates the original prefix on each page. Refresh the
execution after a stale-anchor conflict.
Project run dependencies from the authorized execution's captured revision.
Leave the graph unavailable when provenance is missing or conflicts.
Keep the selected-run SSE payload limited to activity snapshots. Reuse scoped
execution detail reads for diagnostics and recheck authorization on every observation.
Workflow cancellation and rerun require current operator scope. Execution list
rows and detail use the same eligibility projection. Use persisted
queued-state admission and a fresh run identity for reruns.
Active cancellation requests fence new admissions and await owner confirmation.
Cancellation acknowledgement persists taskless rows for the unadmitted steps.

Chat history synchronization is conversation-task-specific; opening a new tab cannot
copy every prior agent task into its unbound transcript before identity capture.

Public task delegation reuses the current principal/project guard before passing a
new prompt to the engine; an actor must not borrow a parent's frozen identity.

Chat creation/resumption/link/activation uses require_task_principal and fresh Actor;
new task capture reuses bind_task_context. Never relabel an existing task or adopt an
unbound model session/transcript. Select the conversation task before pending questions;
do not resolve arbitrary agent-wide questions. Check actual runtime acceptance before
success writes/events, and let runtime own status. See chat/AGENTS.md and the context
contract. No local runtime verification or operator database changes were performed.

Normal task creation persists a server-generated queued run and immutable authenticated
read identity before dispatch. Direct runtime receives that exact task_id. Queue and
runtime dispatch failures retain the binding and mark the prepared row failed with a
sanitized error/ended_at. Unavailable runtime capability is resolved before creation.
Use current Actor/Resources under writer-lock admission; never trust caller initiator
fields or queued principal metadata. See ../../docs/runtime-project-context.md.

Runtime clarification uses server-bound current project reads. Reuse personal
Actor/Resources policy under the frozen workflow department; never infer a user
from agent/task prose or a cached role. Shared HTTP/runtime memory predicates live
in governance.memory_access. See ../../docs/runtime-project-context.md.

Local Git discovery uses only explicit server PLATFORM_LOCAL_GIT_ROOT. Repository
report generation rejects missing/blank target_repo with HTTP400. Example identities
and paths stay generic; the API guide owns precise contracts.

Quarantine list and mutation APIs use a consistent boolean state representation.

Memory writes validate explicit empty author IDs before persistence; event streams
recheck the selected department even for source-free org-wide memory events.
Scoped PR audit projection preserves review_requirement_satisfied and review_exemption,
separate from observed review_approved. The dashboard uses the explicit policy fact
with a nullish legacy fallback; CI, current provider identity and all blockers remain required.

This document provides developer guidelines, operational invariants, and coding standards for developing backend services within `backend/`, `persistence.py`, `workflows/`, and `orchestration/`.

---

## 🚀 Quick Commands

* **Run Entire Test Suite**: `pytest tests/ -v`
* **Run Specific Test File**: `pytest tests/<test_file>.py -v`
* **Run Server (Dev)**: `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`
* **Health Check**: `curl http://localhost:8000/health`

---

## 🏗️ Architecture & Core Principles

* **Framework**: FastAPI (Python 3.10+) with asynchronous endpoints (`async def`) and Pydantic v2 schemas.
* **Database & Self-Healing Persistence**:
  * Managed by `DatabaseManager` in `persistence.py` using SQLite3 with Write-Ahead Logging (`PRAGMA journal_mode = WAL;`) and busy timeout (`busy_timeout = 5000;`).
  * **Self-Healing Connection**: `_get_connection()` automatically recreates parent directories and initializes the database schema if the DB file was deleted or unmounted at runtime.
  * **Orphaned Record Claiming**: `claim_orphaned_records(org_id)` automatically claims unassigned legacy records (`organization_id IS NULL`) for newly registered organizations or during single-tenant migrations.
* **Security & Authentication**:
  * Pure standard-library HS256 JWT tokens and PBKDF2 password hashing in `backend/security/tokens.py`.
  * Multi-tenant scope resolution in `backend/security/auth.py` (`get_authorized_scope`, `get_current_org_id`, `require_org_admin`, `get_current_user_optional`, `X-Department-ID`).
  * IP-based sliding window rate limiter (`RateLimiterMiddleware`, 2000 req/min, exempting `OPTIONS`, `/health`, `/docs`, and `/api/v1/events/stream`).
* **Zero Mocks Policy**: All integration tests in `tests/` execute against real SQLite databases and real FastAPI `TestClient`/`httpx.AsyncClient` instances. Do NOT introduce synthetic mock adapters that bypass real execution.
* **Centralized Import Bridge**: `backend/dependencies.py` is the single authorized location to initialize dependencies and root-level imports. Never insert `sys.path.append` into router files.
* **Lifespan Management**: `backend/main.py` uses `@asynccontextmanager async def lifespan(app: FastAPI)` to initialize singleton background workers (CronSchedulerEngine, EventService) on startup and shut them down gracefully.

---

## 📁 Directory Structure

```

├── backend/
│   ├── api/
│   │   ├── organizations.py # Multi-tenant orgs, departments, budgets, bulk invites, plugin settings
│   │   ├── mcp.py           # MCP catalog, connectors, live repo discovery, multi-channel arrays, test dispatch
│   │   ├── skills.py        # Strict Local vs Git plugin scanning, zero-clone GitHub REST API, empty paths
│   │   ├── workflows.py     # Playbook generator, YAML/JSON conversion, dedicated wf-agents, channel bindings
│   │   ├── agents.py        # Org & department-scoped agent CRUD, hierarchies, and configurations
│   │   ├── tasks.py         # Org-scoped task execution, run histories, and lifecycle updates
│   │   ├── projects.py      # Org-scoped projects, workspaces, and Git integration settings
│   │   ├── filesystem.py    # Local directory explorer and project type detection
│   │   ├── models.py        # Model catalogue and capability tiers endpoint
│   │   ├── runtimes.py      # Active runtime configuration endpoints
│   │   ├── templates.py     # Pre-configured agent blueprints and archetypes
│   │   └── audit.py         # Security and audit log endpoints
│   ├── security/            # Tokens (HS256/PBKDF2), Auth, RateLimiter, CorrelationId, Error Handlers
│   ├── teams/               # Multi-Agent Teams router & coordination (see teams/AGENTS.md)
│   ├── messages/            # Agent-to-Agent (A2A) messaging router (see messages/AGENTS.md)
│   ├── scheduler/           # Headless CronSchedulerEngine background polling worker
│   ├── memory/              # Project Shared Memory & Knowledge Base (ADRs, conventions)
│   ├── chat/                # Real-time interactive agent mini-chat drawer
│   ├── events/              # EventBus pub/sub, SQLite event store, persistent SSE stream
│   ├── approvals/           # Supervisor escalation and human-in-the-loop approvals
│   ├── war_room/            # Deliberation councils, multi-agent debates, and consensus synthesis
│   ├── dependencies.py      # Centralized dependency injection bridge
│   └── main.py              # FastAPI application entrypoint & lifespan
├── orchestration/           # HierarchyValidator, OrchestrationEngine, SupervisorResolver, MCP checks
├── workflows/               # WorkflowParser (YAML/JSON), SandboxManager, WorkflowEngine (DAG + Budgets)
├── runtime/                 # RuntimeAdapter protocol, RuntimeRegistry, ModelPolicyResolver, MODEL_CATALOG
├── persistence.py           # DatabaseManager (SQLite schema, self-healing, migrations, CRUD)
└── tests/                   # Automated test suites (zero mocks, real SQLite)
```

---

## 📐 Invariant Rules & Coding Conventions

1. **Pydantic v2 Compatibility**:
   * Always use `.model_dump()` instead of deprecated `.dict()`.
   * Use `ConfigDict(from_attributes=True)` instead of `class Config: from_attributes = True`.
   * For list validations, use `Field(..., min_length=1)` instead of deprecated `min_items=1`.
2. **Subprocess & Execution Safety**:
   * In `runtime_adapter.py`, `start_task` is non-blocking (spawns daemon threads for output reading).
   * Always capture `session_id` from Claude stream-json events to support multi-turn continuation with `--resume <session_id>`.
   * If a task result contains an unresolved question or missing parameters, transition to `TaskStatus.WAITING_INPUT` and invoke `SupervisorResolver`—do NOT mark as `COMPLETED`.
3. **Database Transactions & Foreign Keys**:
   * SQLite enforces `PRAGMA foreign_keys = ON;`.
   * Always wrap transactional blocks with `with self._get_connection() as conn:`.
   * When creating records referencing `agents(id)` or `task_runs(run_id)`, ensure parent entities exist first.
4. **Events & EventBus**:
   * Publish events through `EventBus.publish(PlatformEvent(...))`.
   * Always supply `event_id=f"evt_{datetime.now().timestamp()}"`, `event_type`, and appropriate payloads.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any backend logic, API router endpoint, database model, security rule, or workflow behavior is modified, the developer or agent **MUST** update the corresponding `AGENTS.md` (and `CLAUDE.md`) in the same commit. Keeping documentation in absolute parity with the codebase is a mandatory system invariant.

## Refactor boundaries
`storage/` owns SQL, records and connections; persistence.py is its compatibility facade. Optional routers are registered by router_registry.py, availability belongs to capabilities.py, and service wiring belongs in dependencies.py. Domain/storage modules must not import the global container. Owned source files stay at most 500 physical lines. Under the current user instruction do not run tests, build, lint, type checks, startup or inference. Source review is authorized and is not runtime verification.
### Workflow playground contracts
The tool-free playground endpoint returns 202 and runs locally via BackgroundTasks, not RabbitMQ. Keep its fresh IDs/hash namespace and capability check; never fall back to ordinary unrestricted execution. Execution detail includes step_runs and enforces workflow scope. Run isolated contract tests with `.venv/bin/python -m pytest --noconftest tests/test_workflow_playground.py -q`; the shared conftest resets the default application database and is intentionally not loaded for this suite. Real model inference is a separate smoke check, not covered by these tests.

Tool-free playgrounds skip connector-grant prechecks for declared MCP dependencies, while ordinary runs still reject ungranted connectors. Do not grant production connector access to make a tool-free exercise runnable. The playground contract suite covers workflow and step declarations for both modes.

Execution detail now exposes persisted runtime diagnostics per step (last 500 events), under the same workflow tenant/department scope. Step log rows are created before runtime launch and finalized in place. Runtime stdout/stderr regression checks use real local subprocesses and require no provider calls. The standalone logs route is `/workflows/:workflowId/logs`.

Workflow origin is computed from workflow_step_runs plus recursive task lineage. Do not mark a shared agent as workflow-only to isolate a particular run. Task snapshot scope and SSE payload origin must agree. Origin tests run against isolated real SQLite/FastAPI with --noconftest. Plugin scan refresh=true explicitly bypasses the Git tree scan cache; source edits and manual refresh must invalidate client cache.

### Workflow update invariants
Workflow updates and history inserts must share one transaction. Use exclude_unset request data to preserve omitted settings, allow explicit clearing of nullable fields, and reject tenant reassignment. expected_revision mismatches return 409 with drafts retained in the client. Workflow YAML/JSON conversion must validate DAGs while preserving unknown extension fields and metadata. Schema migration captures a single legacy baseline; do not claim earlier history exists. Tests are in test_workflow_revisions.py and run with --noconftest.

### Authoring foundation security contract
The new WorkflowAssistantService is the common backend for future chat/MCP clients. It must reload the ACTIVE user and database department membership rather than accepting JWT role/department lists as fallback permission. Never expose raw connector configuration, schemas containing credentials, system prompts or anonymous/global resources in its catalog. Channels/repositories require explicit allowed_channels/allowed_repos list entries; default or discovered resources are not approval. Skills are restricted to registered organization-project skills explicitly assigned to the selected agent. Client scopes only reduce database permissions. Drafts are separate, non-executable records; do not publish or activate them from validation/save operations. See workflow_assistant/AGENTS.md for exact routes/state/schema.

## Workflow Assistant model generation
Authoring generation uses 202 BackgroundTasks plus persisted polling state, not agent dispatch or RabbitMQ. Keep per-department serialization, bounded context, timeout/cancel/expiry, fresh DB authorization, strict output validation and explicit revision-checked saves. Tests: test_workflow_assistant_generation.py with --noconftest. Never execute provider calls under a SQLite write transaction.

Workflow Assistant clarification must resolve internal IDs from the authorized catalog. Empty-catalog guidance must distinguish missing department grants from missing organization installation; never auto-grant access or infer approval from default_repo. generation.py normalizes internal-ID requests into localized setup guidance before validation/persistence.

## Model-only YAML authoring and internal MCP
Model-only authoring must not load/save a planning agent. Use the current runtime's model/provider allowlist and the shared native workflow schema/graph validator. MCP exposes only bound catalog/schema/YAML validation; a mode-0600 context file delegates the current authenticated job/workspace, never credentials or identity supplied by the model. Recheck live rights/job expiry on each call and independently validate final output. Require a validation_id scoped to the current generation and verify the stored canonical candidate hash; never accept rewritten final YAML in place of the candidate. No automatic access grant, native connector execution or publication is permitted.

Master integration retains modular dependencies and isolated lifecycle. queue_lifecycle owns broker/worker shutdown; workflow_wiring owns firewall and ChatOps adapters. Source-only merge review: do not infer passing builds/tests from conflict resolution.

Keep queue-api (HTTP monitoring) separate from queue (transport) and queue-worker (consumers). Broker initialization failure must not hide its status endpoint; transport-dependent mutations must still reject unavailable dispatch.

## Workflow chat development contract
The new chat uses current database user status, role and department membership, not JWT role alone. Its catalog must never contain connector configuration/credentials or treat remote discovery as authorization. Revalidate structured agent/repository/channel/tool references and DAG/cron at creation. Shared persist_workflow accepts internal stable workflow_id/initially_active options; generic creation retains its active default. Generation never invokes integrations. Review tests in test_workflow_chat.py with --noconftest only when the user authorizes execution.

Manual execution can explicitly use process-local background dispatch (use_queue=false&background=true) without RabbitMQ. Do not turn queue 503 into an implicit retry: acceptance can be ambiguous and replay could duplicate external actions. The original synchronous API path and queue default remain compatible.

Governed connectors use fixed vendor endpoints and a backend-only task scope, not arbitrary model-supplied URLs/configuration. Never enable shell/file tools in connector-backed workflow steps or treat remote content as supervisor commands. Discovery cannot grant permissions or invent channels. Telegram/Slack discovery for configuration is current-DB ORG_ADMIN-only; workflow runtime checks current department/agent/user policy independently. No live integration verification was authorized.

Manual channel testing uses exact saved tenant connector/allowlist checks and persisted active administrator authorization. It uses the strict acknowledged channel adapter, never legacy alias resolution; no test message was sent during implementation.

Telegram provider rejection diagnostics are fixed allowlisted messages. Never expose raw response bodies or token-bearing endpoint paths when reporting channel-test errors.

Bot-to-bot and conversation-not-started Telegram rejections have separate safe setup hints; diagnose the saved receiving target independently of the sender token. No live calls were performed.

Notification adapter safe ToolAccessError details must survive audit and execution-warning persistence; unexpected exceptions remain redacted. Historical generic failures do not establish provider rejection versus uncertain outcome.

Explicit workflow channel actions deliver predecessor output through the governed executor, without model inference. Preserve scoped checks and receipt requirements. Chat generation may specify send_output_of; validation requires an explicit source dependency and one channel resource.

Workflow chat channel_labels is a presentation projection limited to authorized IDs, with no credentials; never accept a label as delivery authorization or replace canonical channel_id with it.

Workflow skill injection passes the workflow organization to get_skill_context. Full skill contents resolve against current configured plugin source; missing skills fail rather than silently dropping an instruction. No runtime verification performed.

Workflow skills are shared at the root, inherited by all AI steps; preserve legacy step assignments through promotion. Deterministic channel actions skip skill content entirely. No runtime verification was performed.

Workflow chat may plan __workflow_runner__, which is materialized as a real tenant/department-scoped runner only on explicit creation. Do not treat planned agents as existing runtime records, bypass current grants, or persist the sentinel ID. Runner provisioning failure is503 and prevents workflow persistence.

Both AI and manual new-workflow authoring may explicitly select the planned runner; saved step assignments must reference the actual generated runner ID. Runtime creation based on inferred missing capabilities is not implemented by this UI correction.

Governed channel sends and workflow notifications share lossless bounded multipart delivery. Preserve per-part authorization, aggregate acknowledged receipts and failed/unknown no-retry claims. No live verification performed.

The local launcher now supports repository-root .env without an eager backend.main import. To use a direct Uvicorn command, pass --env-file with the correct path; environment exports take precedence. This configuration repair was not startup-tested.


Workflow pricing display uses additive cost_summary on execution list/detail and step/session projections, not a zero fallback. Preserve API_KEY cost_source for budget accounting and existing scope checks before querying linked task events. No runtime checks performed.


For PR authoring preserve typed workspace and required_outcome, current explicit grants, exact repository IDs and confirmed inactive creation. Do not use read-only activity tools as a substitute for a coding workspace. No runtime checks performed.


Repository readiness projection must stay configuration-only and credential-free; catalog reads must not start Docker or create grants. Existing current-DB role/department authorization still governs the context. No runtime verification performed.


Lifecycle notifications belong to metadata.channel_binding, with typed mode validation and current per-send authorization. Preserve explicit channel actions for actual business deliverables; do not model progress messages as DAG stages. No tests or live execution performed.

Organization runtime configuration is now tenant-scoped and credentials are AES-GCM encrypted using PLATFORM_SECRETS_KEY. Re-enter keys per organization; globals are not fallback or auto-migration sources. Runtime management rechecks active database identity/current admin role. Refer to docs/organization-provider-credentials.md. Runtime verification remains prohibited and was not performed.

Workflow settings expose source-only execution engine metadata independently of provider credentials. Non-direct engines are pending and fail execution admission; no fallback or CLI authentication is enabled. Existing settings authorization/revision/audit applies. See docs/execution-backends.md. No runtime verification performed.

The hosted SDK broker exposes no host TCP or public FastAPI route. Private Unix HTTP accepts only run-bound /authorize and /v1/messages, with current policy and durable budget holds. Available source integration is not deployment verification; see docs/claude-hosted.md. No runtime verification performed.

Anthropic Message Threads is an optional organization setting on the existing runtime selection API, disabled by default. Preserve existing authorization and atomic save; do not interpret server-thread retention as local session persistence. See docs/anthropic-message-threads.md. No runtime verification performed.


Auth session department lists are selectable UI context: ORG_ADMIN sees the current
organization's full department list via _session_departments; other users see memberships.
Keep JWT department roles membership-based and never create memberships just to populate
the header selector. New department creation is reflected by the existing profile refresh.
No local runtime verification performed.


Current database users, organization and department memberships govern all protected routes;
JWT role claims are not authorization. All HTTP routers use the central reviewed endpoint
inventory plus pre-side-effect admission and response scoping. Keep direct-ID, nested payload,
secret, conversation, memory and selected-department checks intact. No automatic orphan
claiming on auth. Organization roles do not authorize broker/host-wide operations. Exact
contracts/limitations: docs/access-control-audit.md. No local runtime verification performed.


Workflow approval POSTs must preserve the current personal manager/admin identity check, atomic decision claim and repeated current-policy checks. Keep Telegram callbacks disabled until a separate verified user-binding transport exists; links alone never authorize a decision. See docs/workflow-pr-approvals.md.


Follow the AI-15 governance ADR for future adapter/action/event/approval work. Connector metadata cannot install executable code; action approval cannot create a missing grant. Keep actor/resource checks central and repeated, channel send/trigger/approval separate, and unknown external writes non-retryable until reconciled. P00 documentation is not a schema migration or authorization to enable legacy callbacks.

AI-16: use governance.policy.decide for shared policy intersections and governance.enforcement.require_capability for persisted execution admission. Never treat explanatory decisions/catalog results as execution grants or accept client actor/approval/frozen-policy authority. Policy write validation runs inside the CAS transaction; managers append restrictions only. Exact API and migration contracts: docs/architecture/capability-policy-v1.md. Verification here is isolated HTTP/SQLite only.

AI-16 destination regression: workflow chat validates channel-only Destination objects without repository/tool fields, then checks exact channel delivery policy and notification-agent permissions. API-only saved-preview tests cover allowed and denied channels on the same connector, with zero executions or sends.

AI-18: generic policy decisions are explanatory; actual dispatch still intersects persisted execution/step scopes, task/run lifetime, current/captured policies, adapter preconditions and required authenticated approval/receipts. Do not trust stale JWT roles, caller-selected actors, channel messages or model claims. Preserve explicit manager restriction-only editing, full-document CAS and immutable revision history. Exact source contracts: docs/architecture/p01-governance-api.md; contributor authority limits: docs/architecture/p01-policy-algebra.md. No tests/startup/provider calls are authorized by these documentation instructions.

AI-19: do not expose merge as a model tool or accept an APPROVE review event as human consent. Existing governance/API admission remains current-DB scoped; descriptor dependencies are real permission intersections, not informational hints. Approval receipts identify the persisted personal approver separately from the execution agent/provider credential. See docs/github-pr-governance.md. No provider success-path verification is claimed.


## AI-20 PR scopes and evidence
AI-20 execution details expose historical pr_evidence through the existing authorized run-detail route. Preserve workflow_pr_evidence allowlists and task/agent/tenant matching; never expose arbitrary stored audit arguments/results or promote model prose to proof. No new mutation/permission/approval endpoint.

Skill catalogs, content and runtime injection use the same source resolver. Workflow reliability aggregates persisted terminal production outcomes under the caller’s selected scope.

The reliability API normalizes explicit offsets, legacy local ISO timestamps and SQLite UTC timestamps before filtering.

Approval history projects scoped persisted records without changing decision authority.

Interactive approval provenance uses recorded callback and decision state in the scoped list API.

Workflow execution audit reads use the existing authorized execution endpoint. Card recovery exposes stalled sends for manual reconciliation.

Terminal PR gates use a separate persistent approval ID per subject in the same execution. Keep dashboard decisions fenced to the displayed ID, preserve merge receipts across later failures, and update the original Telegram card before slow provider work when delivery permits it.

Slack approval delivery uses the common durable approval authority and separately verified interactive ingress. Provider response URLs are not used.

Slack Socket Mode uses the Slack-issued TLS socket URL, rejects WebSocket redirects, and keeps socket endpoints and tokens out of logs. Preserve acknowledgment after storage/admission checks.

Channel classifier calls require deterministic eligibility, live lease and department budget reservation. Keep untrusted message data out of status, logs and authority fields.

## AI-51/52/55 PostgreSQL migration source
Opt-in PostgreSQL ownership/effect journals and configuration/history import are
implemented under storage. Version2 execution history is archive-only with
replay denial. No DATABASE_URL auto-switch, active backend, database migration or
runtime verification. Exact contracts: docs/architecture/ai-52-configuration-migration.md
and docs/architecture/ai-52-execution-history-migration.md at repository root.
Production dashboard build and typecheck passed; backend tests remain unexecuted.

## Checkpoint mode implementation
Keep params.dag_approval.mode explicit: CONTINUATION allows eligible self/author
confirmation; INDEPENDENT (also legacy default) excludes both. Never infer authority
from the selected mode. Chat compilation preserves it, protected exact GitHub write
gates require INDEPENDENT, and existing waiting policy_json is immutable. Verify
actual FastAPI/SQLite and provider callback paths without model/provider calls.


## Scoped ingress verification
For explicitly scoped operational verification, consume_one accepts event_id and does not fall through to another pending ingress event. Default global worker behavior is unchanged. Always establish external authorization separately; this selector creates none.

Shared workspace authoring, admission, execution evidence and terminal recovery use the scoped Workflow API. See api/AGENTS.md.

Preserve separate workflow authoring and activation permissions. The initially_active create field can opt out of startup activation and the existing role check still forces inactive creation when required.

Keep AI-81 shared target checks on definition, department and explicit activation updates. A revoked grant must not prevent deactivation.

AI-58 project-memory HTTP list/context/create/delete checks all declared task-source
IDs through current Actor/Resources and exact project binding. EventScope repeats
these checks for memory.created replay/live events. Unscoped runtime memory listing
omits task-sourced items. Source-free legacy project sharing remains available.
Source metadata and historical events are preserved; unsupported identities fail
closed. Automatic lineage and initiator-aware runtime injection remain separate work.

AI-65 memory quarantine/restore requires a personal active org admin, strict expected
revision and categorical reasons. State and content-free audit share one transaction.
Default contexts/runtime listings/events exclude quarantine. Admin review listing
retains source checks. Blind isolation returns metadata only; restoration rechecks
source access under the write lock. Source/content/history is retained. See the
memory guide for the single-record scope and remaining descendant/snapshot work.
## Versioned runtime file references
Runtime project reads revalidate exact file-byte hashes and canonical project binding alongside current personal project access before automatic answer admission. The reader task cannot authorize its own waiting result. No routes/schema change; real file/SQLite/supervisor cases run in GitHub security CI, with no local runtime execution.

Workflow branch discovery and evidence-bound PR diffs use current personal
sessions and fixed GitHub transport. See [the API contracts](api/AGENTS.md#repository-browsing-for-workflows).

Workflow PR impact uses signed connector delivery or an authorized
reconciliation. Both retain current execution and connector scope. Automatic
candidate selection runs inside an explicit repository-read reconciliation.
The Cron impact task shares that protocol and checks the original initiator
before each provider read and before settlement.

Online Evaluation grades saved production run revisions and checks the
individual execution's current access on every model admission and score write.
The manual sample limit counts new judgments. Existing claims prevent
duplicate dispatch and allow the sampler to reach older runs.
[Evaluation](../../docs/workflow-online-evaluation.md)
Automatic jobs require current operator authority for the original personal
initiator and a matching enabled rubric policy.
[Impact](../../docs/workflow-impact.md)


Chat clear requires conversation_id and current task/project authority. Events review every task-bearing event, sanitize frames and close revoked idle connections. Workflow rerun shares the normal execution preflight.


The opt-in interruption scheduler polls consumed resource owners in batches of four every minute. It fetches bounded private mTLS observations and settles exact, fresh evidence only through the current SQLite connection.


Global event authorization now refreshes once per event and reuses the current task/project/agent resource cache within that event. Existing revocation checks and frame sanitization remain in place.
