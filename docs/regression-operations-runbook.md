# AI Regression Platform — Operations Runbook (R10)

## 1. Stuck Run (`RECOVERY_REQUIRED`)
- **Cause:** Worker interruption, unconfirmed sandbox/workspace cleanup (`cleanup_confirmed=False`), or uncertain external/model effect (`uncertain_effect=True`).
- **Action:**
  1. Inspect run details via `GET /api/v1/regression/runs/{run_id}` and `/cases` to identify the blocking `case_key` and `blocked_reason`.
  2. Verify underlying `workflow_resource_locks` diagnostics (`/api/v1/workflows/resource-locks`) and obtain a signed Ed25519 monitor receipt or confirmed workspace release.
  3. Only after cleanup is verified, transition the run from `RECOVERY_REQUIRED` to `FINALIZING` (or `CANCELLED`) through the scoped reconciliation path. Never force `PASS`.

## 2. Flaky Suite & Quarantine
- **Detection:** `comparison.detect_flakes()` reports `first_attempt_pass_rate < retry_pass_rate` and lists `flaky_cases`.
- **Action:**
  1. A department manager records a time-bounded quarantine entry in `regression_case_quarantine` with `reason` and `expires_at`.
  2. Security-tagged cases can **never** be quarantined or waived; they remain zero-tolerance failures.

## 3. Budget Hold / Exceeded Department Cap
- **Cause:** AI Benchmark (R6) or Agentic Triage (R7) encountered a department budget refusal or `UNKNOWN` reservation in `hosted_model_requests`.
- **Action:** Resolve or reconcile the `UNKNOWN` model reservation in the shared billing ledger before re-admitting the run.

## 4. Schema Unavailable (`HTTP 503`)
- **Cause:** `install(db)` has not been run on the pre-cutover SQLite database, or `PLATFORM_STORAGE_BACKEND_CONFIG` points to PostgreSQL without `regression_postgres_schema.sql` applied.
- **Action:** Run `storage.regression_registry.install(db)` (SQLite) or `PostgresRegressionPorts.install_schema(org_id)` (PostgreSQL dedicated namespace) during maintenance.

## 5. Invalid or Quarantined Artifacts
- **Cause:** Secret leakage detected, SHA-256 mismatch (`HTTP 409`), or manager quarantine (`HTTP 403`).
- **Action:** Call `ArtifactsRepository.quarantine_artifact(artifact_id, reason)`. Quarantined artifacts automatically block baseline promotion (`BaselinesRepository.create_baseline` returns `409`).
