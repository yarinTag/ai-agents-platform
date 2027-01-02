# SQLite storage components

AI-73 and AI-64 reserve WORKLOAD_STREAM_RESERVED once per attempt under the PostgreSQL owner lock. Duplicate attachments close without revoking the active stream. See [custom engines](../docs/custom-engine.md) and [pilot admission](../docs/runner-pilot-admission.md).

GitLab workspace_effects manifests bind the numeric project and origin, CA and repository fingerprint. The receipt includes the verified URL digest. The v5 domain archive retains workspace_patches as archive-only evidence.

workspace_patches stores base64 Git data in the UNKNOWN push transaction. The v5 domain archive binds payload, scope, size and digest and rejects orphan patches.

runner_artifacts.py binds runner-outcome.v1 manifests to settled signed text and transitive sources. No promoted environment head is created. Quarantine and expiry deny reads.

runner_inference.py commits IN_FLIGHT before model dispatch. Tenant-scoped signed outcomes remain pending until independent release. Never retry ambiguous calls.

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
sandbox_runner_reviews and sandbox_runner_votes enforce tenant-scoped evidence, distinct quorum and atomic continuation. Queue polling expires outstanding waits.

The pilot
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
covers scoped diagnostics, restored installation epochs and Runner admission holds.

[AI-52 installation authority](../docs/architecture/postgres-installation-authority.md)
requires a separately activated v5 epoch and a restricted PostgreSQL role.
Unmapped populated SQLite journals block activation. PostgreSQL mode currently
exposes scoped identity, inventory and support routes and does not run legacy workers.
domain_history_archive.py preserves validated versions, workflow attempts,
publication evidence and MCP schema approvals under an archive-only hold.

[Closed network controls](../docs/closed-network.md) pin broker TLS, database
and identity routes and require signed flow observations. The
[OIDC installation procedure](../docs/installation-oidc.md) covers audited
bootstrap, profile rotation, revocation and temporary recovery.

[Publication recovery](../docs/workspace-publication-recovery.md) documents the
SQLite workspace_effects journal, scoped reconciliation and late draft outcomes.
The [AI-54 benchmark](../docs/internal-model-benchmark.md) defines signed pilot.v2
observations. Passing local fixtures cannot qualify a model.

`workflow_domain_attempts` binds the exact execution, step, task, domain,
writer epoch and base version. Terminal settlement persists the step and
the digest of its filtered output in one transaction. Failed or cancelled
steps release only their own lease. Unsettled workers retain the lease until
expiry. Frozen domains and quarantined histories block promotion.

`mcp_tool_approvals.py` persists tenant-scoped MCP tool schema snapshots (`PENDING_APPROVAL`,
`APPROVED`, `DRIFT_BLOCKED`, `REVOKED`) with CAS approval and fail-closed `assert_tool_approved`.
`agent_domains.py` persists single-writer fenced `agent_domains`, immutable `agent_domain_versions`
(`promote()` with CAS on `head_version` + `attempt_epoch`), domain freeze, and `agent_domain_quarantine`.
`retrospectives.py` persists immutable `retrospective_runs` and deduplicated `retrospective_proposals`
(`find_proposal_by_fingerprint` + `sqlite3.IntegrityError` race handling on `idx_retro_proposals_dedup`,
verifying run ownership in `(org, dept)`, strict `projects.organization_id` match failing closed with
`LookupError` before the approval CAS update when `MEMORY` has a `target_ref`, separation-of-duties
blocking self-approval, and CAS status transition before `project_memories` promotion).
`orchestrations.py` owns `VALID_TRANSITIONS` (`ESCALATED` terminal; `WAITING_APPROVAL` permits resuming
stage `0` to `REPORTED`) and persists CAS-versioned `orchestration_definitions`, immutable
`orchestration_definition_revisions`, idempotent `orchestration_runs` with strict 10-state transitions
(disallowing `COMPLETED`/`CANCELLED`/`ESCALATED`/`WAITING_APPROVAL` on all stages, validating adjacent
stage `run_status` transitions, reserved server context key stripping, atomic terminal guards on
escalate/cancel), `orchestration_stage_links`, and `(organization_id, department_id, provider,
delivery_id)`-scoped `ticketing_webhook_receipts` delivery deduplication.

`organization_schema.py`, `configuration_migration_spec.py`, `departments.py`, `records.py`, `hosted_budget.py`,
`postgres_budget_hierarchy.py`, and `postgres_live_ports.py` support 3-tier
organizational budget hierarchy (`DEPARTMENT` → `GROUP` → `TEAM`) using
`departments.unit_type` and `parent_department_id`. Child budgets (teams under a group,
groups under a department) are atomically bounded by their parent's `monthly_budget_usd`
on create and update, shrinking a parent below allocated children is refused, and
both SQLite `hosted_budget.reserve_on_connection` and PostgreSQL `PostgresLivePorts.reserve_department_budget`
roll up spend and reservations across the entire ancestor chain (`TEAM → GROUP → DEPARTMENT`)
using sorted `pg_advisory_xact_lock` acquisition in PostgreSQL to prevent deadlocks.

AI Regression Platform storage spans `regression_port.py` (dual-backend `RegressionStoragePort`),
`regression_schema.py` (15 SQLite tables with append-only immutability triggers),
`regression_registry.py` (CAS revisions for `suite`/`environment`/`dataset`/`impact_mapping` and
idempotent plan freezing), `regression_runs_repo.py` (atomic run admission, state transitions,
attempts, assertions, cancel/rerun, SSE events), `regression_artifacts.py` (redacted SHA-256
artifacts with retention and sticky quarantine), `regression_baselines_repo.py` (approved baselines,
comparisons, gate decisions, waivers), `regression_triage_repo.py` (triage proposals and CI
trigger receipt deduplication), and `regression_postgres_schema.sql` + `regression_postgres_ports.py`
(opt-in RLS-enforced PostgreSQL parity).

`workflow_resource_diagnostics` inspects scoped `workflow_resource_locks` in one
read transaction, surfacing queued webhooks, unconfirmed task cleanup, unreleased
workspaces, active steps/tool calls, open approvals/sessions, and preserved
`UNKNOWN` billing reservations, plus atomic `retire_clean_terminal_owner` with
audit logging. `backend_selection` parses `PLATFORM_STORAGE_BACKEND_CONFIG` and
verifies active PostgreSQL `STAGED` cutover authority before writes.
`postgres_live_ports.PostgresLivePorts` provides opt-in RLS-enforced v5 live
domain ports for departments, users, agents (blocking cross-department takeover),
workflows, executions, atomic resource locks (`ON CONFLICT DO NOTHING` +
confirmed-cleanup level-3 retirement), concurrent monthly budget reservation/
settlement (`pg_advisory_xact_lock` matching SQLite `hosted_budget` semantics),
archive-hold refusal, and audit logs.

`repository_authorization.repository_authorization(db)` opens a source-authorized
SQLite connection with query_only and BEGIN for a single current script scope
check. It reuses reviewed repository getters and same-connection department,
budget and capability-policy readers. Its memoization is transaction-local;
closing invalidates getters and clears cached results. Missing operation
metadata fails closed during rechecks. Admission establishes metadata before
read-only checks. No schema change.

Resource lock `paused_clean` retains the confirmed sandbox cleanup boundary for
waiting DAG approvals and terminal execution owners. Terminal finalization
records it on the same writer transaction as the final status and immediate
release decision. If an owned task or repo workspace remains unsettled, the
lock persists. Deferred acquisition and webhook polling release a terminal
owner only when all owned tasks have exact host cleanup observations bound to
their current ID, creation/start/end timestamps and terminal status, all steps
are terminal and repository workspaces are RELEASED. Unmarked legacy owners
and active interrupted runs retain their recovery fence.

`TasksRepository.save_delegation` atomically inserts the child and changes the
parent to `waiting_for_children`, rechecking the current parent identity,
workflow step/execution and active-child count. `claim_waiting_parent` checks
that no child is active on the same writer transaction. New workflow descendants
cannot enter terminal, cancelled, ambiguous or out-of-scope execution lineage.

`direct_budget.reserve_direct` resolves the task's current running state,
agent, organization and department plus all parent/root workflow origins on
the same `BEGIN IMMEDIATE` connection as `hosted_budget.reserve_on_connection`.
The same snapshot checks the original provider credential version and exact
step/agent/status link. Ambiguous lineage, cross-tenant ancestry, cancelled execution, moved agent,
missing workflow ownership or unresolved prior task charge refuse dispatch.
For a resumed interactive turn, the host first verifies the private provider
source as before. The worker rechecks the persisted session binding, current
initiator/claimed message and unfinished turn receipt on the budget cursor
without loading host-only provider profiles.
Direct departmental requests reuse `hosted_model_requests` with provider
pricing provenance, exact workflow execution (`direct_personal:<task-id>` for standalone),
task and integer micro-USD reservations. `RESERVED` survives process loss;
`UNKNOWN` holds the full amount and `SETTLED` records confirmed charge.
The existing department spend projection accounts for settled requests
alongside workflow aggregates and authoring spend without a new schema.

Department budget checks and Hosted reservations compute workflow spend,
API-key authoring spend, unbooked settled request cost and outstanding
reservations on one existing SQLite transaction. The reservation holds
`BEGIN IMMEDIATE` across the calculation and insert and does not open a nested
database connection. `PostgresAuthorizedWorkflowHistory.get_department_budget_projection`
is the read-only v5 counterpart for a current manager and explicit YYYY-MM
period. It uses the same unbooked-cost algebra, checks every selected model
reservation's original source receipt/hold, and reports integer micro-USD
booked, reserved, cap and remaining values as non-executable archive evidence.

