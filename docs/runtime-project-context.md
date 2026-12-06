# Current initiator authority for runtime project context

This extends declared task-source memory access into supervisor clarification.
It does not grant access based on an agent name, model argument, JWT role claim,
project association alone, or a previous successful read.

## Personal workflow binding

The engine stores the actual initiator, organization, department, workflow revision
and governance snapshot in workflow_execution_tool_contexts.context_json. Personal
organization/department workflows now capture this context even without connectors.
Their server-owned read_context_only=true flag causes prepare_scope to return
without a workflow_tool_scopes row: no connector tools, credentials, model-only
guard, notification or network permission is enabled by the read binding.
Existing live contexts use read_context_only=false. Services/legacy executions
without a personal binding are not upgraded to a guessed user. Playground remains
outside live context capture.

backend.security.runtime_context.RuntimeProjectReads binds to the persisted task,
requester agent and project supplied by the runtime, and all surviving workflow
origins through parent/root lineage. More than one origin fails closed; cycles
terminate through UNION deduplication. The task must be running or waiting_input;
its organization/project/agent must match. A bound execution must be RUNNING,
non-Playground, and match its current workflow organization/department. Current
personal execution role, membership and resource reads reuse require_initiator
and Actor/Resources. The workflow department remains the selected read scope,
including for an organization administrator. A cached role never grants a read.

The reader retains the original server-binding fingerprint. Identity, lineage,
frozen revision/policy or binding changes invalidate that reader. Every policy
check reconstructs current authority; a disabled/demoted/revoked initiator cannot
fall back to legacy sharing. Missing or malformed scopes and ambiguous origins
do not inherit a different principal.

## Standalone task binding

Normal POST /api/v1/tasks[/] captures the authenticated initiator and selected
department before either queue publication or direct runtime dispatch. The server
creates the queued task ID first and passes that exact ID to start_task. The new
task_read_contexts table stores only strict version1 task/agent/project/org/principal/
department metadata as JSON, keyed by task_id with task deletion cascade. An UPDATE
trigger rejects rebinding; identical queued capture is idempotent. Checkpoint UPSERT
and process/database reopen retain the binding. No secrets/content are stored.

Capture rechecks current agent operate/project read authority after BEGIN IMMEDIATE.
Dispatch failure retains the metadata, marks the task failed and returns sanitized503;
authorization failure never dispatches. Missing runtime capability is checked before
creating a row. Queue messages carry a task ID, not trusted personal claims. Prompt,
input_data, caller initiator fields, task events/results and assigned_by never confer
personal authority. The same server admission helper captures null service identity.

Readers accept exactly one standalone OR workflow origin across parent/root lineage.
Ambiguous/mixed origins, malformed metadata, changed root task identity, project/org
changes and current disable/demotion/membership loss deny private context. A child
retains the root project and selected-department ceiling and needs current operate
rights for both agents. A finished root does not authorize a terminal child: the
current task must still be running/waiting_input. Legacy/service behavior stays
source-free only. Historical unbound tasks are not assigned guessed identities.

Operational migration v4 preserves these metadata rows and deleted initiator IDs
under non-releasable archive-only recovery holds. Its inventory grows to62 tables
and changes target schema signature; old initialized targets fail closed pending
reviewed upgrade/fresh staging. Imported bindings cannot dispatch/replay tasks.

## Read and consumption boundaries

### Chat creation and continuation
Chat history synchronizes only the selected conversation task. Opening a fresh tab
does not import unrelated prior task prompts/results before its first message.
Public task delegation also checks the current initiating principal and exact parent
project before engine admission. A caller cannot submit a new child prompt under
another user's frozen parent identity. Independent scope requires a new root task.

The normal chat send endpoint now captures a new task through the same authenticated
server binding before dispatch. Session link, activation, start and waiting resume
check the fresh request against the exact stored task/workflow initiating principal
and project/scope. Standalone selected-department metadata cannot be widened by a
different request selection. Existing workflow tasks require their current RUNNING,
non-Playground workflow context and initiating execution role. Current resource read/
operate/permission levels are rechecked; services never fall back to personal identity.

