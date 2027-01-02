# AGENTS.md - Backend Architecture & Service Guide

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
GET and POST /api/v1/workflows/executions/{execution_id}/approvals/{step_key} require personal operator scope and an exact current reviewer role. Votes bind evidence_sha256.

The pilot
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
requires personal admin scope for audit reads and local support downloads.

Slack Socket Mode and Telegram polling use the shared cross-platform
`runtime.file_lock.file_lease` on their existing database-local lock paths.
Slack retains its nonblocking lease until worker shutdown; Telegram retains
its lease for one poll. A busy lease skips competing dispatch on Linux and
Windows.

Runtime wiring captures session IDs through the shared storage helper using
the run's task, agent and project binding. An active tab for a different task
does not receive the session ID. Chat dispatch leaves captured IDs to the runtime.

`workflow_session_worker` polls durable Slack and GitHub input and turn receipts every
second while `PLATFORM_WORKFLOW_AGENT_SESSIONS=1`. Lifespan owns its stop signal.
The queue handler returns once an interactive run reaches `WAITING_INPUT`.
The continuation worker requires the persisted claimant and current binding
before resuming the saved Direct API or Claude Hosted engine, or restoring a
completed DAG checkpoint. Its budget check excludes costs already booked in
the hosted ledger for that execution.

Workflow script steps dispatch through the repository sandbox instead of a model
backend. They use existing workflow execution and checkout authorization.

The scheduler resolves the workflow queue publisher during each poll, after the
queue reports durable readiness. Existing agent task schedules keep their own path.

runtime_wiring injects a server-owned runtime_project_reads provider into supervisor
resolution. It resolves persisted execution initiators and current policy, never
model identity arguments. HTTP memory predicates are shared with runtime through
governance.memory_access; routes and status contracts remain compatible.

AI-65 memory quarantine/restore uses personal-admin scoped endpoints, transactional
revision checks and audit. Optional-memory fallback routing now includes both review
paths so unavailable capability returns its existing explicit failure response.
Exact routes/models and context filtering are documented in memory/AGENTS.md.

## 1. Service Identity & Mission
The **Backend Service** (`backend/` and `persistence.py`) forms the core server application for the AI Agents Platform. Built on FastAPI and SQLite (WAL mode), it coordinates multi-tenant organization administration, department budgeting guardrails, Model Context Protocol (MCP) integrations, plugin skill discovery, agent task execution, and real-time event distribution.

---

## 2. Core Architecture & Modules

### 1. REST API Layer (`backend/api/`)
* **Organizations (`organizations.py`)**: Multi-tenant organization CRUD, department budgets with `HARD_STOP` policy, bulk member invitations with domain validation, role assignments (`ORG_ADMIN`, `MANAGER`, `OPERATOR`, `MEMBER`), and organization plugin settings (`plugins_source_mode`, `plugins_local_path`, `plugins_git_repo`).
* **MCP Hub (`mcp.py`)**: Catalog of standard MCP servers (`CATALOG_MCP_SERVERS`), connector configuration with credential masking, live GitHub/GitLab remote repository discovery across public and private repos (`/discover-resources`), multi-channel destination arrays (`allowed_channels`) for Slack and Telegram, live test dispatches (`/test-channel-message`), and department-level tool whitelisting.
* **Plugins & Skills (`skills.py`)**: Strict separation between local folder scanning and remote Git repository scanning, empty path safety (clean 0 skills without fallback), and 100% in-memory zero-clone GitHub REST API tree/blob scanning (`_scan_git_repo_via_api`, `_GIT_TREE_SCAN_CACHE`).
* **Workflows (`workflows.py`)**: Declarative YAML/JSON playbooks, AI playbook generator (`/generate`), format conversion (`/convert-format`), automatic dedicated runner agent provisioning (`wf-agent-{id}`), and Slack/Telegram channel bindings (`/{workflow_id}/channel-binding`).
* **Agents (`agents.py`)**: Organization- and department-scoped agent configurations, role archetypes, and reporting hierarchy trees.
* **Tasks (`tasks.py`)**: Agent task run lifecycle, execution logs, token usage, cost tracking, and multi-turn state resumption.
* **Projects & Filesystem (`projects.py`, `filesystem.py`)**: Project workspace settings and local directory browsing with automatic project type detection.