`PostgresAuthorizedWorkflowHistory` is a v5 scoped archive reader extending
the existing personal metadata facade. `get_workflow_schedule` requires
current workflow and recorded department management authority;
`get_execution_evidence` returns at most 100 content-free records per fixed
evidence section. Every returned row requires its exact v5 imported hold and
source receipt. `get_tool_output_page` checks the current execution and task
lineage, exact step/call/task creation, observed availability marker, matching
execution/task/output holds and bounded UTF-8 before projecting one redacted
page. Credentials, input text and session/lease tokens stay out of metadata.

`workflow_history_spec.py` adds 15 tables to the 62-table operational v4
inventory. `WorkflowHistoryMigration` and `workflow-history` CLI preview/apply
use format v5, exact source digests and three sticky replay-hold layers.
The new inventory checks source scope, pinned workflow revisions, Cron input,
resource identity, session/task lineage, merge/revert evidence, saved rubric and
weighted scores, and bounded UTF-8 tool output. Existing v4 signatures and
receipts remain valid. `freeze_source(..., profile='workflow-history')` guards
the complete profile and produces `FrozenWorkflowSource` version2;
`PostgresWorkflowCutoverDecisions` requires a signature-validated v5 target.
A verified THAWED v1 source may extend its guard inventory in the same writer
transaction. Frozen or downgraded profile changes reject. Explicit
`profile: workflow-history` in the source authority JSON selects the v5 gate.
See [migration contracts](../../docs/architecture/ai-52-workflow-history-migration.md).

`workflow_resource_locks.pre_dispatch_until` is a nullable epoch deadline.
New claim rows receive 60 seconds; migration of legacy rows leaves NULL
(work may already have started). `begin_resource_dispatch` consumes the
exact unexpired owner, current workflow scope and revision before execution.
Cancellation or expiry can retire a pending owner and release its resource
only while the deadline is unconsumed and no sandbox path, linked steps,
tool context, tool scope, repository workspace, approval, session or model
reservation is recorded. The webhook
offer poll retires at most twenty eligible expired owners per transaction;
another admission can also retire an expired owner of its exact resource.
Activated or evidence-bearing ownership remains fenced until confirmed release.

Resource-enabled manual and Cron admission uses one writer transaction to
claim the execution and its scoped resource. `settle_claimed_resource` also
checks the current organization, department and revision. Contention commits
FAILED with `Workflow resource is busy or admission changed.` before reporting
`ResourceBusy`; a failed transaction leaves the original queued/no-row state.
Resource-enabled channel admission performs the same settlement within its
verified ingress lease transaction after budget and actor checks.

`update_workflow_execution(..., release_clean_lock=True)` is reserved for the
execution owner after confirmed cleanup. It settles eligible terminal state
and removes the lock in the same SQLite transaction, using `_release_terminal`
to recheck step/task terminal status and released repository workspaces.
Active stop acknowledgment includes cancelled-step receipts and lock release
in that same transaction. Failed settlement rolls both changes back.

`ConnectionStore` checks the local SQLite source authority control before
WAL setup or yielding an application connection. Initialization rechecks under
`BEGIN IMMEDIATE` before schema DDL and seeding. A FROZEN or incompatible
reserved control raises `SourceAuthorityUnavailable`. THAWED requires the
recorded thaw actor and strict frozen receipt matching the physical source
identity. A process that has observed cutover control refuses missing or
replaced source files without compatible authority metadata. Ordinary
unfenced SQLite self-healing remains available. `source_authority.py` loads
the explicit absolute `PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE` configuration
when creating a `DatabaseManager`. It binds the source path, organization,
cutover ID, target namespace and external DSN file. In configured mode every
connection needs the exact target ABORTED receipt and no current STAGED
decision, under a shared organization/schema advisory lock held until local
connection settlement. Missing target authority, a missing SQLite file or a
different local THAWED receipt raises `SourceAuthorityUnavailable`. Target
stage, initialize, abort and thaw authorization take the exclusive lock.
See the [source authority contract](../../docs/architecture/ai-52-source-freeze-cutover.md).

`task_tool_outputs` is a SQLite diagnostics table keyed by `(task_id, call_id)` with task creation identity, a redacted UTF-8 BLOB up to 256 KiB, and a truncation flag. `checkpoint_task_run` atomically stores the snapshot and `output_available` under the current running-attempt fence, with at most 1 MiB of snapshots per task. Task deletion and event replacement remove retained snapshots. The operational inventory recognizes this as an excluded source table, so imported event markers can refer to unavailable pages.

`sessions.capture_task_session` updates both runtime session ID columns for
the exact task and agent, with a matching project or an unscoped legacy
conversation. `task_conversation_ids` returns up to two matching IDs so runtime
finalization can distinguish a unique link from an ambiguous one.

`workflow_schedule.reserve_due` treats a production execution in
`WAITING_INPUT` as busy alongside queued, running, approval and cancelling
states. It advances the slot with `SKIPPED_BUSY` and creates no delivery row,
so an interactive checkpoint retains its existing execution until settlement.

`EventsRepository.save_event` assigns an automatic global sequence under
`BEGIN IMMEDIATE` and commits it with the event row. The event bus publishes
after commit. Explicit sequences must also advance the log.

`checkpoint_task_run(run)` updates the retained event log, usage counters
and captured session ID only on a running row matching task, organization,
creation time and start time. It returns whether a row was updated.
`save_task_run(..., replace_events=True)` writes an explicit empty log when a
same-task resume replaces the prior trace. Other empty saves keep the
previous log. Both paths use the existing task table and JSON format.

`runner_cleanup_evidence.py` records `runner-termination:<attempt_id>:<epoch>`
for a revoked attempt and exact acknowledged Job request. Guard reservation and
dispatch both recheck the receipt and unresolved cluster creation.
`capsule_retirement_resolver` in `runner_release.py` holds the current revoked
attempt revision under lock while the private receiver removes its input.
It checks the independent termination gate, settled effects, peer policy,
original delivery receipt and exact owned Namespace UID.
`runner_release.py` binds the signed observation to the cleanup receipt digest
and atomically commits `runner-release:<attempt_id>`, the Released revision
and `RELEASE_VERIFIED` history. Recovery rotation leaves Released terminal.

`runner_running.py` writes `runner-engine-start:<attempt_id>` as SUCCEEDED,
updates Ready/Start/STARTED to Running/IDLE, clears the operation token and
appends `ENGINE_START_VERIFIED` in one transaction. The shared locked workload
resolver checks exact Start, Job create and delivery receipts. Settlement also
checks the approved installation, consumed input digest and current source
authority. NOT_DISPATCHED can clear Start only when no Job dispatch row exists.

`runner_ready.py` commits `runner-ready:<attempt_id>` as SUCCEEDED and changes
the same Preparing revision to Ready/IDLE with `READY_VERIFIED` history in one
PostgreSQL transaction. `PostgresRunnerOperations.begin` for Start and
`PostgresClusterCreateAuthority` for Job creation both require explicit
`RunnerReadyTrust`. They verify the receipt digest, current epochs, expiry,
prerequisite UIDs and current source authorization on their existing cursor.
Job dispatch also matches the transport's cluster and CA digest to the receipt.
Provision intent and prerequisite dispatch retain their existing contracts.

Runner delivery effects persist the original delivery binding, signed
read-back and dispatch time. The workload reader resolves these on the
current Ready/Start cursor with the acknowledged Job, owner/recovery
epochs and live source policy. Old evidence without the original
binding cannot decrypt or authorize workload input.

`runner_input_dispatch.py` records one input-delivery effect as IN_FLIGHT
per Runner attempt and authorizes the recipient from the same PostgreSQL
operation, plan, namespace UID, authenticated peer and current source policy.
The effect journal stores the signed read-back on success and retains
uncertainty on failure. No new database schema is introduced.

Runner input read-back shares the PostgreSQL attempt cursor and rechecks
the immutable bound input inventory, exact promoted base manifest, current
source access and quarantine. It uses the existing artifact and Runner
records, with an encrypted temporary copy held by the host.

`git.clone` stores its compact repository commit receipt in the existing
step and task result records. A dependent script resolves the receipt through
the same execution, tenant, workflow revision and completed predecessor.
For GitLab the result also stores the provider, numeric project ID and
`source_sha256` binding the connector, project, origin and CA.
Parent receipts store `submodules` as path-to-commit evidence. The consumer
compares every edge with the declared child receipt before rematerialization.
The script stores its reservation and cleanup status in
`workflow_repo_workspaces` before container launch.

`workflow_agent_sessions` binds one revision, task and backend-specific
session ID to a Slack thread or GitHub installation, repository and PR.
Direct API uses `api_<32 lowercase hex>`; Claude Hosted uses `sdk_<UUID>`
and requires a settled initial receipt with the original provider subject.
The hosted task records cumulative ledger usage, so settlement replaces
the stored totals. Direct workers report per-turn deltas and settlement adds
those to the totals. Checkpoint restore excludes already booked hosted costs
from the budget increment. SQLite stores identity and usage; the encrypted
native transcript stays in the private checkpoint directory.
`provider` defaults to Slack for existing rows. `opened_at` fences GitHub
comments created before the session opened. Source resolution checks the
exact connector configuration and current department grant on the same
SQLite cursor. An unowned GitHub comment stores a content-free ingress receipt.
`workflow_agent_session_inputs` stores ordered, deduplicated messages and `/done`
markers. Claim and settlement fence the current execution, binding, credentials
and personal identity. Claims clear pending text and use a one-time token; revoked
inputs clear text and enter `REJECTED`. `workflow_agent_turns` stores one receipt
per task and turn with a separate `finished_at` field.
The initial turn also records its source and linked subject in `source_json`.
The worker and mailbox opening require the same snapshot and current authority.
The checkpoint table
stores the frozen DAG cursor and accumulated turn usage, with `pause_clean` and
`resumed` fences. A single transaction completes the interactive step and restores
the DAG after `/done`. Cancellation settles a quiet wait, clears unclaimed input
and releases the workflow resource lock in the same transaction. The v4 archive
refuses capture when interactive session records exist for the selected tenant.

