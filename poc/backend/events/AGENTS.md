# AGENTS.md - Events & Real-Time Streaming Bus Service

AI-65 memory.created visibility also excludes quarantined records through the shared
memory access helper. This applies to historical replay and live delivery, including
admin streams. Explicit review listing is a separate authorized HTTP operation.
Stored event payloads are preserved, and visibility is reevaluated after restoration.
memory.created reevaluates selected-department membership per event, including
source-free org-wide memories; another remaining membership cannot keep that
selected stream authorized after revocation.

## 1. Service Identity & Mission
The **Events & Real-Time Streaming Bus Service** (`poc/events.py` & `poc/backend/events/router.py`) provides the reactive backbone of the platform. It captures lifecycle events from agents, tasks, schedules, approvals, and chats, broadcasting them instantaneously to connected UI dashboards and external listeners.

---

## 2. Core Capabilities & Specializations
* **High-Throughput In-Memory Pub/Sub (`EventBus`)**:
  * Decouples event producers from consumers with low-latency dispatch.
  * Supports topic/event_type filtering and project-specific subscription scopes.
* **FIFO Queue Drop Protection**:
  * In-memory subscriber queues implement bounded capacity.
  * When a consumer is slow, the oldest event is gracefully dropped to prevent memory leaks while preserving real-time freshness.
* **Persistent Event Store (`EventService`)**:
  * Persists every `PlatformEvent` in SQLite with monotonically increasing `sequence_number`.
  * Allows clients reconnecting to replay missed events using `Last-Event-ID` header.
* **Server-Sent Events Stream (`/api/v1/events/stream`)**:
  * Standard HTTP SSE stream consumed by the dashboard's `useOfficeEvents` hook.
  * Keeps the pixel office, desk statuses, and task counters in lockstep with the backend.

---

## 3. Interfaces & Contracts

### Publishing Events
```python
from events import EventBus, PlatformEvent, EventType

event_bus = get_event_bus()
event_bus.publish(PlatformEvent(
    event_id=f"evt_{datetime.now().timestamp()}",
    event_type=EventType.TASK_STARTED.value,
    agent_id="backend-dev",
    task_id="task-123",
    project_id="core-app",
    payload={"prompt": "Build API", "status": "running"},
    source="runtime_adapter"
))
```

### SSE Stream Endpoint
* `GET /api/v1/events/stream` reads from the current position for live clients
  and replays after `after_sequence` or the numeric `Last-Event-ID` header.
  The header takes precedence. Persisted frames carry their SQLite sequence as
  the SSE ID. Replay pages in groups of 100 and applies `limit` to authorized
  frames. A live reader catches up from storage on bus notification or at the
  two-second heartbeat interval, including events persisted by other workers.
  Existing sequence-zero broadcasts remain live and have no replay ID.
* `GET /api/v1/events/system/stats` - Platform health and task execution metrics.

---

## 4. Invariant Rules & Guardrails
1. **Strict Monotonic Sequencing**: Every persisted event must have a strictly increasing `sequence_number` to guarantee total ordering.
2. **Non-Blocking Publishers**: Publishing an event must NEVER block or fail an agent's core execution loop.
3. **Structured Payload Integrity**: Every event must include a valid timestamp, event_id, event_type, and source identifier.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any event type, pub/sub queue logic, SSE streaming protocol, or event persistence schema in `poc/backend/events/` is modified, the developer or agent **MUST** update this `AGENTS.md` file within the **SAME commit**.
# Optional runtime monitoring

System statistics and health use an optional runtime dependency. When inference is unavailable they still return stored information; stats includes runtime_available=false and recorded recent active tasks, while health reports the unavailable runtime component. Monitoring uses the RuntimeAdapter.list_runs contract rather than the private _runs dictionary. This is separate from /health liveness and /health/ready required-core database readiness. No monitoring endpoint was executed during this refactor.

## Execution origin in event feeds
EventService.emit enriches task event payloads with workflow_execution_id/workflow_id resolved from persisted step and ancestor records. SSE serialization also enriches historical or direct EventBus publications lacking that context, so filtering does not depend on a producer. `GET /api/v1/events/system/recent-activity` accepts execution_scope=all|office|workflow (422 for invalid values), filters before LIMIT and scopes task queries to the authenticated organization. Office/Live Flow clients request office; other clients default to all.

## Tenant-scoped streaming
GET /api/v1/events/stream builds events/scope.EventScope from get_authorized_scope. Generic events resolve current ownership through storage get_event_owner(task_id, agent_id, project_id). Runtime `execution.*` activity and `agent.thinking` require current task resource access, including project and workflow scope, and exact task agent/project attribution. Unattributable events are dropped. Lookups run via asyncio.to_thread in the consumer. /system/stats requires an org and filters agents, projects, task runs and active runs by organization. Skills are global or belong to the org's projects. /system/health messages carry no cross-tenant counts.

EventBus schedules thread-originated publications on the subscriber's asyncio
loop. Its queues retain drop protection while the SSE reader recovers durable
events in SQLite order. SQLite assigns an automatic sequence inside the
insertion transaction so concurrent worker publishers cannot reuse it.


## Current stream and department boundaries (2026-11-05)
EventScope now rechecks active user, organization, current memberships and current event subject
ownership per event; the stale owner cache no longer authorizes a moved subject. Scope includes
selected_department_id and JWT expires_at; unauthorized/expired/revoked events are dropped.
A department query is accepted only for authenticated SSE and validated against current grants.
Response policy scopes recent activity and statistics. Legacy /ws/system closes1008 until a
separate tenant-authenticated websocket protocol exists; SSE remains supported. No streams,
model calls, tests or application startup were executed locally.


AI-15 plans per-connector verified ingress, normalized bounded events, durable dedup/outbox and authorized trigger principals. No such listener is implemented/enabled by this ADR; saved trigger_enabled is not delivery evidence. Provider authenticity must precede privileged event interpretation; policy independently authorizes the normalized sender and action.

Dashboard skill counts query the current organization and enforce the existing project visibility policy.

## AI-58 memory event source visibility

EventScope applies backend.memory.access.visible_memory to memory.created before
the ordinary owner check, for live and replayed events. It resolves the recorded
memory ID/project and every declared task source with a fresh current Actor/Resources
read scope. Missing/deleted records, foreign project references and inaccessible
sources drop the event, including legacy events with a free-text title. The current
account role must be recognized. Admin/selected-department scope continues through
source checks. Stored event content/history is preserved.


All task-bearing events require current task visibility, including workflow and immutable personal department lineage. SSE sanitizes payloads, checks current user, department and expiration on idle iterations, and emits access_revoked before closing.


EventScope refreshes current identity and departments once per event; task-bearing activity reuses one Resources instance and the exact authorized task identity. No projection is retained between events or across an idle heartbeat.