### 2. Security & Identity Layer (`backend/security/`)
* **Pure HS256 JWT & PBKDF2 (`tokens.py`)**: Zero-external-dependency security provider using Python standard library `hmac`, `hashlib`, and `secrets`. Generates and verifies signed HS256 tokens and handles salted PBKDF2 password hashes.
* **Authentication & Scoping (`auth.py`)**: Enforces authentication via Bearer JWT or API key (`authenticate_request`). Resolves multi-tenant scopes (`get_authorized_scope`, `get_current_org_id`), enforces role requirements (`require_org_admin`), and respects active department overrides via `X-Department-ID` header.
* **Rate Limiting (`rate_limiter.py`)**: In-memory sliding window rate limiter (`RateLimiterMiddleware`, default 2000 req/min) exempting `OPTIONS` requests, health checks, docs, and the live SSE stream (`/api/v1/events/stream`).
* **Tracing & Errors (`correlation.py`, `errors.py`)**: Injects unique `X-Correlation-ID` into all requests and logs; masks internal stack traces in structured HTTP error responses.

### 3. Persistence & Database Management (`persistence.py`)
* **Self-Healing Connection (`_get_connection()`)**: SQLite connection manager that automatically recreates directory paths and initializes database schema if the SQLite file was removed or unmounted at runtime.
* **Orphaned Record Claiming (`claim_orphaned_records()`)**: Automatically reassigns legacy or unattached records (`organization_id IS NULL`) to a registered tenant organization.
* **Concurrency & Safety**: Enforces Write-Ahead Logging (`PRAGMA journal_mode = WAL;`), foreign key constraints (`PRAGMA foreign_keys = ON;`), and a 5000ms busy timeout (`PRAGMA busy_timeout = 5000;`).

### 4. Background Workers & Real-Time Streams
* **Cron Engine (`backend/scheduler/`)**: Headless background worker that periodically polls for due cron jobs and dispatches agent task runs.
* **Event Service & SSE (`backend/events/`)**: In-memory `EventBus` pub/sub and persistent SQLite event store exposed via standard Server-Sent Events (`/api/v1/events/stream`).

---

## 3. Interfaces & Dependency Wiring

All service singletons and dependencies are wired cleanly through `backend/dependencies.py`:
```python
from backend.dependencies import (
    get_db_manager,
    get_runtime_adapter,
    get_orchestration_engine,
    get_event_service,
    get_event_bus,
    get_model_policy_resolver,
)
```

Application startup and graceful shutdown are managed in `backend/main.py`:
```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_services()      # Starts CronSchedulerEngine and EventService
    yield
    await shutdown_services()  # Stops background loops and releases connections
```

---

## 4. Invariant Rules & Guardrails

1. **Zero Mocks**: Integration tests run exclusively against real SQLite databases and FastAPI endpoints.
2. **Multi-Tenant Isolation**: Queries and writes for projects, agents, tasks, and workflows must respect `organization_id` and authorized `department_ids`.
3. **Pydantic v2 Standard**: Schema models must use `.model_dump()` and `ConfigDict(from_attributes=True)`.
4. **Resumable State**: Agent tasks that require clarification or hit approval gates must transition to `WAITING_INPUT` or `PENDING_APPROVAL` with `session_id` captured, never concluding prematurely as `COMPLETED`.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any backend logic, API route, database schema, security policy, or background worker behavior is modified, the developer or agent **MUST** update the corresponding directory's `AGENTS.md` (and `CLAUDE.md` where applicable) in the **SAME task/commit**. Unsynchronized code changes are strictly prohibited.

