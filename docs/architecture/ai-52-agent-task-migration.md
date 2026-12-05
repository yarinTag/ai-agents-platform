# AI-52 / AI-55 agent authority and task history migration

Source-only continuation: [operational migration](ai-52-operational-migration.md)
adds a separate 62-table v4 profile containing v3 plus scoped operational state and
another replay-hold layer. v3 remains unchanged; no implicit namespace upgrade.

Status: source implementation, 2026-11-27. No extraction, database connection,
migration, tests/imports/build/typecheck, application startup or provider calls
were performed. The user explicitly permits implementation/source review only.

## Purpose and profile boundary

The agent-history CLI profile composes existing configuration v1 and execution
history v2 with eight agent/resource/task tables. One read-only SQLite snapshot
contains 37 tables; one PostgreSQL transaction imports them and adds replay holds.
It closes an inventory gap before a future single-authority PostgreSQL cutover.
It does not activate PostgreSQL for the platform or use an archive as live policy.

The original v1/v2 profiles retain their inventory, digest, schema signature and
default behavior. v3 requires a fresh dedicated namespace. Existing v1/v2 or other
signatures fail instead of being automatically upgraded. The shared migration
engine still requires an explicit source file, exact preview digest and separate
CONFIGURATION_MIGRATION_DSN. No default/active database is selected.

## Exact additional source inventory

All columns below retain source values, including JSON/timestamps as strings.
TEXT is used except listed BIGINT/DOUBLE PRECISION fields. Full authoritative
types/keys/queries are in poc/storage/agent_migration_spec.py.

| Table | Source columns |
| --- | --- |
| projects | id, name, description, working_directory, instructions, skills, allowed_tools, created_at, updated_at, organization_id |
| agents | id, name, description, system_prompt, skills, model, effort, repo_path, github_url, department, avatar, created_at, updated_at, parent_id, role_type, delegation_strategy, allowed_child_ids, allowed_tools, template_id, allowed_peer_ids, mcp_permissions, runtime_provider, workflow_id, organization_id, department_id; BIGINT max_tokens/max_concurrent_children/dangerously_skip_permissions/allow_sibling_communication/is_workflow_agent; DOUBLE PRECISION temperature |
| skills | id, name, description, content, project_id, organization_id, created_at, updated_at; BIGINT is_system |
| mcp_agent_permissions | id, agent_id, connector_id, tool_id, created_at |
| task_runs | run_id, agent_id, project_id, prompt, status, created_at, started_at, ended_at, result, error, events, parent_task_id, root_task_id, assigned_by, session_id, dependencies, structured_result, acceptance_criteria, cost_source, model, organization_id; BIGINT exit_code/retry_count/input_tokens/output_tokens/cache_read_tokens/cache_write_tokens; DOUBLE PRECISION cost_usd |
| mcp_tool_calls | id, connector_id, tool_id, agent_id, task_id, run_id, status, arguments, result, error, started_at, completed_at |
| access_resource_owners | resource_type, resource_id, organization_id |
| agent_templates | id, name, description, role, system_prompt, model, skills, tools, suggested_children, category, created_at, updated_at |

The 29 earlier configuration/history tables remain in the same snapshot. Missing,
extra or changed source columns reject extraction. Reports contain only table
counts/digests, scope, held execution/task counts and cutover_ready/replay_allowed
false. Snapshot rows contain private prompts/results, instructions, connector
configuration and encrypted credentials; never log them. repr omits payload rows.

## Ownership, references and compatibility

Selection follows both sides of agent/department/workflow, skill/project/owner,
task/agent/project and permission/call connector relationships. Conflicting rows
are rejected, not silently filtered to make an import pass. Selected agents,
projects, skills and tasks require an explicit matching organization; no NULL
ownership backfill or assignment is performed.

Agent department, parent and workflow references, skill project, task agent/project,
and permission/call agent/connector references must resolve within the snapshot.
All get tenant-composite deferred FKs. Agent and task parent cycles are rejected
with iterative linear-time traversal, without recursion or quadratic long chains.
Surviving workflow-step/task and tool-call/task agent identities must agree.

Agent/project/template permission lists and task dependency lists require JSON
arrays of nonempty strings; task events require a JSON array and structured_result
a JSON object when non-null. Duplicate JSON keys/non-finite constants fail through
the shared strict historical parser. Original strings are preserved, not normalized.
Nullable legacy flags remain nullable; present boolean flags must be 0/1.