`workflow_resource_locks` has one owner per `(organization_id, department_id,
resource_key)` and a `paused_clean` checkpoint flag. A lock outlives source deletion
and requires a terminal owner with completed cleanup before release.
`workflow_webhook_dispatches` binds execution, workflow revision and hashed
resource to `ready_at` and nullable `next_offer_at`. Enqueue and coalescing use
`BEGIN IMMEDIATE`, and claim atomically transitions `QUEUED` to `RUNNING` with
the lock. V4 operational migration refuses capture while this tenant has new
resource dispatch records pending a reviewed inventory.

Conditional DAG skips use `workflow_step_runs.status='SKIPPED'`, a null task and
output, zero usage, a completed timestamp and a reason in `error_message`. The
branch commit checks the execution is still `RUNNING` on the same write
transaction. Approval checkpoint JSON may include a `skipped_steps` array.

`workflow_schedules` binds a workflow ID, organization, department, revision,
principal and cron expression to its next UTC slot and latest disposition.
`workflow_schedule_deliveries` binds immutable scheduled input to its queued
execution ID with a unique `(workflow_id, scheduled_at)` and a nullable
`next_publish_at` lease. A `BEGIN IMMEDIATE` transaction reserves the execution,
delivery and next schedule cursor together. Engine claim checks schedule and
current authority on the same write transaction as `QUEUED` to `RUNNING`.
The v4 migration accepts these tables when empty for the selected organization
and rejects existing schedule rows pending an explicit inventory revision.

`request_workflow_cancellation` writes a queued cancellation or eligible
active `CANCELLING` request in the same immediate transaction as its actor
audit entry. Repeated requests return the existing state. Generic status
writes preserve cancellation. The owner can acknowledge after cleanup only
when linked steps and task descendants are terminal and recorded repository
workspaces are released. `cancellation_step_keys` comes from the admitted DAG.
The acknowledgement transaction writes taskless `CANCELLED` rows for keys with
no existing step row. They share the execution's completion timestamp and have
no start time or usage. Initial step and task writes share one connection
and transaction under the execution's `RUNNING` admission fence.

## Standalone task read identity
execution_schema adds task_read_contexts(task_id TEXT PRIMARY KEY FK task_runs.run_id
ON DELETE CASCADE, context_json TEXT NOT NULL) and a BEFORE UPDATE rejection trigger.
TaskReadContextsRepository.bind_task_read_context(context,*,authorize) validates exact
version1 identity metadata, requires a queued root task and matching agent/project/org,
then authorizes after BEGIN IMMEDIATE. Identical queued capture is idempotent; changed
identity is denied. get_task_read_contexts(task_id) returns all bindings across UNION
parent/root lineage, rejecting malformed JSON/shape/key mismatch. Both methods are
composed/exported through the legacy facade. Task UPSERT checkpoints retain the FK.
No user/department FK erases evidence when a principal disappears.

The operational v4 inventory now has 62 tables; task_read_contexts is scoped through
task_runs, validates exact task identity/org and receives a non-releasable archive-only
hold. Deleted personal IDs and null service IDs survive import without replay grants.
Source ownership also checks every surviving context principal/selected department:
existing foreign/unowned identities fail, while deleted historical IDs are preserved.
The schema signature changes: old initialized target schemas require separately
reviewed upgrade/fresh staging, never silent compatibility. No operator DB was opened
or migrated; the additive schema is source code for the next normal initialization.

InteractionsRepository.create_interaction(data, *, authorize=None) preserves the
existing default path. A supplied callback must be callable; after BEGIN IMMEDIATE
it must return literal True before insertion/commit, otherwise PermissionError
rolls back. Runtime auto-resolution uses this gate so lock-wait revocation precedes
admission. No schema fields or stored credentials are added.

TasksRepository.get_task_workflow_contexts(run_id) returns all distinct surviving
execution/workflow origins across parent/root lineage, ordered by execution ID.
UNION deduplicates cycles. The legacy single-context method is unchanged; authority
readers use the new complete result and reject ambiguity. The legacy facade exports
both. No schema/signature changes. Nonconnector personal read contexts reuse the
existing workflow_execution_tool_contexts JSON column with read_context_only=true;
archive import remains held and never gains replay authority from this field.

## Archived project-memory source boundaries
Operational history extraction checks both source_task_id and source_run_id against
task_runs.run_id within the source snapshot transaction. Existing foreign/unowned
sources fail closed. Both extraction and supplied-snapshot import require every
included source task to have exactly the memory project_id; empty/non-string source
IDs are invalid. Genuinely missing historical IDs and source-free legacy memories
remain archiveable without clearing provenance or granting replay/cutover authority.
No schema/signature change or active database migration is introduced.

## Combined AI-65 operational migration contract
The source-only v4 collaboration inventory preserves project_memories.quarantined
and revision as required INTEGER columns. Snapshot validation and generated target
CHECK constraints require quarantined IN(0,1) and revision>0. Quarantine is never
dropped/reset during archive import; content remains archived with its state.
The schema signature changes accordingly: previously initialized v4 target schemas
with the old inventory fail signature validation and require a separately reviewed
upgrade/fresh staging target. No existing schema or database was changed locally.

ConnectionStore configures busy_timeout before attempting journal_mode=WAL.
Memory quarantine validates its callback before opening a transaction and requires
exactly one CAS-updated row before audit. Nested readers rely on established WAL;
this ordering does not convert a locked legacy non-WAL database during a write.

## AI-65 memory quarantine and atomic audit

collaboration_schema adds project_memories.quarantined INTEGER NOT NULL DEFAULT0
CHECK(0|1) and revision INTEGER NOT NULL DEFAULT1 CHECK(>0), additively/idempotently.
Existing rows start active and retain their content/source fields. Default listing
requires quarantined=0; literal include_quarantined=True opts in for trusted review.

set_project_memory_quarantine is exported by legacy_api. It uses BEGIN IMMEDIATE,
current ACTIVE/ORG_ADMIN user and organization/project checks, a mandatory current
authorization callback, exact expected_revision and one state/audit transaction.
The callback governs source readability for restoration. Invalid transitions fail;
stale revisions raise MemoryReviewConflict. Idempotent no-ops retain revision and
write no duplicate audit. Audit actions MEMORY_QUARANTINED/MEMORY_RESTORED store actor,
entity ID and organization/project/revision/categorical reason, with no content.

AuditRepository.log_audit accepts optional keyword-only connection. With a supplied
connection it neither commits nor closes the caller's transaction. Default calls
retain their own connection/commit behavior. Memory review reuses this audit writer
so an audit failure rolls back the state change. No active database was migrated
as part of source development.

## AI-58 memory source listing boundary

MemoryRepository.list_project_memories(project_id,category=None,*,include_sourced=False)
excludes rows with non-null source_task_id or source_run_id by default. Only literal
include_sourced=True opts in for a trusted initiator-aware caller, which must check
current source access before exposing content. Backend memory HTTP routes use this
path with Actor/Resources checks. Unscoped orchestration readers receive source-free
shared rows only. get_project_memory remains a private/raw policy and maintenance
lookup. Existing source columns and stored rows are unchanged; missing, empty or
unresolvable lineage is never auto-cleared.
## Review repair contracts
Native-schema PostgresRunnerJournal transactions lock the current organization
FOR UPDATE before installation/attempt/effect locks, serializing policy writes
and callbacks in the same order. Standalone journal schemas have no organization
table or policy authority; they retain isolated source-test behavior. Callbacks
must use this transaction and must not lock another organization or commit.
bind_inputs rejects Stopping/Released/CleanupFailed and UNKNOWN operations.
Idempotent artifact commits recheck the computed snapshot itself for quarantine
after canonical hashing and blob I/O, before inserting or reusing metadata.
Create failure receipts preserve Released as well as Stopping. Local blob staging
cleanup runs only after successful creation, preserving the original open error.
Cutover control DDL uses the configuration-schema advisory lock. freeze_source,
inspect_frozen, stage and record_abort accept keyword max_rows (default100000),
which must match the approved migration extraction limit. Freeze checks prior org.
Opt-in shared_workflow_* / shared_workspace_* state remains an explicit migration
gate: operational_source_ownership rejects unmapped tables rather than dropping
them. Master shared execution redaction contracts are retained during integration.

## AI-52/55 single-organization source freeze and staged decisions
cutover_contracts.py defines strict FrozenSource v1 identity/snapshot/guard/excluded-setting hashes and actor/time. sqlite_cutover_guards.py/sqlite_cutover_fence.py implement explicit whole-file single-tenant-admin freeze, final same-transaction snapshot verification and durable DML guards for 62 v4 tables plus platform_settings. New platform_authority_fence singleton stores FROZEN|THAWED, immutable proof, actor/time and guard hash; normal connections cannot mutate it. configuration_snapshot.extract_rows_on_connection and operational_snapshot_on_connection reuse the existing extractor inside the caller snapshot without transaction changes. postgres_cutover_decisions.py explicitly adds FORCE-RLS installation_cutover_decisions (tenant/cutover PK, immutable proof/hash, STAGED|ABORTED, revision, actor/times; one STAGED/org), verifies real source/target rows and all holds, and permits thaw only under matching durable target ABORTED/current-admin locks. No activation/backend switch, default DB, automatic source fallback or hold release. Exact APIs/schema/limits: ../../docs/architecture/ai-52-source-freeze-cutover.md. No freeze/database/CLI/tests/imports/build/runtime operation was run; source-only verification remains in force.