## Modular composition and capability availability
`router_registry.py` owns router descriptors and imports optional implementations independently. `PLATFORM_DISABLED_CAPABILITIES` is a comma-separated list of descriptor/service names. Disabled optional routers are not imported. Import failures are logged server-side and exposed as sanitized HTTP 503 responses with detail `{code: CAPABILITY_UNAVAILABLE, capability: name}`. Shared project-memory and auth-audit prefixes use specific fallback paths to avoid masking unrelated routes. Organizations/authentication remain required core. Existing route prefixes remain unchanged, including memory under `/api/v1/projects`.

`capabilities.py` separates availability (DISABLED, STARTING, READY, DEGRADED, UNAVAILABLE, STOPPING) from task states. Authenticated GET `/api/v1/capabilities` returns `{capabilities: {name: {state, reason}}}` without exception details or credentials. GET `/health` retains process-liveness semantics, not database/provider readiness.

`dependencies.py` is the composition root. Required storage readiness precedes independent optional runtime, orchestration, scheduler, intelligence and teams startup. Failed optional initialization does not abort unrelated startup; getters return explicit 503 rather than fake execution. Concrete compatibility exports load on demand. Scheduler shutdown is isolated; remaining background tasks are cancelled even if shutdown fails. This in-process separation does not isolate process crashes or memory exhaustion.

[Storage](../storage/AGENTS.md) owns SQL, records and connections. `persistence.py` retains record exports, DatabaseManager and db_manager. Repository bound methods are resolved through an explicit legacy ownership map; class-level introspection differs, as documented in the storage guide.

### Lifecycle and read availability refinements
Scheduler router availability is distinct from scheduler-worker; teams router availability is distinct from team-coordinator. Unavailable runtime does not hide persisted task reads or stored schedule administration. Team creation/synthesis no longer constructs an unused orchestration dependency; dispatch obtains a runtime callable only when needed. Notification imports fail independently of workflow execution. Shutdown cancels known runtime runs, closes subscriber queues, releases the loaded indexer, clears service singletons and unregisters the runtime. STARTING/READY describe initialized adapters, not proven provider connectivity.

GET /health/ready returns HTTP 200 `{status: ready}` after a required SQLite connection responds to SELECT 1; it returns 503 `{status: unavailable}` on failure. Core event primitives are required infrastructure even if the optional events HTTP router is disabled. Organizations is required and cannot be disabled through configuration. Runtime wiring injects database/configuration, session persistence, event/chat publication and supervisor/intelligence callbacks. If orchestration is unavailable, clarification is persisted for HUMAN_OPERATOR and the task remains WAITING_INPUT.

get_skill_context is the composition adapter for required step/runtime skill enrichment; it enforces skills capability availability before loading skills_service. Workflow and runtime implementations receive this callback instead of importing that optional service directly.
## Workflow revision persistence
SQLite `workflows.revision INTEGER NOT NULL DEFAULT 1` tracks the current configuration. `workflow_revisions` has `(workflow_id TEXT, revision INTEGER)` as composite primary key, snapshot_json TEXT, changed_fields_json TEXT, actor_id TEXT nullable, actor_label TEXT, change_summary TEXT nullable, and created_at TEXT. workflow_id references workflows(id) ON DELETE CASCADE. Snapshot fields are name, description, department_id, definition_json, webhook_enabled, cron_expression, is_active, organization_id; webhook tokens are excluded. Creation records v1. Initialization captures the current saved state of legacy workflows once, without reconstructing older edits. `update_workflow` reads/checks/writes/appends under BEGIN IMMEDIATE; no-op writes do not add versions; expected_revision mismatch raises WorkflowRevisionConflict. Explicit null clears description/department_id/cron_expression, while omitted keys remain unchanged. Revision rows are append-only through application APIs and retained for the workflow lifetime, not a tamper-proof audit archive.

## Retired Workflow Assistant
The standalone workflow_assistant module, /api/v1/workflow-assistant routes, internal MCP authoring server and assistant draft/generation tables were removed on2026-10-31. They are not active APIs or schema contracts. Current creation is the governed Workflows chat; see [workflow chat](../../docs/workflow-chat.md) and the REST API guide. Do not recreate the removed service from historical design notes.

