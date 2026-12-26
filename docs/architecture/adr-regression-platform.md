# ADR: AI Regression Platform Architecture & Boundaries (R0)

- **Status:** Accepted
- **Date:** 2026-12-25
- **Scope:** `poc/regression/`, `poc/storage/regression_*.py`, `poc/backend/api/regression*.py`, `poc/backend/scheduler/regression_dispatch.py`, `poc/dashboard/src/pages/regression/`

## 1. Context & Design Goal

The AI Agents Platform requires an integrated **AI Regression Platform** covering deterministic software testing (Functional, Integration, API, Database, UI/Playwright, Visual, Performance, Security), AI Agent & Workflow evaluation, Impact-Based test selection, Continuous CI/CD regression, and bounded Agentic Triage/Remediation.

Rather than introducing a parallel workflow engine, the Regression Platform is a **scoped domain and evidence layer** built directly on top of existing platform primitives:
- `WorkflowEngine` (DAG execution, revisions, conditions, retries, tracking directories)
- `script.run` / `git.clone` / `dependency_cache` (governed read-only repository sandboxes on pinned commits)
- `runner_admission` & AI-56 Runner lifecycle (opt-in Kubernetes machine profiles, verified cleanup, termination receipts)
- RabbitMQ durable queue, UTC Cron scheduler, and department-scoped `workflow_resource_locks`
- `Online Evaluation` (tool-free judge, rubric digest, separate `hosted_model_requests` budget reservation)
- `Workflow Impact` (signed GitHub App / GitLab receipts, Draft PR governance, merge/revert attribution)
- `SQLite` (pre-cutover MVP) and `PostgreSQL v5/v6` RLS-enforced live domain ports (`app.current_org_id`, `load_actor`, `operational_recovery_holds`)

## 2. Explicit System Boundaries

| Boundary | Regression Owns | Existing Platform Owns |
| --- | --- | --- |
| **Authoring & Versioning** | Immutable `Suite`, `Environment`, `Gate`, `Dataset`, `ImpactMapping` revisions with CAS and SHA-256 digests | `Workflow` definitions, revisions, YAML/JSON parsing, and step policy validation |
| **Execution & Isolation** | Frozen `Plan` admission, `Run`/`CaseRun`/`Attempt` state machine, idempotency, retry policy binding | `WorkflowEngine` DAG scheduling, Docker `script.run` / opt-in AI-56 Runner, sandbox cleanup receipts |
| **Evidence & Verdicts** | Bounded adapter parsing (`poc/regression/adapters/`), fail-closed normalization, baseline comparisons, quality gate verdicts, waivers | Task/Workflow SSE streams, retained trace, `task_tool_outputs` redaction, encrypted artifact storage |
| **AI Quality & Budget** | Golden dataset revisions, repeated sampling cohorts (`pass@k`, variance), cohort-matched drift checks | `Online Evaluation` tool-free judge dispatch, `hosted_model_requests` micro-USD ledger and department budget caps |
| **Remediation & CI** | Failure fingerprinting, bounded 6-role triage proposals, trigger deduplication, check-status projection | GitHub App / GitLab channel ingress HMAC verification, Draft PR publication, human approval gates |

## 3. Lifecycle State Machine & Verdict Separation

Lifecycle state (`RunStatus`) and quality outcome (`RunVerdict` / `CaseVerdict`) are strictly orthogonal:
- **`RunStatus`:** `QUEUED`, `PREPARING`, `RUNNING`, `FINALIZING`, `COMPLETED`, `CANCELLING`, `CANCELLED`, `INFRA_ERROR`, `RECOVERY_REQUIRED`.
- **`RunVerdict`:** `PASS`, `FAIL`, `BLOCKED`, `INCONCLUSIVE`, `ERROR`.
- **`CaseVerdict`:** `PASSED`, `FAILED`, `SKIPPED`, `BLOCKED`, `CANCELLED`, `ERROR` (normalized attempt verdicts use `PASS`, `FAIL`, `SKIPPED`, `BLOCKED`, `ERROR`).
- `COMPLETED` indicates only that execution terminated, cleanup was verified, and evidence persisted atomically. Release eligibility is determined solely by `quality_gates.evaluate()`.

### Fail-Closed Invariants