## AI-52/55 current PostgreSQL identity/policy adapters
postgres_authorized_history.py binds the correct per-operation current authority for v4 personal history reads using explicit actor_id/selected_department and no caller validator. Private frozen context always uses the admin-only callback. Low-level generic callback stores remain internal; archive replay/mutation/current-policy capture remains denied.
postgres_identity.py locks current personal user/membership/department state on the caller's verified tenant cursor and returns an immutable transaction-scoped actor; no JWT-role/service fallback. postgres_policy_view.py adapts locked current resource reads to existing governance.validation, with strict connector JSON and shared github_default_access mapping from department_permissions.py. postgres_authorized_configuration.py provides concrete rank-checked v1 workflow get/update and restriction-only policy writes; no caller validator/actor label or execution capture. Shared workflow update now locks organization SHARE before workflow UPDATE to match policy organization-first ordering. postgres_archive_authority.py supplies current resource validators for agent/task/execution/private frozen context/ingress/budget/conversation metadata, with bounded ancestry/steps and no content or replay authority. No active backend/routes/schema/grant changes. Exact signatures/locks/limitations: ../../docs/architecture/ai-52-current-postgres-authority.md. Source-only; tests/imports/build/typecheck/runtime were not run.

## AI-52/55 operational migration v4
operational_migration_spec.py composes 62 source tables: v3 plus channel/identity/invitation/budget/authoring state, sessions/schedules/memory/collaboration, and provably scoped event/audit logs. channel_migration_inventory.py/collaboration_migration_inventory.py and migration_queries.py own fixed scoped queries; operational_snapshot.py/operational_source_ownership.py check exact schema, foreign/unowned closure, lifecycle/revision/resource consistency and unknown source tables. Global platform_settings is not copied; tenant-owned standalone SQLite Runner rows require separate reconciliation. operational_postgres.py adds explicit atomic import and FORCE-RLS operational_recovery_holds (tenant/table/key PK, full source hash/reasons, replay_allowed FALSE-only), preserving existing task/execution holds with the v4 digest. No tokens/statuses/budget reservations are reset or replayed. postgres_operational_history.py provides current-validator-required ingress/budget/conversation metadata without text/tokens/session IDs. CLI --profile operational-history remains fresh-namespace, preview-default and inactive. Exact fields/states/ports/exclusions: ../../docs/architecture/ai-52-operational-migration.md. No tests/imports/build/typecheck/CLI/database/runtime verification performed.

## AI-52/55 agent/task migration v3
agent_migration_spec.py composes the 29-table configuration/history inventory with projects, agents, skills, mcp_agent_permissions, task_runs, mcp_tool_calls, access_resource_owners and explicitly owned agent_templates (37 source tables). agent_snapshot.py/agent_source_ownership.py validate exact schema/tenant closure, strict JSON, source-side foreign/unowned references, hierarchy cycles and step/task/call identity consistency without recreating deleted identities. agent_postgres.py reuses atomic preview-bound import and adds FORCE-RLS task_recovery_holds (tenant/task PK+FK, source_sha256, reasons_json, replay_allowed FALSE-only); execution holds use the selected profile digest. postgres_agent_history.py exposes current-validator-required metadata-only agent/task views and denies mutations/dispatch. CLI --profile agent-history is opt-in, fresh namespace only; v1/v2 contracts remain unchanged. No live DB, cutover, runtime or current-policy adapter. Exact columns/APIs/limits: ../../docs/architecture/ai-52-agent-task-migration.md. Source-only; tests/build/typecheck/imports/migration were not run.

## AI-56 opt-in runner journal

`sandbox_runner.py` exposes explicit initialize(conn) and RunnerJournal(connect).
Neither is wired into DatabaseManager or startup. sandbox_runner_attempts has
composite tenant/attempt PK, immutable plan_json/plan_sha256, state/revision/revoked,
operation/operation_state/claim_token, resources_json, reason and updated_at.
All mutations use BEGIN IMMEDIATE. Exact plan reuse is idempotent; a changed plan
conflicts. Versioned exclusive claims never auto-replay STARTED/UNKNOWN effects.
Stop revokes before cleanup and retains claims/UIDs, including late acknowledged
resources. UNKNOWN is fenced and revoked.
Late receipts under the exact retained UNKNOWN claim token can append provenance
without releasing that fence or restoring authority.
This SQLite journal has no Ready/Running/Released receipt validator. No FK cascade may
erase live-resource cleanup ownership; production tombstone/migration policy
remains AI-52 work. Full state/schema/integration contract:
[AI-56 lifecycle](../../docs/architecture/ai-56-runner-lifecycle.md).
Source test cases use real temporary SQLite, but were not executed.

This package owns SQLite persistence implementation. `persistence.py` is the compatibility facade/composition entry point. It retains `DatabaseManager(db_path=None)`, `db_manager`, canonical record exports, `POC_ROOT`, `DEFAULT_DB_PATH`, `db_path` mutation, `max_agents`, `_get_connection()`, schema initialization and seed hooks.

## Boundaries and composition

Repositories receive a connection factory and only the cross-repository callbacks they actually call. They never import the facade, dependency container, HTTP routers, or concrete runtime implementation. `composition.py` is the sole collaborator wiring location. It wires agent/session lookup, invitation/user operations, department lookup for governance, maintenance seed hooks, and a live max-agent getter. Callbacks resolve through the facade so its override hooks remain usable at those boundaries.

`legacy_api.py:METHOD_OWNERS` explicitly maps legacy method names to their owning repository. `DatabaseManager.__getattr__` returns the repository's bound method directly, preserving its callable signature rather than duplicating methods or wrapping everything in `*args/**kwargs`. `dir(instance)` includes these names. Unknown names raise `AttributeError`.

Compatibility limit: delegated methods are instance attributes, not `DatabaseManager.__dict__` class methods. Code that introspects or patches methods on the class must use the repository class or migrate to an explicit repository interface. Source inspection found no `DatabaseManager.method` class-level consumers in `poc`, including test source. No tests or import execution were performed. Normal existing API consumers continue to call `db.method(...)`. Repositories use their own methods for internal same-domain calls; overriding a facade method does not override those internal repository calls.

This is storage decomposition, not service/process isolation. Existing cross-table transactions and SQL remain intact. `agents.delete_agent`, maintenance cleanup, budget joins and invitation workflows intentionally still touch several tables; they must be treated as coordinated operations before any future separate database migration.

## Connection and initialization contract

- `connection.py:ConnectionStore` owns `db_path`, `_initializing_db`, connection acquisition, rollback, commit and close. Missing DB files recreate parent directories and schema before returning a connection.
- Each connection retains `foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000`, and `sqlite3.Row`. Normal context exit commits; `BaseException` rolls back; the connection always closes.
- `paths.py` resolves the PoC root from package location, retaining `data/agents_platform.db` as the default and `backend/config/agents.json` as the baseline agent seed source.
- The facade executes ordered schema initializers inside one connection context, then seeds templates and agents, then commits. Existing `ALTER TABLE` compatibility handling and creation order are preserved; no migrations, columns or enum values were intentionally changed.
- `seeds.py` contains the single implementations of `_seed_default_templates(conn)` and `_seed_default_agents(conn)`. Callers own the transaction. Baselines are inserted only when their tables are empty.

## Schema ownership and preserved order

| Initializer | Tables |
|---|---|
| execution_schema.py | agents, projects, skills, task_runs and associated additive columns/indexes |
| event_schema.py | event_log, agent_templates, audit_logs |
| collaboration_schema.py | cron_jobs, agent_interactions, agent_conversations, chat_messages, project_memories, war_room_sessions, war_room_messages, agent_messages, super_agent_configs |
| integration_schema.py | mcp_connectors, mcp_tools, mcp_tool_calls, mcp_agent_permissions, agent_teams, team_members, platform_settings |
| organization_schema.py | organizations, departments, department_mcp_access, users, department_members, org_invitations |
| workflow_schema.py | workflows, workflow_executions, workflow_step_runs, run_evaluations |

The current master integration includes workflow revisions and isolated workflow-assistant draft/generation/tool-call tables in workflow_schema.py. Their additive migrations preserve existing rows and write one current-state Legacy baseline for workflows without history.

## Repository operation ownership

Method names/signatures remain those of the legacy API; `legacy_api.py` is the exhaustive ownership index.

| Repository module | Responsibility |
|---|---|
| settings.py | get/set/delete platform settings |
| agents.py | agent mapping, CRUD, hierarchy, configured capacity and default session request |
| templates.py | template mapping and CRUD |
| maintenance.py | orphan tenant claiming and destructive explicit cleanup/reseeding |
| projects.py, skills.py | project and skill CRUD |
| tasks.py | AgentRun mapping, save/update/list/delete, parent/root trees and active-child counts |
| events.py, audit.py | event sequence allocation/persistence/queries and audit entries/queries |
| schedules.py | cron job CRUD and due-job queries |
| interactions.py | pending interactions and resolution persistence |
| sessions.py | conversations, activation, channels and runtime session continuation |
| chat.py | messages, history, task-message lookup and clearing |
| memory.py | shared project memory CRUD |
| war_room.py | deliberation session/message persistence |
| messages.py | typed agent-to-agent message persistence and updates |
| super_agents.py | SuperAgentConfig persistence and mapping |
| connectors.py | MCP connector/tool CRUD |
| tool_calls.py | MCP call history and status updates |
| agent_permissions.py | agent MCP grants and effective permission checks |
| teams.py | team CRUD and membership |
| departments.py | department CRUD, monthly spend and budget decision |
| organizations.py | organization mapping/settings and CRUD |
| department_permissions.py | department MCP grants and allowed-tools policy |
| users.py | users and department membership |
| invitations.py | invitations, acceptance, bulk issue and email onboarding coordination |
| workflows.py | workflow CRUD, executions and evaluations; one `_row_to_workflow` mapper for ID/token lookup preserves common defaults and boolean conversion |

