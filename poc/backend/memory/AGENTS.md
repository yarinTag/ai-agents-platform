# AGENTS.md - Project Shared Memory & Knowledge Base Service

GET memory lists expose quarantined as a JSON boolean, matching mutation responses;
the SQLite storage representation remains constrained INTEGER0/1.

## AI-65 project-memory quarantine

POST /api/v1/projects/{project_id}/memories/{memory_id}/quarantine takes strict
expected_revision>=1 and reason=SUSPICIOUS_CONTENT|INVALID_PROVENANCE|POLICY_REVIEW.
POST .../{memory_id}/restore takes only strict expected_revision and records
REVIEW_COMPLETED. Both require a personal active organization administrator and
return metadata only: id, project_id, quarantined:boolean, revision. Stale revision
returns409. Wrong project/tenant or unavailable restore lineage returns404.

Quarantine can isolate an exact project-owned memory without exposing source text.
Restore repeats current source visibility, including selected department, under
the SQLite write transaction. State/revision and content-free audit commit together.
An already-matching state with current revision is an idempotent no-op. Existing
content, source metadata and historical events are retained.

Default list/context/runtime reads and live/replayed creation events omit quarantined
items. GET /memories?include_quarantined=true requires admin and still filters current
source access. The context endpoint always excludes quarantined items. Admin deletion
retains source checks while permitting deletion of a readable quarantined item.
Legacy records initialize quarantined=0/revision=1. This slice isolates single memory
records; transitive descendant quarantine, snapshot restoration and executable-state
policy remain later AI-65 work.
Explicit empty author_agent_id is checked as an agent identity and returns404,
before storage; it cannot bypass validation and cause a foreign-key error.
Deleted declared sources remain unreadable/undeletable through this API, including
admins. Blind quarantine in AI-65 is the explicit evidence-preserving isolation path.

## 1. Service Identity & Mission
The **Project Shared Memory & Knowledge Base Service** (`poc/backend/memory/`) is the persistent institutional brain of the platform. It prevents redundant discovery by enabling agents to persist architectural decision records (ADRs), coding conventions, operational insights, and post-mortem lessons that are immediately shared across all agents in the workspace.

---

## 2. Core Capabilities & Specializations
* **Taxonomy of Shared Knowledge**:
  * `🏛️ ADR`: Architecture Decision Records (e.g., "Use SQLite with WAL mode for concurrency").
  * `📏 CONVENTION`: Code standards & style invariants (e.g., "Pydantic v2 requires .model_dump()").
  * `💡 INSIGHT`: Technical findings discovered during execution (e.g., "Proxy port is 8082").
  * `📝 LESSON`: Post-mortem learning from failures or debugging sessions.
* **LLM System Prompt Injection (`/context-prompt`)**:
  * Automatically compiles all active memories for a project into a clean Markdown block:
    ```markdown
    # 🧠 PROJECT SHARED KNOWLEDGE & ACTIVE CONVENTIONS
    ### [ADR] Use FastAPI for Microservices
    All internal agent services must use FastAPI with Pydantic v2 schemas.
    *Tags: architecture, fastapi, python*
    ```
  * Injected directly into the system prompts of agents running tasks within that project.
* **Autonomous Resolution Integration**:
  * Queried in Tier 1 by the `SupervisorResolver` to immediately answer worker clarification questions without human intervention.

---

## 3. Interfaces & REST Endpoints

### API Endpoints
* `GET /api/v1/projects/{project_id}/memories` - List shared memories for a project (filterable by `category`).
* `POST /api/v1/projects/{project_id}/memories` - Save a new memory item, ADR, or convention.
* `DELETE /api/v1/projects/{project_id}/memories/{memory_id}` - Delete a memory item.
* `GET /api/v1/projects/{project_id}/context-prompt` - Retrieve formatted Markdown block for prompt injection.

---

## 4. Invariant Rules & Guardrails
1. **Category Enforcement**: Category must strictly be one of `ADR`, `CONVENTION`, `INSIGHT`, or `LESSON`.
2. **Project Scoping**: Memories must always be scoped to a valid `project_id`. Deleting a project cascades deletion to its associated memory pool.
3. **Prompt Injection Freshness**: Prompt compilation must be fast (<10ms) and dynamic, reflecting the latest state of memories upon every invocation.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any shared memory categorization, endpoint, prompt injection format, or storage logic in `poc/backend/memory/` is modified, the developer or agent **MUST** update this `AGENTS.md` file within the **SAME commit**.

## AI-58 declared task-source access

The shared predicates now live in governance.memory_access and remain re-exported
by access.py, preserving HTTP/EventScope imports and responses. Personal runtime
workflow context reuses these exact source/quarantine/project checks. Unknown
runtime identities remain source-free only; see ../../../docs/runtime-project-context.md.

access.py reuses request.state.access_resources and current Actor/Resources policy.
Both source_task_id and source_run_id resolve to task_runs.run_id. Every declared
source must exist, belong to the memory's project and remain readable by the
requester. Missing, foreign, wrong-project, empty and revoked source IDs fail closed.
A workflow execution ID without a task-run identity is unsupported.

Existing route policy keeps create/delete at organization-admin level. Source
checks add read constraints under the selected department and do not grant writes
to project members/managers. Regression fixtures use scoped admins for source
denials and separately assert manager writes remain HTTP403.

GET /{project_id}/memories and GET /{project_id}/context-prompt explicitly include
task-sourced rows before per-record authorization. Hidden rows contribute neither
content nor memories_count. POST validates sources and author_agent_id before
insertion/event publication. DELETE repeats source visibility as well as the
existing project-management admission. Denials use HTTP404 with "Memory not found
in the authorized project." Source-free legacy memories retain project sharing.
Source-backed memory.created events omit free-text titles. EventScope checks current
memory/source access for live/replayed events, including historical event titles.

Storage listing excludes task-sourced rows by default so callers without an initiator
cannot inject them. HTTP readers and personal workflow runtime readers explicitly
include sourced rows before current per-record authorization. No schema or history
is rewritten. Automatic provenance, general artifact classification and standalone
personal task restoration remain later AI-58 work. Source omission does not
establish that content has no protected lineage.