## Master merge adapters
router_registry registers optional queue (/api/v1/queue); the `/api/v1/workflow-assistant` descriptor has been removed from `ROUTERS` in `router_registry.py` (2026-10-31). queue_lifecycle starts/stops queue and queue-worker independently; required-core readiness is unaffected by failure. workflow_wiring binds firewall prompt checks, sanitized output and tenant-scoped optional ChatOps to injected workflow callbacks; domain engines do not import backend implementations.

Queue availability correction: queue-api owns the /api/v1/queue HTTP module, while queue owns broker readiness and queue-worker owns consumers. The status route remains readable during transport failure; queue mutations require the queue capability explicitly.

## New Workflows chat composition
The existing workflows capability composes workflow_chat.router before the other workflow routes; no workflow-assistant capability or removed module is restored. Three small API modules own routes/jobs, strict chat contracts and policy/native-definition conversion. The runtime extension uses tool-free process inference through the configured provider. Workflow preview records are stored in workflow_builder_jobs and never dispatched as agent/Office tasks.

get_skill_context(skill_ids, organization_id=None) supports scoped plugin resolution for workflow steps; omitted organization preserves the legacy non-workflow resolver.

Startup configuration: the root .env is loaded when using start_api.py; direct Uvicorn invocations must explicitly use --env-file or exported environment. The JWT startup validator remains fail-closed; missing/short keys still stop serving.


Workflow execution list/detail now project cost_summary through api/workflow_costs.py after existing tenant/department authorization. Step detail includes recorded session totals; missing prices are distinct from confirmed free usage. No SQLite migration or historical repricing. See API/runtime guides. Source review only.


AI workflow creation can now describe governed read/write repository workspaces and required pull_request outcomes; catalog reflects current department/agent workspace grants separately from read-only connector tools. It does not grant write permission. See API guide. Source review only.


Workflow authoring catalog reports static workspace_readiness via existing /workflows/ai/context. This is configuration-only, never Docker/provider connectivity verification. Permission metadata registration remains separate from authorization. No tests/startup performed.


Workflow channel binding supports completion-only, start/completion and each-step lifecycle modes; AI Destination.notify_mode feeds the existing metadata binding. No separate notification tasks or endpoints were introduced. See API/workflow guides. No runtime verification.


## Central access boundary (2026-11-05)
router_registry attaches authenticate_request then security.request_policy.authorize_request
to every loaded domain and wraps JSON output using FastAPI's request/exit-stack adapter and
response_policy. Failure after partial registration aborts startup. Unknown endpoint names
lack authority until explicitly listed in route_permissions. Disabled domains return only
authenticated availability metadata. See ../../docs/access-control-audit.md for all roles,
resource inheritance, collection projection, streaming and fail-closed legacy operations.
No local tests/application/worker startup performed.

Generic department transfers are deliberately rejected409 until an explicit history/ownership migration exists; execution inspection/evaluation also checks persisted step subjects. See the access-control audit for this compatibility restriction.

Router response guards traverse lazy included-router original_router trees as well as direct APIRoute objects. get_route_handler factories retain FastAPI effective inclusion dependencies before applying tenant response projection. No local runtime verification performed.


AI-15 ADR (docs/architecture/adr-ai-15-generic-connector-governance.md) fixes the target ownership boundary: control-plane policy/approvals/checkpoints/audit stay shared; trusted adapters own canonical provider resources, authenticity, execution preconditions and receipts. Existing routes stay unchanged in P00. P01–P11 must publish actual versioned contracts and tests before exposing future behavior.

## AI-16 governance router
The required governance router is mounted at /api/v1/governance. It exposes trusted descriptors, versioned organization/department policies, department history, effective catalogs and non-executable decision explanations. Current database identity and selected department govern every route; policy edits require a personal user. Shared enforcement is in governance, not duplicated per API. Exact contracts: docs/architecture/capability-policy-v1.md.

AI-25 registers the connector-scoped external identity proof POST with its own provider verification. Personal linking routes stay behind the governed router.

