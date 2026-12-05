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

## Read and consumption boundaries

The HTTP and runtime paths share governance.memory_access.visible_memory. Both
source_task_id and source_run_id resolve to task_runs.run_id, and every declared
source must currently exist, match the memory project and be readable. Quarantined
memories remain excluded. The HTTP contract and status codes are unchanged.

Authorized runtime context can include source-backed memories and individually
authorized recent task results. Code/index/doc retrieval additionally requires
personal current project authority. Project identity and working-directory binding
are fingerprinted; per-index blob provenance/classification is not introduced.
Unscoped reads no longer retrieve task results, indexed code or filesystem docs;
only the existing source-free shared-memory compatibility path remains. A validated
service/unbound task can use that same legacy sharing, without private sources.

Source references hash the selected memory/task content and scope, or project
identity/root metadata, without placing raw content or host paths in receipts.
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

Standalone tasks without persisted personal identity remain legacy-only. Full
artifact audience/classification, automatic provenance, indexed-blob provenance,
transitive quarantine and general production restoration remain AI-58/65 work.
No schema columns/tables, active database migration or user grants are changed.