1. **Cleanup & Uncertain Effects:** Any attempt with `cleanup_confirmed != True` or `uncertain_effect != False` normalizes to `BLOCKED` and transitions the run to `RECOVERY_REQUIRED`. Only verified reconciliation (e.g., signed Ed25519 interruption receipt or confirmed workspace release) permits transition to `FINALIZING`.
2. **No Model-Only Pass:** Free-form agent prose can never produce a `PASS` verdict. Deterministic assertions, process exit codes, and server-owned receipts remain authoritative.
3. **Cohort Integrity:** Comparisons and performance/AI gates require identical `(suite_id, environment_id, cohort_sha256)` and `len(samples) >= minimum_sample_size`. Missing baselines or undersized samples return `INCONCLUSIVE`, never `PASS`.
4. **Immutable Evidence:** `regression_revisions`, `regression_plans`, `regression_attempts`, `regression_assertions`, and `regression_gate_decisions` are append-only with SHA-256 digests and database `BEFORE UPDATE/DELETE` triggers. Waivers are stored separately with expiry, actor, and reason without mutating raw verdicts.
5. **Anti-Gaming Remediation:** Agentic remediation (R7) may only open Draft PRs. Any modification to suites, assertions, baselines, or quality gates requires independent human manager approval.

## 4. Failure Classification

| `FailureClass` | Meaning | Gate Impact |
| --- | --- | --- |
| `ASSERTION_FAILURE` | Deterministic assertion evaluated false with clean exit/cleanup | `FAIL` (subject to tag/pass-rate rules) |
| `SECURITY_VIOLATION` | Security-tagged case failed on any attempt | Immediate `FAIL` (zero tolerance, non-flaky) |
| `PERFORMANCE_REGRESSION` | Candidate p95/metric exceeded baseline threshold in matching cohort | `FAIL` |
| `AI_QUALITY_DRIFT` | Tool-free judge score or cost exceeded configured gate bounds | `FAIL` |
| `ADAPTER_MALFORMED` | Corrupted JUnit/JSON, oversized payload (>128 KiB), invalid XML/DTD | `ERROR` → `INCONCLUSIVE` |
| `INFRA_TIMEOUT` | Step/sandbox timeout or non-zero exit without failure evidence | `ERROR` / `INFRA_ERROR` |
| `CLEANUP_UNCONFIRMED` | Missing workspace/sandbox release proof or uncertain external effect | `BLOCKED` → `RECOVERY_REQUIRED` |
| `BUDGET_EXCEEDED` | Department monthly budget or uncertain model reservation hold | `BLOCKED` / `INCONCLUSIVE` |

## 5. Multi-Tenancy, Retention & Cost Model

- **Tenancy:** Every table carries `(organization_id, department_id)`. SQLite enforces actor membership on the same `BEGIN`/`BEGIN IMMEDIATE` connection; PostgreSQL enforces RLS via `app.current_org_id` and `postgres_identity.load_actor`.
- **RBAC Levels:** `MEMBER` (1: read/list/stream), `OPERATOR` (2: preview/freeze/admit/cancel/rerun/triage), `MANAGER` (3: create/revise suites/environments/baselines/waivers/datasets/mappings), `ORG_ADMIN` (4: org-wide).
- **Artifacts & Retention:** Redacted artifacts are stored with `content_sha256`, encryption locator, retention expiry, and sticky `quarantined_at` flag (aligned with `ai-58-artifact-access.md`). Quarantined artifacts are refused for baseline promotion and non-admin reads.
- **Cost Model:** Deterministic runs incur zero model spend. AI Benchmarks (R6) and Agentic Triage (R7) reserve micro-USD upfront in `hosted_model_requests` against the department monthly budget.

## 6. Reference CI Fixtures

1. **Deterministic Repo Fixture:** Offline repository with `pytest` + `--junitxml` covering pass, fail, skip, and flaky retry behavior.
2. **API Fixture:** Local FastAPI app asserting status codes, headers, JSON schema, latency bounds, and cross-tenant `403/404`.
3. **Playwright & Visual Fixture:** Static HTML/RTL page in headless Chromium with locator assertions, trace, and pixel-diff baseline mask.
4. **Workflow Fixture:** Multi-step conditional DAG with `script.run`, `SKIPPED` branch, resource lock contention, and cancel/cleanup proof.
5. **AI Benchmark Fixture:** Bounded 20-item golden dataset with tool-free rubric digest and mocked/local judge adapter for offline CI (live provider tests remain opt-in with explicit budget approval).

## 7. Dual-Backend Strategy

- **SQLite (MVP R0–R2):** Explicit `install(db)` on pre-cutover SQLite (`require_pre_cutover`). Zero impact on existing `workflow_history_spec` v5 frozen cutover state.
- **PostgreSQL v5/v6 Port:** `poc/storage/regression_postgres_schema.sql` + `poc/storage/regression_postgres_ports.py` implementing `RegressionStoragePort` with full RLS and `operational_recovery_holds` refusal.