AI-28 registers a connector-scoped provider-authenticated receiver independently of user session routes. The receiver stages verified events durably and does not invoke any workflow or approval.

PLATFORM_CHANNEL_TRIGGER_WORKER=1 enables the API lifespan channel ingress consumer. It reserves authorized executions under the ingress lease and invokes the existing engine with the server-owned CHANNEL execution ID. Shutdown signals the consumer before tearing down services.

The channel consumer passes its active ingress lease to engine admission. A stale consumer cannot start another execution under an expired lease.

The API lifespan DAG approval worker expires stale waits and starts approved checkpoints through the existing workflow engine. Approval state is persisted and the engine claims it atomically.

The API lifespan runs the Telegram approval card worker. It sends queued cards once and reconciles original messages from persisted DAG approval state.

Telegram DAG approval delivery works without PLATFORM_PUBLIC_URL. A valid dashboard origin adds an optional Details button.

The Telegram card worker also consumes durable terminal PR callback claims through the existing pinned merge resolver.
The API lifespan starts an opt-in local Telegram polling worker. It uses Telegram HTTPS getUpdates and the same verified ingress processing as webhook delivery, with a file lock per local SQLite database and durable offsets.

get_skill_context accepts workflow organization and department IDs. Tenant agent runtime adds the supervisor agent ID for configured-source inheritance.

The approval delivery worker reconciles SENDING records to UNCONFIRMED after five minutes across both card types. It never retries an ambiguous initial send.

The channel approval worker prioritizes editing a claimed PR card to DECIDED before consuming the saved decision and performing GitHub reads or a merge. Each successor card is queued separately with the same execution link and its own action token. The ingress acknowledgment still reports the recorded decision independently of GitHub processing.

The approval card worker supports Telegram and Slack HTTPS bindings using the existing captured/current provider send capability. Slack updates the original message with chat.update after acknowledgment.

Slack Socket Mode starts an outbound worker for explicitly configured connected Slack installations. A database-local lock fences same-host processes, duplicate configured team/app installations are skipped, and credential or mode changes replace the worker. Acknowledgment follows durable ingress or approval handling.

The channel trigger worker evaluates opted-in relevance rules before reserving executions. It reuses the durable outbox lease, existing department budget ledger and tool-free runtime.

Channel approval worker also advances confirmed PR receipts from either dashboard or channel. Only read-only evidence refresh can resume after a lease expires.


## Scoped ingress verification
channel_trigger_worker.consume_one(engine, *, event_id=None) forwards an optional trusted exact-event selector to storage.claim. Selected processing never claims unrelated pending ingress. The normal background run loop still omits it; no new route, worker startup or permissions are introduced.

Shared workspace controller assembly is configured for pilot or drain with an optional SQLite layout, a stable host identity, a private workspace root and an explicit local Docker socket. The approval worker selects shared continuations for the owning host.

The workflow create endpoint accepts initially_active=false for draft creation. See the REST API guide.

The workflow update route validates current shared-workspace authoring access before explicit activation of an existing definition. See the REST API guide.

The workflow impact read route uses current execution and connector access.
The GitHub channel receiver also projects supported signed PR observations.
Operators can reconcile an exact publication or search its target branch
for a revert through governed GitHub reads.
The Cron composition enables impact polling when the workflow capability is
enabled. Polling uses a separate task from job dispatch.

Online Evaluation is a scoped Workflow read and manager-only sample action.
It uses the configured runtime and durable budget reservations.
[Evaluation](../../docs/workflow-online-evaluation.md)
The Cron lifecycle also processes opted-in personal samples.
[Impact](../../docs/workflow-impact.md)


Global event delivery rechecks task lineage and current access during replay and idle polling. Chat session listing, activation and clearance apply current project and task scope. Rerun performs synchronous step-agent and resource-input admission.


Workflow-enabled scheduler lifecycle can start the optional private interruption monitor poller using host-managed configuration. It joins the existing shutdown event and requires independent evidence for atomic resource retirement.


EventScope constructs one fresh resource projection per streamed event and reuses it for activity identity, preserving current user and selected department revalidation.