Historical task parent/root/dependency, delegation peer/child, assigned_by and
workflow-context IDs are looked up in the same SQLite snapshot in parameterized
batches of at most 400. Surviving foreign **or unowned** records reject v3. Deleted
historical IDs remain opaque evidence; no replacement identity is manufactured.
The stricter unowned check is opt-in to the shared source checker; v2's existing
compatibility behavior stays unchanged. assigned_by is legacy agent attribution,
never evidence of current personal initiator authority.

Only explicitly owned custom templates are copied. Shared global templates and
system skills without tenant ownership are not automatically assigned to the
tenant. An agent's legacy template_id can remain an inert reference to a global
template; no fallback template loading is supplied. Explicit foreign template or
skill owner claims reject extraction. Deleted catalog owner records can remain
historical claims without recreating the resource.

Permission descriptor strings, skip-permissions flags, workspace paths, session
IDs and unfamiliar tool names remain byte-for-byte evidence. Migration does not
turn them into effective new grants, map tool IDs/names to a different connector,
access a local path, restore a home/session or load skills/configuration.

## PostgreSQL transaction and holds

AgentHistoryMigration reuses exact-preview binding, schema-wide import lock,
atomic rollback, typed source-preserving inserts, target readback/hash verification,
idempotent exact retries, and rejection of changed snapshots/targets. Every source
table and receipt has ENABLE/FORCE tenant RLS via transaction-local current_org_id.
Tables without source organization_id receive the verified migration context.
Original source uniqueness remains global where the source key was global.

Existing execution_recovery_holds remain mandatory. Their source_sha256 now uses
the selected profile's digest function (v2 unchanged, v3 binds the full v3 snapshot).
New task_recovery_holds columns:

| Column | Contract |
| --- | --- |
| organization_id, task_id | Composite PK and FK to task_runs(organization_id,run_id) |
| source_sha256 | Full v3 snapshot digest |
| reasons_json | Sorted categorical reasons without content |
| replay_allowed | NOT NULL FALSE; CHECK prohibits TRUE |

Every imported task, including terminal tasks, receives ARCHIVE_ONLY. Additional
reasons: ACTIVE_OR_UNRECOGNIZED_SOURCE_STATE, LEGACY_RUNTIME_SESSION_NOT_RESUMABLE,
TOOL_EFFECT_REQUIRES_RECONCILIATION and MISSING_TASK_LINEAGE. Any associated tool
call not recorded COMPLETED is conservatively flagged for reconciliation. A missing
flag does not prove a provider effect is safe to repeat. Source statuses, receipts
and session IDs are never rewritten. Holds, evidence and migration receipt commit
together. Missing/changed holds on retry reject; no auto-repair/release method.

## Read-only service and CLI

PostgresAgentHistory validates the v3 schema signature and inherits the v2 scoped
execution/approval archive views and mutation/current-policy denial. New methods:

- get_task(org, task_id, *, validator): current validator(cursor, raw_task) must
  enforce PostgreSQL user/agent/project/department access, raising on denial.
  Return metadata/status/token/cost fields and mandatory replay-hold reasons only;
  no prompt/result/error/event/session/workspace content.
- get_agent(org, agent_id, *, validator): current validator must raise on denial;
  return identity/hierarchy/department/workflow metadata without instructions,
  skills or permission lists.
- claim_task and save_agent reject. No API, dispatch/resume or runtime consumer
  is registered. Historical approver/assignment fields do not authorize reads.

CLI: poc/migrate_configuration.py --profile agent-history. Default is preview;
--apply additionally requires --schema and --expected-sha256. None was executed.

## Verification and remaining cutover work

Unexecuted test_agent_migration.py uses real SQLite initializers, temporary schemas
and the existing restricted-role PostgreSQL fixture. Cases cover safe scoped preview,
raw roundtrip, audience-independent current reader revocation, foreign/unowned
resources, source dependency conflicts, deleted references, parent cycles, duplicate
JSON, current step/task consistency, both hold types and missing-hold retries,
preview/source drift, v2 namespace rejection and FORCE RLS. Required PostgreSQL CI
selects the file; configuration is not test execution evidence.

Still required before single-authority cutover: ingress/outbox/identity challenge
lifecycle, sessions/conversations/memory and other retained operational records,
budgets/reservations, event/audit history, live Runner/effect integration, production
current-policy adapters, freeze/restore/key recovery and deployment acceptance.
This profile is not a full backup and does not complete AI-52/55 or AI-50.
