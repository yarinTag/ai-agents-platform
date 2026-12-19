# AI-52 / AI-55 operational persistence migration

For an installation using the newer workflow capabilities, the separate
[workflow-history v5 profile](ai-52-workflow-history-migration.md) captures
the previously excluded Cron, resource, session, impact, evaluation and
tool-output evidence. The v4 contracts below describe the unchanged legacy
inventory and signature.

The source inventory recognizes `task_tool_outputs` as local diagnostics.
Its saved output bytes are excluded from v4 capture, and the imported event
history can contain availability markers for pages that stayed on the
source. Diagnostic rows do not alter the v4 snapshot digest.

The v4 inventory requires the selected tenant to have no interactive workflow
session or runtime turn records. Mailbox inputs and DAG checkpoints depend on
their owning session and require a separate migration contract.

Resource lock owners and the debounced webhook outbox require a separate reviewed
inventory. The v4 profile refuses capture for a tenant with records in these tables.

The v4 operational profile refuses capture for a tenant with workflow Cron
configuration or delivery records. Cron authority and queue receipts require a
reviewed migration inventory before those rows can be exported.

The current v4 inventory has 62 tables, including task_read_contexts(task_id,
context_json) scoped through the owning task. Strict version1 metadata must match
the root task's agent/project/org; deleted principal IDs are preserved as evidence.
Each context receives an ARCHIVE_ONLY/current-authority-review recovery hold with
replay_allowed=false. Import never reactivates a personal task binding. This changes
the schema signature: an already initialized older v4 target requires a separately
reviewed upgrade or fresh staging schema; no automatic target/source migration runs.

Source-only preparation continuation: [source freeze and staged cutover](ai-52-source-freeze-cutover.md)
adds exact same-connection extraction under a single-organization writer lock and
separate source control metadata. platform_authority_fence is an explicitly known,
excluded source table; it is not imported as live authority. Existing v4 hashes and
table inventory remain unchanged. No freeze, migration or activation was executed.

Source-only continuation: [current PostgreSQL authority adapters](ai-52-current-postgres-authority.md)
now supply concrete personal/resource validators for these metadata views. Archive
holds/current-policy capture denial and absence of active runtime wiring remain.

Status: source implementation, 2026-11-27. No tests, imports, CLI preview/import,
database connections, builds/typecheck, application startup or provider actions
were executed. The user's implementation/source-review-only instruction remains.

## Profile and scope

`--profile operational-history` is a separate v4 staging/archive profile. It
composes v3's 37 tables with 24 operational tables in one SQLite read snapshot and
one atomic PostgreSQL import (62 source tables total). It reuses the existing
schema/digest-bound import engine; v1/v2/v3 remain unchanged and no existing
namespace is auto-upgraded. It does not switch DatabaseManager or activate an
archive as current policy, a scheduler, a broker or a runtime session.

All 61 table schemas must exactly match the reviewed source inventory. Unknown
source tables reject v4, except explicit global `platform_settings`, optional
standalone `sandbox_runner_attempts` and SQLite internal tables. Platform settings
are not copied into organization authority. Any standalone Runner row belonging
to the organization blocks this profile for separate ownership reconciliation;
it cannot be translated into a new live lease by importing it.

Legacy unowned/global event or audit records with no provable organization anchor
are not claimed. Other tenants and unowned global templates/system skills are
also not reassigned. This scoped relational migration is **not a full backup**:
retain a separate approved full source backup and resolve excluded/unattributed
records before cutover. Filesystem sessions, Git caches, Docker/Kubernetes state,
external effects, encryption-key custody and object-store backups remain separate.

## Fixed source inventory

`migration_queries.ScopedInventory` composes fixed code-owned SELECTs through
explicit ownership anchors. It accepts no user-supplied table names/queries.
Both sides of relationships select candidates so conflicting rows are rejected,
not silently filtered. Source queries run under the existing query-only BEGIN,
with a total default 100000-row bound; extraction never imports application/facade
singletons or reads files referenced by stored paths.

The eight v3 additions and earlier 29 tables retain their contracts. Additional
source columns below are TEXT unless an integer/real column is indicated. Exact
types/keys/queries are in channel_migration_inventory.py and
collaboration_migration_inventory.py; log tables are in operational_migration_spec.py.

