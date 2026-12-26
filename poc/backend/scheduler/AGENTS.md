# AGENTS.md - Scheduler & Cron Engine Service

`regression_dispatch.py` provides idempotent CI webhook dispatch (`dispatch_ci_trigger`
with `regression_trigger_receipts` deduplication and fail-closed `impact.select_impacted_cases`),
UTC Cron nightly suite dispatch (`dispatch_scheduled_regression`), and server-owned
GitHub/GitLab check-status projection (`build_check_status_payload`) bound to exact `head_sha`.

With the workflow capability enabled, the Cron lifespan starts a separate
impact reconciler. Each minute it leases one eligible production publication
from the last 30 days. Healthy scans wait six hours before repeating and
authorization or provider failures wait one hour. Impact uses current personal
execution authority and does not dispatch a Workflow or depend on RabbitMQ.
[Impact](../../../docs/workflow-impact.md)

The same workflow-enabled lifecycle starts an independent evaluation worker.
It polls one durable automatic sample every 30 seconds, checks the original
initiator and current rubric policy, and uses the same metered judge path as
manual evaluation. Provider setup and predispatch budget blocks retry after
one hour. Shutdown stops new dispatch and score settlement.

The existing Cron loop also polls explicitly enabled workflow schedules while the
workflows capability and durable RabbitMQ publisher are ready. Workflow schedules
use UTC and the saved five-field expression. They coalesce missed intervals into
one due occurrence, then advance to a time strictly after the poll. A nonterminal
production execution of the same workflow causes `SKIPPED_BUSY`, including
an interactive run in `WAITING_INPUT`. A repeated
historical slot causes `SKIPPED_DUPLICATE`. Revoked authority yields `BLOCKED`.
`QUEUED` records a durable local reservation. The publisher leases a bounded
batch for 60 seconds, submits `trigger_type=CRON` and clears the lease only after
broker confirmation. An interrupted or ambiguous publish retries the same ID.
The isolated Cron acceptance check exercises a real UTC occurrence and a
duplicate delivery using the actual worker and a disposable RabbitMQ service.
For a resource-enabled Workflow, Cron verifies the delivery and current
principal, then claims the occurrence and resource within the same SQLite
transaction. Acquisition failure leaves the occurrence queued when the
transaction rolls back; contention records FAILED and retains the owner.

## 1. Service Identity & Mission
The **Scheduler & Cron Engine Service** (`poc/backend/scheduler/engine.py` & `poc/backend/scheduler/router.py`) provides headless, autonomous time-based task triggering. It enables agents to run routine maintenance, audits, security sweeps, and data syncing according to standard 5-part Cron expressions.

---

## 2. Core Capabilities & Specializations
* **Headless Background Polling Loop**:
  * An asynchronous lifespan background worker (`asyncio.sleep` polling) checking `cron_jobs` table for due tasks (`next_run_at <= CURRENT_TIMESTAMP`).
* **Cron Expression Forecasting (`croniter`)**:
  * Accurate calculation of future run timestamps.
  * Validation endpoint (`POST /api/v1/schedules/validate`) returning 5 upcoming execution times.
* **Concurrency Overlap Policies**:
  * `SKIP` (Default): If an agent is already actively executing a task, skips this tick to prevent overload.
  * `ALLOW`: Dispatches concurrent task runs.
  * `COALESCE`: Combines missed executions into a single catch-up run.
* **Autonomous Task Dispatching**:
  * Upon trigger, automatically spawns an `AgentRun` through `runtime_adapter.start_task` and logs execution history in `last_run_id` and `last_status`.

---

## 3. Interfaces & REST Endpoints

### API Endpoints
* `GET /api/v1/schedules/` - List all scheduled jobs (filterable by `agent_id`, `project_id`, `enabled`).
* `POST /api/v1/schedules/` - Create a new cron job.
* `POST /api/v1/schedules/{id}/trigger` - Run scheduled job immediately on demand.
* `POST /api/v1/schedules/{id}/toggle` - Pause or enable schedule without deleting it.
* `POST /api/v1/schedules/validate` - Test cron expression syntax and view upcoming schedule.
* `DELETE /api/v1/schedules/{id}` - Remove scheduled job.

---

## 4. Invariant Rules & Guardrails
1. **Clock Drift Protection**: `next_run_at` must always be calculated from the current execution reference point, preventing backward time loops.
2. **Graceful Shutdown**: On FastAPI shutdown, `_cron_engine.stop()` must cancel the polling task and allow in-flight dispatches to complete gracefully.
3. **Database Consistency**: Every triggered job must atomically update `last_run_at`, `last_run_id`, and `next_run_at` in a single transaction.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any scheduler logic, polling frequency, cron calculation, or scheduling endpoint in `poc/backend/scheduler/` is modified, the developer or agent **MUST** update this `AGENTS.md` file within the **SAME commit**.

## Optional worker boundary
expressions.py owns calculate_next_run/get_upcoming_runs/validate_cron_expression without importing the worker. The package lazily exports CronSchedulerEngine, and router annotations use RuntimeAdapter/canonical models rather than the concrete subprocess adapter. scheduler-worker readiness is separate from scheduler router availability; runtime outage stops worker startup while stored schedule APIs remain usable. Only explicit dispatch requires live runtime. No tests/startup were run.

Worker/manual dispatch share dispatch_scheduled_job. It accepts synchronous or awaitable RuntimeAdapter returns and requires a nonempty run ID before recording dispatch. Worker busy detection uses list_runs; no unavailable get_active_runs concrete method is assumed.
Final source review also aligned TASK_CREATED.task_id with the normalized dispatch run_id; it no longer references the removed task_run local after dispatch extraction. No scheduler or test was executed.


interruption_worker runs only with workflows enabled and PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG. It scans up to four current consumed resource owners in execution ID order, wraps its cursor and retries on a 60-second interval. Remote or verification failure holds the owner. The scheduler shutdown event prevents new settlement.