## Records and invariants

`row_mapping.py:decode_json_columns` is the shared JSON-cell decoder for connector configuration/capabilities, tool schema/arguments, messages, schedules, interactions, memory and war-room reads. It copies each row, attempts decoding only truthy cells, and retains null, empty and invalid legacy values unchanged on decode errors. Repositories retain their own record construction, boolean conversions and query predicates. User, invitation, department-grant, workflow and team membership records have single get/list mapping owners; team membership mapping retains the caller's active connection.

Similar-looking authorization policies are intentionally distinct: agent MCP policy supports agent configuration grants, glob-like connector grants, case-insensitive names and the legacy skip-permissions setting; department MCP policy requires an active grant and exact tool names. These policies are not interchangeable. Update SQL is also intentionally domain-specific because allowed-column sets, explicit-null handling and transaction boundaries differ; there is no generic unrestricted table mutator.

Task storage owns `claim_waiting_parent(parent_task_id) -> bool`, an atomic conditional update from `waiting_for_children` to `running`. It returns whether the compare-and-set acquired the parent; its connection context commits or rolls back exactly as the former orchestration SQL context did. Completion coordination no longer issues this SQL directly.

`records.py` owns AgentMessage, MCPConnector, MCPTool, MCPToolCall, AgentTeam, Organization, User, DepartmentMember, OrgInvitation, Department, DepartmentMCPAccess, Workflow, WorkflowExecution, WorkflowStepRun and RunEvaluation. Their fields/defaults and dictionary conversion behavior are retained, including password-hash exclusion in User.to_dict. AgentRun and TaskStatus come from provider-independent `runtime.models`, not the process adapter.

Preserved string defaults include MCP connector `DISCONNECTED`, tool call `STARTED`, team `ACTIVE`, invitation `PENDING`, user `MEMBER`/`ACTIVE`, membership `OPERATOR`, budget action `REQUIRE_APPROVAL`, workflow execution/step `PENDING`, message type `QUESTION` and message status `SENT`. Existing runtime enum and SQL/update transition behavior remain authoritative; this extraction adds no new state transitions.

Source files must remain under 500 physical lines. Add cohesive repository responsibilities rather than numbered fragments or facade mixins. Any schema, transaction, repository API or compatibility change requires this guide to be updated in the same task. Do not claim runtime compatibility, concurrency behavior or resilience as verified without execution evidence; the user currently prohibits tests/build/lint/startup.

## Final review additions
Record.to_dict owns standard dataclass serialization; specialized User projection still excludes password_hash. Shared row_mapping helpers retain each prior strict/tolerant JSON behavior. Canonical row mappers own workflow, user, invitation, connector/tool, message, department-grant, project and skill get/list projections.

Additional instance methods: save_workflow_step_run(record) writes the existing workflow_step_runs fields in one connection transaction; claim_waiting_parent(task_id) owns the existing conditional parent-state claim; retarget_interaction(interaction_id,target_approver_id) updates only the existing approver column. No table/column migration is introduced. Repository-level policy differences (agent MCP opt-out/globs versus explicit department grants) remain distinct rather than forced into an unsafe generic permission helper.


## Current master integration: revisions, authoring and workflow origin

Workflow now carries `revision: int = 1`; WorkflowExecution includes nullable `payload_hash`. `WorkflowRevisionConflict` remains publicly importable from persistence. Definition creation writes v1 history; `update_workflow` retains incoming actor_id/actor_label/change_summary/expected_revision keyword parameters and performs current-read, optimistic check, effective-change detection and snapshot append under one BEGIN IMMEDIATE transaction. No-op edits add no history. Explicit null clears description/department_id/cron_expression; other absent/null values retain upstream rules. History snapshots contain configuration fields and omit webhook tokens. Schema initialization adds revision/history and one Legacy baseline without inventing earlier changes.

Execution APIs accept payload_hash and initial status, list/filter executions, resolve active or recent completed cache entries, and update started_at/sandbox_path/hash fields as in current master. `save_workflow_step_run` is an upsert by stable step ID: callers can persist RUNNING before inference, then final/paused outcome with the same task mapping. It includes nullable error_message and updates the stored observed outcome without inserting duplicate step records.

TasksRepository provides `get_workflow_task_contexts`, `get_task_workflow_context`, and `list_task_runs(..., execution_scope='all')`; supported scopes are all/office/workflow. The recursive workflow-step/parent/root lineage CTE is retained. Shared agent definitions are never mutated to tag workflow origin.

Department budget conversion preserves zero as an explicit budget. Monthly spend is computed from `workflow_executions` in `departments.py` (the `workflow_assistant_*` tables and spend query were removed on 2026-10-31).

All compatibility methods and the two legacy workflow field/CTE constants are explicitly routed through legacy_api.py to their repository owners. The refactor's connection, mapping, task-claim and resource lifecycle changes were retained. No database migration or other code was executed during source merge.

## Baseline reseed tenant claiming (2026-10-31)
`MaintenanceRepository.clean_database(seed_baseline=True)` automatically calls `claim_orphaned_records` for the primary existing organization after reseeding baseline agents so reseeded agents inherit the organization and default department rather than remaining `NULL`.

## Workflow creation chat records
workflow_schema initializes new `workflow_builder_jobs`: id PK, organization_id/user_id/department_id (FK cascade), request_hash, request_json, status, result_json, error, provider_id, model_id, input_tokens/output_tokens default0, nullable cost_usd, cost_source, nullable workflow_id, created_at and deadline_at. A partial unique index on department_id WHERE status='GENERATING' serializes chat inference in a department. No removed assistant tables or modules are recreated. Each request stores its conversation and authoritative reply. Job workflow_id reserves one stable creation ID; retries recover the same workflow. Terminal records have no automatic retention cleanup in this version.
WorkflowsRepository.create_workflow adds internal is_active:bool=True and writes that value in the initial INSERT/revision. Chat passes false, avoiding a temporary active/scheduled window; existing callers keep the true default. DepartmentsRepository.get_department_monthly_spend now includes workflow_builder_jobs cost_usd with cost_source=API_KEY for the current month. Subscription chat usage is excluded.

## Trusted connector scopes and receipts
workflow_schema now initializes workflow_execution_tool_contexts(execution_id TEXT PK/FK workflow_executions ON DELETE CASCADE,context_json TEXT NOT NULL) and workflow_tool_scopes(task_id TEXT PK/FK task_runs.run_id ON DELETE CASCADE,execution_id TEXT FK workflow_executions ON DELETE CASCADE,scope_json TEXT NOT NULL). Context JSON holds org/department/initiator and a frozen channel binding; step scope JSON holds org/department/agent/workflow/initiator, finite deadline and fixed implemented tool/resource entries. No credentials are stored in these manifests and no HTTP request can supply their identity. They are created by the trusted engine/step runner, not authoring/model arguments.
Existing mcp_tools holds deterministic tool_exec_<hash> implementation metadata. mcp_tool_calls records call_exec_<hash> actual calls, call_denied_<uuid> policy failures and call_notify_<execution> notifications. STARTED is committed before external I/O; COMPLETED requires acknowledged output. Duplicate or ambiguous delivery is not replayed. Safe arguments exclude message bodies/credentials (message SHA256 only); read result projections stay in private application audit storage. No immutable external audit ledger or retention worker is introduced. Cancelled task status is persisted before further tools can be authorized.

Execution tool context JSON additionally stores nullable notification_error through a short BEGIN IMMEDIATE read/modify/write. This preserves frozen identity/binding fields and makes optional delivery failures inspectable without changing the primary execution status or creating extra notifications.

## User departments ID normalization (2026-11-01)
`UsersRepository.get_user_departments` selects `d.id as id, d.id as department_id` so returned department membership rows always populate both `id` and `department_id` keys.

## Organization runtime credential storage
`runtime_settings.py:OrganizationRuntimeSettings` scopes all reads/writes by organization_id, without global fallback. `organization_schema.initialize` adds organization_runtime_settings (organization_id,key,value,updated_at; composite PK), organization_provider_credentials (organization_id,provider,ciphertext,nonce,version,updated_by,updated_at; composite PK), and organization_provider_credential_events (id,organization_id,provider,action,actor_id,created_at). Each references organizations ON DELETE CASCADE. AES-256-GCM AAD binds organization+provider using PLATFORM_SECRETS_KEY. Atomic save validates/encrypts before writing; replace/revoke emits metadata-only REPLACE/REVOKE records in the same transaction. Versions are random positive 62-bit IDs so revoke/recreate never resets a stale worker to version 1. No legacy credentials are automatically migrated. No execution checks run.

## Hosted request budget ledger
hosted_budget.py is initialized by organization_schema. hosted_model_requests columns: id PK; organization_id/department_id FKs cascade; execution_id/task_id/model; reserved_micros INTEGER>=0; charged_micros nullable; state RESERVED/SETTLED/UNKNOWN; pricing_json,usage_json,created_at; department/date index. reserve uses BEGIN IMMEDIATE plus current spend and held reservations; settle is repeat-safe from RESERVED only. UNKNOWN/crash reservations never expire automatically. Settled configured-rate estimates not yet booked by workflow totals add to monthly spend; unsettled reservations are separate reserved_usd in check_department_budget and never shown as actual spend. No prompts, provider keys or response bodies are stored. Existing Direct API calls do not yet reserve per call; global mixed-backend race-free budgeting is not claimed. No migration/runtime executed.


## Catalog ownership and explicit access lab (2026-11-05)
organization_schema adds access_resource_owners(resource_type TEXT,resource_id TEXT,
organization_id TEXT NOT NULL FK organizations ON DELETE CASCADE; composite PK type/id).
Only new explicit tenant-owned custom skills/templates receive rows; legacy globals are not
automatically assigned. Project skills inherit their existing project's owner. Catalog ID
namespacing prevents new cross-tenant collision/upsert. No auth action auto-claims orphaned data.

