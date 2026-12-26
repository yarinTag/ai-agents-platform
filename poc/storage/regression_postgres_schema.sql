-- Opt-in PostgreSQL RLS schema for AI Regression Platform (aligned with v5 domain ports).
-- Requires SET LOCAL search_path TO <dedicated_namespace>, pg_catalog
-- and SELECT set_config('app.current_org_id', '<org_id>', true) on every transaction.

CREATE TABLE IF NOT EXISTS regression_revisions (
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('suite', 'environment', 'dataset', 'impact_mapping')),
    object_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    definition_json TEXT NOT NULL,
    definition_sha256 TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (organization_id, department_id, kind, object_id, revision)
);

CREATE TABLE IF NOT EXISTS regression_plans (
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    plan_id TEXT PRIMARY KEY,
    plan_json TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, department_id, actor_id, request_key)
);

CREATE TABLE IF NOT EXISTS regression_runs (
    run_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    suite_id TEXT NOT NULL,
    suite_revision INTEGER NOT NULL CHECK (suite_revision > 0),
    environment_id TEXT NOT NULL,
    environment_revision INTEGER NOT NULL CHECK (environment_revision > 0),
    plan_id TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    initiator_id TEXT NOT NULL,
    target_commit TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    selection_json TEXT NOT NULL,
    status TEXT NOT NULL,
    verdict TEXT,
    workflow_execution_id TEXT,
    baseline_id TEXT,
    blocked_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    UNIQUE (organization_id, department_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS regression_case_runs (
    case_run_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    case_key TEXT NOT NULL,
    case_sha256 TEXT NOT NULL,
    adapter TEXT NOT NULL,
    state TEXT NOT NULL,
    final_verdict TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    blocked_reason TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, case_key)
);

CREATE TABLE IF NOT EXISTS regression_attempts (
    attempt_id TEXT PRIMARY KEY,
    case_run_id TEXT NOT NULL REFERENCES regression_case_runs(case_run_id),
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    case_key TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    case_sha256 TEXT NOT NULL,
    verdict TEXT NOT NULL,
    exit_code INTEGER,
    cleanup_confirmed BOOLEAN NOT NULL,
    uncertain_effect BOOLEAN NOT NULL,
    task_run_id TEXT,
    duration_ms INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (case_run_id, attempt_no)
);

CREATE TABLE IF NOT EXISTS regression_assertions (
    assertion_row_id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES regression_attempts(attempt_id),
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    assertion_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    evidence_ref TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (attempt_id, assertion_id)
);

CREATE TABLE IF NOT EXISTS regression_artifacts (
    artifact_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    case_key TEXT,
    attempt_no INTEGER,
    kind TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
    redacted BOOLEAN NOT NULL,
    storage_blob BYTEA NOT NULL,
    retention_until TIMESTAMPTZ NOT NULL,
    quarantined_at TIMESTAMPTZ,
    quarantine_reason TEXT,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS regression_baselines (
    baseline_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    suite_id TEXT NOT NULL,
    suite_revision INTEGER NOT NULL,
    environment_id TEXT NOT NULL,
    environment_revision INTEGER NOT NULL,
    source_run_id TEXT NOT NULL,
    target_commit TEXT NOT NULL,
    cohort_sha256 TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS regression_gate_decisions (
    decision_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    decision_sha256 TEXT NOT NULL,
    verdict TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS regression_waivers (
    waiver_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    rule_key TEXT NOT NULL,
    case_keys_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS regression_triage (
    triage_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES regression_runs(run_id),
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    case_key TEXT NOT NULL,
    fingerprint_sha256 TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    budget_cap_usd DOUBLE PRECISION NOT NULL,
    created_by TEXT NOT NULL,
    reviewed_by TEXT,
    pr_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS regression_trigger_receipts (
    receipt_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    repository TEXT NOT NULL,
    head_sha TEXT NOT NULL,
    suite_id TEXT NOT NULL,
    run_id TEXT,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, provider, delivery_id)
);

-- Enable and force tenant isolation RLS on every regression table.
DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'regression_revisions','regression_plans','regression_runs','regression_case_runs',
        'regression_attempts','regression_assertions','regression_artifacts','regression_baselines',
        'regression_gate_decisions','regression_waivers','regression_triage','regression_trigger_receipts'
    ]
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', tbl);
        EXECUTE format(
            'CREATE POLICY %I ON %I USING (organization_id = current_setting(''app.current_org_id'', true)) WITH CHECK (organization_id = current_setting(''app.current_org_id'', true))',
            tbl || '_org_rls', tbl
        );
    END LOOP;
END $$;