Chat selects pending questions only from its conversation task. It cannot reply to
another session's question merely because the agent has one pending. Permission
interactions and pending_approval tasks require manager-level3. A runtime resume must
be accepted before reply writes or success events; no RUNNING state is fabricated by
the router. Failed fresh start retains its binding and records FAILED/sanitized error;
admission failure of an existing task preserves its status/history. Runtime dispatch,
storage and event publication are not an atomic transaction and accepted work cannot
be recalled merely because authorization changes immediately afterward.

An existing model continuation must equal the persisted task session. Unknown legacy
tasks, model sessions or orphan transcripts return409 and require a fresh chat rather
than acquiring a guessed user. Missing conversation task rows pass HTTP admission only
for the canonical server placeholder ID; identity capture still precedes actual start.
Session selection performs no implicit reactivation before identity/runtime admission.
This adds no schema; the existing62-table archival inventory preserves chat bindings.
Required security CI selects real HTTP/SQLite/EventBus admission cases without models.

The HTTP and runtime paths share governance.memory_access.visible_memory. Both
source_task_id and source_run_id resolve to task_runs.run_id, and every declared
source must currently exist, match the memory project and be readable. Quarantined
memories remain excluded. The HTTP contract and status codes are unchanged.

Authorized runtime context can include source-backed memories and individually
authorized recent task results. Code/index/doc retrieval additionally requires
personal current project authority. Project identity and working-directory binding
are fingerprinted. File references additionally bind exact SHA-256 byte versions,
relative paths and canonical root identity. Reads reject links/non-regular files,
invalid paths, NUL/non-UTF-8 content and files above1 MiB. Descriptor and component
identities are checked around bounded reads. Index rows supply only candidate
paths/ranges; current file bytes supply snippets, titles and lexical scores, with
at most80 lines. Stored index content/symbol labels are never exposed. The reader
task cannot use its own result as authority. Per-index classification is not added.
Unscoped reads no longer retrieve task results, indexed code or filesystem docs;
only the existing source-free shared-memory compatibility path remains. A validated
service/unbound task can use that same legacy sharing, without private sources.

Source references hash the selected memory/task content and scope, or project
identity/root metadata, or exact verified file bytes, without placing raw content
or absolute host paths in references.
They are revalidated during selection, answer assembly and after acquiring the
SQLite BEGIN IMMEDIATE lock for automatic-resolution admission. A concurrent
revocation committed while the write was waiting is observed before APPROVED
insertion. Denial stores only a fresh PENDING human question, without the candidate
answer/envelope, automatic event or resume. Deleted/changed sources, quarantine, revocation and rebound
identities invalidate pending answers and their supporting titles. References are
server-local read evidence, not tool grants, durable replay authority or approval.
Already admitted disclosures cannot be recalled; no atomic cross-operation
revocation or permanent authorization cache is claimed.

The legacy memory fallback cannot override an intelligence result requiring human
approval. A denied current context routes to the existing human clarification
path rather than resuming with protected content.

## Verification and remaining scope

Required security CI selects test_runtime_context_access.py: 38 real SQLite,
FastAPI fixture, filesystem, EventBus and supervisor cases. No models, provider
requests, workers, local tests/builds or live installation are required. The
existing HTTP source/quarantine suites remain selected as regression coverage.
A real two-connection writer-lock case commits revocation while admission waits
and verifies that no APPROVED record or candidate answer is stored.

Security CI also selects test_task_read_contexts.py for normal HTTP/real queue capture
and current standalone authority. PostgreSQL CI selects test_task_context_migration.py
for personal/service metadata round-trip, holds and scope-corruption rejection.

Security CI also selects test_context_file_versions.py for actual file-version
changes before admission, supervisor resolution, link/FIFO rejection, atomic path
swaps and current index hydration. No local runtime verification was performed.
Durable derived-copy proofs and continuation/replay remain unfinished AI-95 work.

Historical standalone tasks without persisted personal identity remain legacy-only. Full
artifact audience/classification, automatic provenance, indexed-blob provenance,
transitive quarantine and general production restoration remain AI-58/65 work.
Only source schema initialization/migration contracts change; no operator database,
active migration, user grant or live runtime operation was changed during development.