| Table | Columns |
| --- | --- |
| org_invitations | id, organization_id, department_id, email, role, invite_token, expires_at, status, created_at |
| identity_challenges | id, digest, organization_id, connector_id, user_id, version, subject; BIGINT created_at/expires_at/consumed |
| channel_ingress_events | id, organization_id, connector_id, provider, account, event_id, event_type, channel_id, message_id, sender_id; BIGINT received_at |
| channel_ingress_outbox | event_id, status, lease_token; BIGINT attempts/available_at/lease_until/finished_at |
| channel_ingress_trigger_inputs | event_id, text; BIGINT expires_at |
| channel_trigger_dispatches | event_id, workflow_id, execution_id, binding_id, principal_id, sender_user_id; BIGINT workflow_revision |
| channel_trigger_classifications | event_id, workflow_id, binding_id, sender_user_id, principal_id, state, reason, model, provider; BIGINT workflow_revision/updated_at; DOUBLE PRECISION confidence |
| channel_ingress_limits | connector_id; BIGINT minute/count |
| channel_ingress_failures | organization_id, connector_id, code; BIGINT minute/occurred_at/count |
| hosted_model_requests | id, organization_id, department_id, execution_id, task_id, model, state, pricing_json, usage_json, created_at; BIGINT reserved_micros/charged_micros |
| workflow_builder_jobs | id, organization_id, user_id, department_id, request_hash, request_json, status, result_json, error, provider_id, model_id, cost_source, workflow_id, created_at, deadline_at; BIGINT input_tokens/output_tokens; DOUBLE PRECISION cost_usd |
| cron_jobs | id, name, description, cron_expression, agent_id, project_id, prompt, input_data, concurrency_policy, misfire_policy, timezone, last_run_at, last_run_id, last_status, next_run_at, created_at, updated_at; BIGINT enabled |
| agent_interactions | id, task_id, requester_agent_id, target_approver_id, interaction_type, title, content, context_data, status, resolution_response, resolved_by, created_at, resolved_at |
| agent_conversations | id, agent_id, project_id, title, claude_session_id, runtime_session_id, task_id, supervisor_session_id, status, created_at, updated_at, channel_key |
| chat_messages | id, conversation_id, agent_id, task_id, sender_type, message_type, content, metadata, created_at |
| project_memories | id, project_id, category, title, content, tags, author_agent_id, created_at, updated_at, source_task_id, source_run_id; DOUBLE PRECISION confidence |
| war_room_sessions | id, title, topic, project_id, moderator_agent_id, participant_agent_ids, status, synthesized_plan, created_at, updated_at |
| war_room_messages | id, session_id, agent_id, message_type, content, created_at; BIGINT round_number |
| agent_messages | id, from_agent_id, to_agent_id, task_id, run_id, parent_message_id, message_type, content, status, metadata, channel_key, created_at, responded_at |
| super_agent_configs | agent_id, project_id, require_human_approval_for, created_at, updated_at; BIGINT can_answer_questions/can_delegate/can_create_subtasks/can_use_mcp/can_make_project_decisions/can_modify_files/can_execute_commands |
| agent_teams | id, name, manager_agent_id, project_id, description, status, created_at, updated_at |
| team_members | team_id, agent_id, role_in_team, joined_at |
| event_log | id, event_type, agent_id, task_id, execution_id, parent_task_id, project_id, correlation_id, payload, source, timestamp; BIGINT sequence_number |
| audit_logs | id, action, actor, entity_type, entity_id, details, ip_address, correlation_id, timestamp |

Source strings, timestamps, token digests, lease tokens, session IDs, active flags,
provider receipts and counters remain exact, never normalized into success/failure.
Reports expose only counts/hashes, scope, held counts and false cutover/replay flags.
Snapshot payloads contain secrets/customer content and are excluded from repr.

## Ownership and lifecycle validation

- Required agent/project/connector/user/department/execution relationships receive
  tenant-composite deferred FKs and current source closure validation. Surviving
  optional historical IDs are checked in bounded parameterized batches; foreign
  or unowned references reject. Deleted historical targets remain raw IDs rather
  than being recreated to satisfy imports.
- Trigger dispatch/classification pins a saved workflow revision. A surviving
  binding must match connector, channel, provider and workflow department. A
  dispatch execution must belong to that workflow. Counter/attempt counts cannot
  be negative; trigger text retains the 2048-character bound. Outbox states remain
  QUEUED/PROCESSING/RETRY/COMPLETED/FAILED; classification states remain
  STARTED/MATCH/NO_MATCH/UNCERTAIN/ERROR.
- Identity challenge consumed is 0/1 and expiry follows issue time. Importing its
  digest/subject/version is evidence only, never a fresh provider proof.
- Hosted reservations retain RESERVED/SETTLED/UNKNOWN, reserved/charged integer
  micro-USD and exact pricing provenance. Negative amounts reject; SETTLED needs
  a recorded charge. An existing execution's department must match. RESERVED and
  UNKNOWN reservations are never automatically refunded, expired or settled.