access_lab.create_access_lab(existing_database, new_credentials_path) uses one BEGIN IMMEDIATE
transaction, INSERT-only unique fixture IDs, canonical password hashing loaded without backend
startup and a private O_EXCL0600 credential file outside the checkout. It creates2 orgs,6 depts,
26 users,12 agents,6 inactive workflows/revision1 snapshots,2 shared projects,2 private skills,
2 templates and2 disconnected connector fixtures with Engineering-only read grants. No existing
rows/grants are modified. No provider keys, cron, webhooks, executions or sends. Entry is the
single demo_data.setup_access_lab registration function via create_access_lab.py --apply.
See ../../docs/access-control-audit.md. The user explicitly authorized this additive data setup;
local runtime verification remains prohibited.

The user-requested lab data was explicitly inserted with marker10da4d25; read-only SQL confirmed
2 new organizations,3 departments/13 users each and no model keys, connected connectors or runs.
The private credential file is outside source control. No application/tests were started.


workflow_approvals_schema initializes workflow_approvals: id PK, execution_id FK, step_run_id,task_id,organization_id,department_id,workflow_revision,status,config_json,subjects_json,report,created_at,expires_at,resolved_at,resolved_by,error,receipts_json(default[]). States NOTIFYING/PENDING/RESOLVING/APPROVED/REJECTED/EXPIRED/EXPIRING/FAILED. API GET lazily resolves expired pending gates. Execution dedup includes unexpired PENDING/RESOLVING WAITING_APPROVAL records; expired approvals do not block new runs. No live migration/database initialization executed in this task.


AI-15 migration decision: preserve existing workflow revisions, approval/call receipts and denials while adding versioned policy/bindings/checkpoints in later owning tickets. P00 performs no schema/migration/data writes. Unknown grants remain inert and read wildcard cannot become write authority. No auto-claim, identity link, credential copy or replay of completed/unknown external writes.

## AI-16 additive capability policies
organization_schema invokes governance_schema.initialize. capability_policies columns: organization_id, scope_type organization|department, scope_id, revision>0, document_json, updated_by, updated_at; primary key organization_id/scope_type/scope_id. capability_policy_revisions adds revision to that primary key. governance.store uses BEGIN IMMEDIATE CAS and one atomic current/history update; validation reads locked previous document. Unset policy is virtual revision0 inherit; no legacy grants/backfill/credentials change. Execution captures both policies in one SQLite read snapshot. See docs/architecture/capability-policy-v1.md.

## AI-18 policy retention/rollback limits
See ../../docs/architecture/p01-governance-api.md for exact table columns/keys and ../../docs/governance-policy-guide.md for rollout. Policy repair is a newly validated CAS revision by an authorized personal administrator, not SQL mutation/deletion of history or frozen contexts. New typed snapshots are stored in existing workflow_execution_tool_contexts.context_json; historical missing snapshots are not reconstructed. Additive SQLite tables do not imply a PostgreSQL/RLS migration or safe downgrade to a binary that ignores typed policy. No working DB migration or retention change was performed for AI-18.

## AI-19 audit JSON additions
No schema columns/tables change. Existing mcp_tool_calls records hold deterministic call_merge_ intent/acknowledgement; arguments/result include approval/actor/agent/resource/SHA/time evidence. workflow_approvals.receipts_json retains STARTED/COMPLETED/NOT_DISPATCHED/UNKNOWN detail. Existing call status FAILED can contain UNKNOWN in result; do not treat it as proof that no external write occurred. Preserve ambiguous claims and prior receipts across recovery. See ../../docs/github-pr-governance.md.

## AI-22 channel binding registry

`organization_schema.initialize` creates `channel_bindings` through `channel_bindings.initialize`. Organization, optional department, connector, provider and exact channel form the immutable scope and identity. Independent flags are `send_notifications`, `trigger_workflows`, and `approve_decisions`. Revision checks, role revalidation and projected `audit_logs` writes share a transaction. See [the registry contract](../../docs/channel-bindings.md) for columns, cascading ownership and audit actions.

Channel binding provider is an extensible text ID. Registration checks the trusted adapter and exact configured connector channel in the same transaction as the binding and audit insert.

external_identities.py initializes identity_challenges (digest, org/connector/user, credential version, Unix issue/expiry times, verified subject and consumption) and external_identity_links (org, connector, user, provider account, subject, creation time). Writes use SQLite transactions for replay safety and metadata-only audit.

AI-26 list_managed and revoke_managed use tenant/department membership and the current connector grant. Revocation invalidates the linked user’s open challenges on that connector and atomically audits EXTERNAL_IDENTITY_REVOKED against the verified manager actor. Shared links require organization-admin authority.

