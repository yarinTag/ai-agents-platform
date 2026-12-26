# AGENTS.md - Interactive Agent Mini-Chat Service

Personal Claude Hosted uses the existing task-bound chat admission and
continuation. The runtime resumes only the owning task's saved native session
ID and writes results only to a unique conversation already linked to that
task, agent and project. The raw checkpoint stays on the host.

## Authenticated chat task identity
Runtime callbacks store the model session ID and assistant responses in the
task's owning conversation even if another tab becomes active during inference.
A chat send retains the session ID captured by the worker. A waiting reply
continues the same task and transcript through the existing resume path.

GET /{agent_id}/messages synchronizes and returns only the selected conversation's
task, not every recent task for that agent. Opening a fresh tab cannot copy unrelated
task prompts/results into its transcript and break fresh identity admission.
The handler reads the exact persisted task under current project and task
scope, including when the caller opens the default conversation. It synchronizes
chat messages without writing a previously observed task snapshot back to the
database. Mini-Chat uses the returned conversation and matching task to open
the conversation-bound task SSE stream.
POST /{agent_id}/messages captures a fresh queued task through the shared server-owned
bind_task_context before start_task. Organization/initiator/selected department come
from fresh Actor, never message fields. Existing start/resume and session link/activate
require current task operate rights, the exact immutable principal/scope and project.
Services cannot become personal; unknown historical task/model/transcript state returns
409 with a new-session instruction. Existing workflow steps require their actual frozen
initiator and RUNNING/non-Playground execution. Current role/membership is reloaded.

dispatch.py owns read-only session selection, effective project matching and actual
runtime admission. Existing model continuation must equal task_runs.session_id; an
arbitrary conversation session cannot lend state to a fresh/different task. No denied
request implicitly activates a closed session. Server canonical placeholder task IDs
are allowed through request policy only while their task row is absent; other missing
task references fail404. Fresh session metadata can exist before execution admission.

Only pending interactions for the selected conversation task are considered. Their
current resource level is checked before resume (QUESTION2, permission3); a task in
pending_approval also requires level3 without a pending interaction row. No unrelated
agent question is resolved. Runtime resume acceptance precedes reply persistence and
success events. Failures return sanitized503 with no fabricated RUNNING/approval/chat
success. Runtime owns task progress. Fresh start failure retains its immutable context
and marks only that newly prepared row FAILED/error/ended_at; failed admission of an
existing task preserves its status/history. No atomicity across runtime and subsequent
storage/event operations, or recall of accepted work after revocation, is claimed.

Routes/request/response shapes remain unchanged. Request is server-injected in send,
session-create and activation handlers. No model/provider/worker/local runtime or
operator database operation was run during source development.

## 1. Service Identity & Mission
The **Interactive Agent Mini-Chat Service** (`poc/backend/chat/router.py`) provides real-time, bidirectional communication between the human operator and AI agents. It powers interactive conversation drawers, streams intermediate thoughts and tool executions, and automatically resolves blocked questions or approval requests directly from dialogue.

---

## 2. Core Capabilities & Specializations
* **Conversational Lifecycle & Thread Persistence**:
  * One persistent `agent_conversations` session per agent (optionally scoped to a `project_id`).
  * Full chronological transcript of messages with typed roles (`USER`, `AGENT`, `SYSTEM`, `TOOL`).
* **Interactive Blocking Interception**:
  * If an agent is blocked in `WAITING_INPUT` or `PENDING_APPROVAL`, a user chat response automatically resolves the pending interaction (`db.resolve_interaction`).
  * Seamlessly transitions the task back to `RUNNING` and emits `approval.granted` via the platform `EventBus`.
* **Autonomous Task Launch / Resumption**:
  * If no blocking interaction exists, the user message immediately launches a fresh task or resumes execution via `runtime_adapter.start_task`.
* **Real-Time Event Broadcasting**:
  * Broadcasts `chat.message` events immediately upon receipt to keep connected SSE dashboards in sync.

---

## 3. Interfaces & REST Endpoints

### API Endpoints
* `GET /api/v1/chat/{agent_id}/messages` - Retrieve full message history, agent thoughts, and tool execution logs.
* `POST /api/v1/chat/{agent_id}/messages` - Send an interactive prompt to the agent, resolving blockers or launching tasks.
* `POST /api/v1/chat/{agent_id}/clear` - Reset/clear dialogue history for the specified agent.

---

## 4. Invariant Rules & Guardrails
1. **Agent Existence**: Messages can only be directed to valid agents registered in SQLite (`agents` table).
2. **Truthful Resolution**: Chat validates the current principal and selected task before dispatch. Runtime acceptance precedes success writes/events; runtime owns task state. Runtime and database/event operations are not one atomic transaction.
3. **Event Stream Synchronization**: Every user message and interaction resolution must publish an event through `EventBus` to guarantee UI coherence.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any chat drawer logic, message persistence model, blocker resolution flow, or endpoint in `poc/backend/chat/` is modified, the developer or agent **MUST** update this `AGENTS.md` file within the **SAME commit**.

## Runtime import boundary
TaskStatus is imported from runtime.models, not runtime_adapter. Read-only conversation/session APIs can register without the concrete inference implementation. Execution actions continue to resolve RuntimeAdapter through the composition root. No route/schema changes are introduced by this import correction, and no runtime verification was performed.

Stored message history and task SSE read persisted task state. Sending and
resuming require the live runtime.


GET /{agent_id}/sessions and messages project current project/task visibility and supervisor metadata. POST /{agent_id}/clear requires the conversation_id query parameter and current task principal for an existing task; it deletes only that conversation and its messages under a SQLite binding CAS. Session mutations close only visible active sessions. Unknown historical transcripts cannot be reused.