- Authoring request/result JSON is strict; at most one GENERATING job per
  department remains enforced in validation and a target partial unique index.
  Generation is never restarted merely because imported status is GENERATING.
- Conversation/task agent identities agree; an explicitly specified conversation
  project must match its task. Chat messages agree with their conversation agent.
  Memory tags, participants, metadata and approval flags retain strict JSON/boolean
  validation. Memory/content is archived and never automatically injected into a
  future model context; AI-58/65 input policy still governs consumption.
- Event selection uses explicit tenant payload markers or existing agent/task/
  project/execution anchors. Audit selection also supports current source user
  ID/email and known entity anchors. Strict JSON rejects duplicate keys and nonfinite
  constants; an explicit tenant marker conflicting with anchors rejects. Actor,
  historical session and provider IDs do not become current authority.

No external signature/proof is reverified by this offline import. Its guarantee
is source preservation plus scope/lifecycle checks, not provider acceptance.

## PostgreSQL receipts and replay holds

OperationalHistoryMigration inherits the exact-preview hash, schema advisory lock,
one-transaction import, readback/hash verification, source uniqueness, ENABLE/FORCE
RLS and same-snapshot idempotency. Modified source/target or missing holds reject
rather than upsert/repair. The schema signature is version4 and incompatible with
prior profiles; task and execution holds bind the full selected v4 digest.

New operational_recovery_holds columns:

| Column | Contract |
| --- | --- |
| organization_id | FK to organizations.id; tenant scope |
| source_table, record_key | Together with organization_id form PK; record_key is SHA256 of canonical source primary-key values |
| source_sha256 | Full v4 snapshot digest |
| reasons_json | Sorted categorical reasons, no content |
| replay_allowed | NOT NULL FALSE; CHECK prohibits TRUE |

Every record in invitations, identity challenges, event inbox/outbox/trigger input/
dispatch/classification, hosted requests, authoring jobs, cron, interactions,
conversations, war rooms and agent messages receives a hold, including terminal
records. Every hold includes ARCHIVE_ONLY, plus one applicable reason:
REISSUE_IDENTITY_MATERIAL, DO_NOT_DISPATCH_IMPORTED_EVENT,
RETAIN_UNRESOLVED_BUDGET_RESERVATION, RUNTIME_SESSION_NOT_RESUMABLE or
CURRENT_AUTHORITY_REVALIDATION_REQUIRED. Other relational/content tables are private
archive records with no active consumer. No unhold, claim, callback-confirmation,
schedule-start or session-resume method is supplied. Source rows are not rewritten.

Hold/evidence/receipt writes are atomic. Exact retries verify the entire expected
hold set; missing, extra or changed records fail. The polymorphic operational hold
key is service-validated rather than a dynamic FK to arbitrary source tables.

## Read-only inspection and CLI

PostgresOperationalHistory validates the v4 signature and inherits current-validator
agent/task/execution archive views and mutation/current-policy denial. New exact-ID
methods require validator(cursor, raw_record) to check current PostgreSQL authority
and raise on denial. Historical roles/assignments do not authorize them:

- get_ingress_event(org,event_id,validator): categorical provider/type/time and
  outbox status/attempt/time metadata, with mandatory replay hold. No text, sender,
  channel, account, token or credential output.
- get_hosted_request(org,request_id,validator): department/execution/task/model,
  original reservation/charge/state/time and replay hold. No pricing/usage payload.
- get_conversation(org,id,validator): agent/project/status/times and replay hold,
  without title, content, runtime/Claude session IDs or channel key.

No HTTP routes, workers or production policy validators are wired. Generic content
search/export is not introduced. CLI preview uses --profile operational-history;
--apply still requires --schema, --expected-sha256 and explicit
CONFIGURATION_MIGRATION_DSN. None was executed.

## Source verification and next gates

Unexecuted operational_migration_support.py/test_operational_migration.py use real
SQLite schema initializers and the existing restricted disposable PostgreSQL fixture.
Cases cover all added table schemas/raw roundtrip, three hold layers, unknown-budget
preservation, hold deletion, cross-tenant relationships, foreign session links,
duplicate/conflicting log ownership, unclaimed global logs, pinned revisions,
target drift, RLS, metadata/token exclusion, current reader revocation, v3 namespace
refusal and unknown source tables. Required CI selection was updated, not run.

Remaining AI-52/55 work: production current-policy adapters and complete repository
ports; coherent migration to live services with hold enforcement; ID/sequence
allocation; final source write freeze and cutover lock; full encrypted backup,
key/decryption and restore drills; Runner/broker/effect fencing and reconciliation;
orphan/excluded-data decisions and authorized runtime acceptance. The relational
inventory alone does not complete AI-52/55 or the AI-50 Epic.