AI-28 initializes channel_ingress_events, channel_ingress_outbox, channel_ingress_limits and channel_ingress_failures with connector-scoped dedup, atomic staging and fenced retries. See [the storage contract](../../docs/channel-ingress.md#storage-contract).

Channel ingress failure buckets accept providers from INGRESS_ADAPTERS. Inbox and outbox identities remain provider-neutral.

channel_ingress_trigger_inputs stores bounded sanitized text separately for active opted-in workflows with an exact trigger binding and active connector grant. Claims omit expired text; staging and claims prune expired rows, and settlement deletes terminal input.

channel_trigger_dispatches records event/workflow uniqueness, execution ID, saved workflow revision, binding ID, principal and linked sender. Reservation and the QUEUED execution insert share a transaction.

Channel trigger reservation and admission resolve linked identities and recheck current policy inside their SQLite write transaction. resolve_user accepts an existing connection to preserve that snapshot.

workflow_dag_approvals stores a revisioned checkpoint and pending/approved/rejected/timed-out/claimed state per execution and step. workflow_dag_approval_votes enforces one decision per user per approval. Suspension atomically changes the execution to WAITING_APPROVAL. Vote counting rechecks current roles and excludes the initiator.

DAG suspension inserts a WAITING_APPROVAL step run and persists execution totals atomically. Rejection and timeout fail both records. claim_resume verifies exact workflow scope and revision, active initiator and current quorum, then marks the approval CLAIMED, the barrier COMPLETED and the execution RUNNING in one transaction.

AI-34 expires pending or approved-but-unclaimed waits at TTL. Inbox returns bounded excerpts and costs, current role eligibility, quorum and a cursor. The worker consumes durable approved rows and fails closed if continuation is no longer eligible.

DAG approval vote eligibility excludes both the initiator and the recorded author of the pinned workflow revision.

dag_channel_deliveries records approval, exact binding, token digest, Telegram receipt and rendered state. dag_channel_callbacks records callback ID, actor, action and time atomically with the vote.

pr_channel_deliveries references workflow_approvals and stores the binding, token digest, exact provider receipt, rendering state and one callback decision. RESOLVING and the callback decision commit together. The worker consumes that decision once.

Terminal Telegram claims pin identity_link_id in pr_channel_deliveries. Every resolver authorization check requires the same link row; unlinking and relinking cannot revive a consumed decision.
DepartmentPermissionsRepository resolves effective GitHub connector grants from same-organization connected connectors when no department row exists. Connector configuration.department_default_tools can override the built-in implemented operation list. An inactive department row suppresses inheritance; revoking an inherited grant creates this row. Active department rows supply their own tool list.
inherit_department_github_access atomically clears a department override only when the same-organization GitHub connector has an enabled default.
PR approval card delivery and edit projections resolve step_key from the associated execution step run.

SQLite skill migration adds skills.organization_id (organization FK with ON DELETE CASCADE), skills.is_system (INTEGER DEFAULT 0) and idx_skills_org. Backfill uses the current project organization when it agrees with any recorded owner, or the recorded owner for projectless skills. Legacy ownerless rows stay out of tenant APIs. Department rows add parent_department_id (department FK with ON DELETE SET NULL), plugins_source_mode and plugins_git_repo. Creation requires a same-organization parent.

The DatabaseManager legacy facade exports the scoped update_skill repository method.

DAG approval history queries recorded decisions across revisions by department and optional execution. CLAIMED is exposed as APPROVED, with recorded vote counts.

DAG approval listings derive decision_source from the recorded decision actor and associated Telegram callback receipt. Decisions without a human actor have no source.

The DAG decision source matches the final actor to the callback receipt by approval and user. Their atomic writes can cross a clock-second boundary.

dag_channel_deliveries and pr_channel_deliveries add nullable claimed_at Unix seconds. Workers mark claims older than 300 seconds, including legacy untimed SENDING rows, UNCONFIRMED. The worker never requeues an ambiguous send.

`workflow_approvals` now uses `UNIQUE(execution_id, position)` with zero-based `position` and `remaining_json` (ordered remaining subjects, default empty array). A partial unique index admits one active NOTIFYING/PENDING/RESOLVING/EXPIRING row per execution. The schema migration copies legacy approval and PR delivery rows together so IDs, decisions, foreign keys and receipts survive. The callback claim clears the card edit backoff to give feedback before GitHub processing. The channel worker's existing once-consumed claim still requires reconciliation if interrupted.

Slack and Telegram use the same delivery and callback tables. Legacy bot_id stores the verified provider account (Slack workspace ID, Telegram bot ID); message_id stores Slack message ts or Telegram integer ID. Terminal resolution checks the saved identity link against the binding provider.

channel_trigger_classifications is keyed by event/workflow and records revision, binding, sender, principal, state STARTED/MATCH/NO_MATCH/UNCERTAIN/ERROR, categorical reason, confidence, model/provider and update time. The row cascades with event/workflow retention. No message text or provider response body is stored.

idx_channel_dispatch_workflow indexes workflow_id/event_id for trigger quota and cooldown lookups. Dispatch reservations, including runs that later fail, consume the configured allowance.

workflow_approvals adds advance_pending (default 0) and advance_claim_until (epoch seconds). A confirmed merge sets advance_pending; worker claims fence advancement and are cleared on finishing.

DAG checkpoint_json optionally stores approved_pr_write with step_key, fingerprint and description. Approval inbox projects the exact action text into the existing output excerpts.

## AI-52/55 archive-only execution profile

execution_migration_spec.py defines a trusted version2 profile: configuration plus
14 channel/identity/execution/frozen-context/approval/vote/delivery/callback tables
(29 total). execution_snapshot.py validates exact scope/revision/sequence/JSON;
execution_source_ownership.py checks surviving historical references in the same
SQLite snapshot without recreating deleted identities. Shared configuration
extraction/import now uses trusted profile attributes; v1 defaults/signatures stay
unchanged. execution_postgres.py adds atomic source-preserving import and RLS
execution_recovery_holds keyed by organization/execution with source digest,
categorical reasons and replay_allowed=FALSE enforced by CHECK. Missing or changed
holds on retry fail. No state rewrite, recovery worker or release API.
postgres_execution_history.py provides mandatory-current-validator read-only
execution summaries, bounded approval evidence and private frozen-context inspection;
workflow/policy writes and live policy capture fail. CLI profile execution-history
requires a fresh compatible namespace; no v1 in-place upgrade. No routes/adapters
activated and no tests/extraction/migrations run. Full contract:
../../docs/architecture/ai-52-execution-history-migration.md.

## AI-52 configuration migration and PostgreSQL configuration store

configuration_migration_spec.py defines 15 explicit identity/department/connector,
workflow/history/secret, capability-policy/history and organization runtime/credential
tables. configuration_snapshot.py reads one explicit existing SQLite file in a
read-only transaction, rejects schema/ownership/reference/history drift and produces
counts/digests without exposing payloads. No implicit tenant ownership or decryption.
configuration_postgres.py applies a preview-hash-bound snapshot atomically into a
dedicated versioned/fingerprinted-inventory namespace with composite tenant FKs, RLS and
target re-read/checksum verification. Same snapshot is verified idempotently;
changed snapshot/nonempty or modified target fails without upsert.
postgres_configuration_store.py adds internal scoped workflow get/update with CAS,
semantic JSON no-op and atomic revision append; policy save with parent locking,
CAS/history and mandatory current-state validator; two-layer capture in one SQL
snapshot. It is not a full facade replacement and cannot mix SQLite authorization
with PostgreSQL attempts. CLI at migrate_configuration.py defaults to preview.
Exact contracts and remaining execution/approval/budget migration gates:
../../docs/architecture/ai-52-configuration-migration.md. No runtime verification
or real database extraction/migration performed.

## AI-52/55 opt-in PostgreSQL Runner slice

runner_postgres.py and runner_postgres_effects.py implement an inactive alternative
backend for AI-56's sandbox_runner_attempts contract, not a parallel active journal.
Companion runner_postgres_schema.sql explicitly bootstraps installations, attempts,
effects and history with composite tenant keys, no cascade, ENABLE/FORCE RLS and
transaction-local tenant context. create/get/claim/renew/revoke/recovery rotation
use installation-before-attempt row locks; current revision/token/owner epoch and
database time fence leases. IN_FLIGHT/UNKNOWN effects forbid automatic takeover.
reserve -> INTENT; begin -> IN_FLIGHT once; settle -> SUCCEEDED/FAILED/UNKNOWN,
with late UNKNOWN -> terminal receipts retained after revoke/expiry. Effect identity
is organization/execution/effect ID; changed digest conflicts across retries.
No reset/replay or cross-attempt rebinding. Receipts require trusted broker evidence.
Explicit connection_factory DSN and caller-owned initialize only; no facade/startup
wiring, SQLite import or platform PostgreSQL compatibility claim. Full columns,
transactions, caveats and remaining migration gates:
../../docs/architecture/ai-52-55-runner-persistence.md. Tests added but unexecuted.

## Frozen explicit approval modes
workflow_dag_approvals.policy_json stores mode=CONTINUATION|INDEPENDENT; absent means
legacy INDEPENDENT. _eligible shares current roles/status with dashboard, provider
callbacks, counted quorum and claim_resume. Only CONTINUATION permits initiator or
revision author; it grants no role or identity. Invalid modes fail eligibility. A
checkpoint carrying approved_pr_write cannot suspend/vote/resume with CONTINUATION.
Inbox items add mode. No columns, migration or existing-policy rewrite.


## Scoped ingress verification
channel_ingress.claim(db, now=None, *, event_id=None) optionally selects one exact event and scopes expired-input deletion and exhausted-lease failure updates to that event. Missing/finished selections return None and never fall through to another job. Omitted selection retains existing global worker behavior, leases and deduplication. This is an internal operational boundary, not an authorization API.


## PostgreSQL acceptance CI
Existing Runner/configuration/execution-history PostgreSQL contracts are now selected by a dedicated required CI job using a real disposable server and non-BYPASSRLS role. This verifies implemented slices only; full platform migration/cutover, key recovery and active Runner wiring remain separate acceptance gates.


## PostgreSQL operation-intent journal
PostgresRunnerOperations records opt-in Provision/Start intents separately from
owner leases. begin requires the exact revision and current owner, plus current
Ready evidence for Start. It writes STARTED and a distinct operation_token
before transport. Resources must match immutable plan kind/name. Repeated UIDs
are idempotent and replacements fail. UNKNOWN revokes, preserves token and
late UID evidence, and blocks takeover. NOT_DISPATCHED is forbidden after
relevant resource acknowledgments. The separate Ready coordinator settles
verified preparation. Running and Released require further evidence. Cleanup
intents are owned separately below. Explicit initialization adds
operation_token. Existing in-flight rows without one remain fenced for
reconciliation. The intent journal has no startup registration.

## AI-55/56 PostgreSQL cleanup intents

`PostgresRunnerCleanup.begin(..., expired_only=True)` accepts only Stop on an
exact acknowledged Job UID. After locking the attempt it checks that the plan
fingerprint and persisted deadline agree and that PostgreSQL time reached the
deadline. It shares the existing atomic revocation and cleanup claim and
records `DEADLINE_STOP_STARTED`. Lease expiry alone does not authorize this path.
`expired_jobs` returns at most 100 candidates within the requested organization
and installation, ordered by `(deadline_at, attempt_id)` using PostgreSQL time.
It excludes Released attempts, unresolved cleanup and acknowledged Job deletes.
Definitely unsent Job cleanup is eligible again after 30 seconds. Candidate
enumeration does not acquire dispatch authority.

runner_postgres_cleanup.PostgresRunnerCleanup.begin(org,attempt,revision,operation,resource)
accepts Stop for an acknowledged Job or Delete for an acknowledged resource. Exact
kind/name/UID and attempt revision are required. Installation -> attempt -> cleanup
locks serialize dispatch. begin revokes execution and moves it to Stopping in the
same transaction as STARTED plus an independent operation token. Existing creation
claims, late UIDs and external-effect receipts retain their original identities.
Cleanup can retire known resources after execution expiry/revoke/restore; trusted
internal callers must authorize this action separately from execution ownership.

sandbox_runner_cleanup has composite PK organization_id/attempt_id/cleanup_id, a
tenant FK to attempts, operation, resource_kind/name/uid, plan_sha256, recovery_epoch,
operation_token, state, acknowledged_uid, revision and updated_at. The ID hashes the
operation and exact target. FORCE RLS uses the journal tenant context. A partial
unique index admits one STARTED/UNKNOWN cleanup per attempt. Only NOT_DISPATCHED can
be reclaimed with a new token. finish accepts NOT_DISPATCHED, UNKNOWN or
REQUEST_ACCEPTED with the exact acknowledged UID. Duplicate identical receipts are
idempotent; UNKNOWN can retain a late REQUEST_ACCEPTED receipt across recovery.
Acknowledgement is transport evidence only; termination/Released requires separate
verification. Tokens stay private. Explicit initialization owns the additive table;
startup, transport, workflows and active databases are outside this source slice.

PostgresRunnerCleanup.require_dispatch(org,attempt,cleanup_id,token) repeats locked
STARTED-token, revoked-attempt, immutable plan and installation recovery-epoch checks
immediately before the injected Kubernetes cleanup transport can send DELETE.
Recovery rotation invalidates further dispatch while finish can retain a late UID
acknowledgement. The adapter contract is owned by runner/AGENTS.md.

## AI-52/55 immutable artifact persistence
artifact_blobs.py owns explicit local backend-only tenant/content-addressed immutable objects (16MiB maximum), no-follow descriptor operations, fsync publication and checksum/type/size verification. artifact_postgres.py provides explicit initialize plus PostgresArtifacts(journal,blobs,authorize): commit writes blob before immutable manifest; promote performs pinned-base CAS under installation→attempt→head locks; read_current exposes only promoted verified data with current transactional policy and live attempt ownership. New agent_artifact_manifests, agent_environment_heads and agent_artifact_promotions have composite tenant keys/FKs and FORCE RLS. History reuses the Runner journal. Commit/promotion recheck lease after file I/O or lock waits; revoke/recovery and stale-owner writes fail. Callback must lock current PostgreSQL policy; no production policy adapter, startup/runtime wiring, executable restore, GC or full migration is provided. Exact fields, API, retention and crash contracts: ../../docs/architecture/ai-52-artifact-promotion.md.

Artifact persistence local acceptance on 2026-11-27: 19 new and36 existing PostgreSQL contracts passed (55 total, zero skips) against disposable PostgreSQL14.18/restricted role and real local files. PostgreSQL17 CI selection is configured but not yet executed for this change.

## AI-58/65 artifact access source slice
artifact_access.py adds PostgresArtifactAccess with mandatory current transactional source/management validators, immutable pre-output input receipts, intersected audiences and transitive lineage. PostgresArtifacts accepts access= on the same journal; commit/promote/read recheck current sources, ancestor integrity/retention and sticky quarantine after I/O/lock waits. Missing validators cannot downgrade bound/shared/source-bearing artifacts; legacy/no-receipt data stays creator-private. Explicit initialization adds agent_artifact_inputs (tenant/attempt PK+FK, inputs_json) and agent_artifact_quarantine (tenant/snapshot PK, installation, actor, categorical reason/time, composite FKs), both FORCE RLS. Quarantine takes installation UPDATE versus artifact SHARE and preserves heads/receipts. No production adapter, broker or API wiring. Contract: ../../docs/architecture/ai-58-artifact-access.md. Tests/build/typecheck/runtime were explicitly declined; prior artifact evidence does not cover this change.
# Inactive Runner cluster dispatch authority

postgres_policy_capture.py supplies PostgresPolicyView.capture_capability_policies
(org,department) as a native governance.store.capture port, using its existing
cursor and app.current_org_id. Organization SHARE precedes department/policy SHARE
locks; governed policy writers' organization UPDATE also fences first insertion
of absent policy rows. It returns the same current organization/department policy
shape, strict parsed documents, virtual revision0 defaults and DB UTC captured_at.
No SQLite SQL shim/connection, fallback, new schema or execution authority.
Callers must acquire organization/policy scope before installation→attempt→effect
locks; do not call this port after acquiring Runner locks in a competing order.
The full evaluator resource/budget/runtime adapter, immutable authority capture,
governed grant writers and actual cutover remain open; GitLab is still ungrantable
in the implemented registry. Real PostgreSQL source cases were not run.

artifact_input_assembly.PostgresArtifactInputAssembler(artifacts).assemble(org,
attempt,token,epoch,*,sources) composes canonical opaque inputs with exact read_base
and mandatory current transactional source/access checks. Input receipt parents
must equal only the exact base or []; supplied+inherited source descriptors must
equal the bound inventory. Final UTF8 JSON bytes SHA256 must match plan.input_sha256.
Current permissions, lineage/quarantine and ownership/lifetime are revalidated
before returning bytes. No input file/restore/upload, HTTP endpoint, new schema,
default configuration or Ready/runtime activation. Approved planning capture,
GitLab checkout and point-of-use delivery remain gates. Contract:
docs/architecture/ai-57-input-assembly.md. Source cases were not run.

artifact_base.py owns PostgresArtifacts.read_base(org,attempt,token,epoch), the
inactive trusted-input path for exact plan.base_version. read_current remains
head inspection and must not supply execution inputs. Base0 returns no inherited
artifact even when a newer head exists. Positive bases require matching head
installation/agent ownership, exact scoped promotion version, immutable manifest
provenance/epochs and opaque-data/untrusted type. A pre-bound agent_artifact_inputs
receipt must contain that snapshot and the plan input digest; access validator
is mandatory. Current permissions, retention, full input lineage and quarantine
are checked before/after blob I/O with lease/deadline recheck. Head SHARE lock
preserves environment ownership through the read. No latest-head fallback,
filesystem restore, config/home loading, new schema, active wiring or Ready claim.
The complete assembled input digest/staging and current production validators
remain separate gates. Source PostgreSQL/file cases were added but not run.

runner_cluster_dispatch.PostgresClusterCreateAuthority is a host-only transport
callback bound to immutable plan, owner_token/epoch and operation_token. Under
installation→attempt locks it checks current lease/recovery/revocation, operation,
ordered acknowledged resource prerequisites and exact durable namespace UID.
Mandatory current_policy(cursor, plan) reads current authority and must return
exactly True without transaction changes or external I/O. There is no default.
It atomically inserts an IN_FLIGHT sandbox_runner_effects row and history event
CLUSTER_CREATE_DISPATCH_STARTED before returning True after commit. Stable effect
ID cluster-create:{attempt_id}:{kind} prevents another dispatch; unresolved effects
block progression. No new schema, default connection or runtime wiring.
This authorizes only create, never cleanup; it does not settle a result, record
UIDs or advance lifecycle states. A future trusted controller must retain late
UIDs and settle receipts; failures/crashes after commit remain unresolved.
HTTP request hashes come from the trusted closed renderer, not end users; this
callback alone does not inspect request bodies or enforce server admission.
The post-commit dispatch race requires server-side epoch/namespace/deadline fencing.
Source cases use disposable real PostgreSQL and remain unexecuted.

runner_cluster_receipts.PostgresClusterCreateReceipts(authority).acknowledge(
request_sha256, resource) is a separate host-only explicit result path, not an
endpoint. It locks installation→attempt→effect, requires original operation and
ownership tokens/epoch, exact stored plan and dispatched request digest, and
atomically stores the validated OwnedResource with a SUCCEEDED create effect.
receipt_json is canonical {kind:kubernetes-create,resource:{kind,name,uid}};
CLUSTER_CREATE_ACKNOWLEDGED and RESOURCE_ACKNOWLEDGED share that transaction.
Exact repeats are idempotent; replacement UIDs, wrong digests, undispatched or
FAILED effects reject. Late IN_FLIGHT/UNKNOWN results may settle after recovery
or cancellation; attempt revocation, UNKNOWN operation and lifecycle stay fenced.
Metadata-drift error.resource is cleanup provenance only and must not use this
success path. _record_resource(cursor,row,operation_token,resource) is the shared
private implementation also used by public record_resource; caller owns locks.
No new schema, connection, dispatch, readiness, cleanup or runtime wiring.

PostgresClusterCreateReceipts.fail(request_sha256, kind, ClusterTransportError)
matches the original committed dispatch under installation→attempt→effect locks.
It atomically retains an optional UNKNOWN late UID, records effect FAILED for
REJECTED or UNKNOWN for UNKNOWN/NOT_DISPATCHED, sets revoked=True and operation_state
UNKNOWN without clearing its token, and enters CleanupFailed (preserving Stopping).
FAILED receipt_json is canonical {kind:kubernetes-create-rejected,resource_kind,
code}; UNKNOWN stores no terminal receipt/body. History CLUSTER_CREATE_FAILED or
CLUSTER_CREATE_UNKNOWN shares the transaction. Repeats are idempotent with exact
terminal provenance; SUCCEEDED/FAILED cannot be rewritten. An existing UID for
that kind contradicts definite rejection. NOT_DISPATCHED cannot reset an already
committed intent: actual unsent reconciliation remains separate future work.
This path never authorizes replay or readiness/termination. No runtime executed.

The opt-in SQLite schema tracks exact run ownership, writer attempts, frozen generations, verifier receipts, publication intents and Docker resource identities. Shared checkpoints require INDEPENDENT mode and select approved continuations for the owning host. See ../../docs/architecture/ai-82-shared-workspace-ownership.md and ../../docs/architecture/ai-84-shared-workspace-publication.md.

shared_execution_ids returns membership for execution IDs after route scope checks. It accepts an uninstalled optional shared layout and identifies admitted or materialized shared runs for response path redaction.

`workflow_pr_impact_events` stores normalized tenant/connector/installation
PR identity, head ref and SHA, provider timestamps, review event keys and merge
commit. Deduplication uses provider-natural keys on the same cursor as the
current connector check. Populated impact history blocks operational-history
export for that tenant until an explicit migration inventory exists.

`workflow_pr_impact_reverts` keeps the verified original merge and candidate
SHAs, branch, observed target tip and verification time. Reconciled
observations and the optional revert receipt commit in one transaction.

`workflow_pr_impact_scans` records a per-publication next scan time and a
five-minute lease. A new scan can claim an expired lease. Only the current
lease can settle.
The scan schedule and verified evidence commit in the same transaction.
This table is included in the impact migration guard.

`workflow_evaluation_run_revisions` pins execution, tenant, department and
the immutable rubric digest. `workflow_online_evaluations` uniquely claims a
run/rubric/provider/model and stores scores and hashes. Budget-unavailable
or predispatch failures can retry. Interrupted potential dispatch stays
fenced, with unknown charges held in the hosted usage ledger. Populated
online evaluation tables require a separate operational migration inventory.
With a selected judge, `candidates` also reports `already_recorded` for its
exact rubric and model claims, excluding retryable predispatch failures. This
snapshot is advisory. The transactional claim still decides who can dispatch.

`workflow_evaluation_jobs` binds one sampled run to its original personal
initiator. QUEUED and expired LEASED records can be claimed together with
their immutable run provenance. Only a current 120-second lease can settle
or defer. Model dispatch still uses the shared at-most-once score journal.

storage.workflow_interruption is an offline SQLite operator command. A consumed
resource claim, current organization and department, exact recursive task origins,
released workspaces, settled calls and fresh installation-bound Ed25519 statement
are required. BEGIN IMMEDIATE covers snapshot verification, RUNNING to FAILED or
CANCELLING to CANCELLED, eligible task/step closure, signed audit_logs insertion
and lock removal. No migration, startup worker, refund or replay. See the
[runbook](../../docs/operations-runbook.md#interrupted-resource-owners).


Conversation clearance is an exact agent/conversation/project/task CAS. Scoped activation closes only matching visible sessions. DAG approval claims and interactive checkpoint budgets use the current writer connection; NULL monthly budgets retain the 100 USD default. Resource cleanup flags require an actual execution update or acknowledged cancellation, and stop acknowledgement atomically transitions settled `CANCELLING` step rows to `CANCELLED` once all owned tasks and repository workspaces are terminal/released.


workflow_interruption's v2 automatic path shares the offline v1 snapshot and retirement transaction, but uses the application's current source authority, a fresh 256-bit nonce and signed evidence_sha256. The candidate scan is bounded and excludes unconsumed/terminal claims; changed snapshots, stale proof and stopping workers leave ownership intact.
