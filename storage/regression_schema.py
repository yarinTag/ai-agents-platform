"""SQLite DDL and immutability triggers for the AI Regression Platform."""

IMMUTABLE_TABLES = (
    'regression_revisions',
    'regression_plans',
    'regression_attempts',
    'regression_assertions',
    'regression_gate_decisions',
    'regression_comparisons',
    'regression_baselines',
    'regression_events',
)

ALL_TABLES = (
    'regression_revisions',
    'regression_plans',
    'regression_runs',
    'regression_case_runs',
    'regression_attempts',
    'regression_assertions',
    'regression_artifacts',
    'regression_events',
    'regression_baselines',
    'regression_comparisons',
    'regression_gate_decisions',
    'regression_waivers',
    'regression_case_quarantine',
    'regression_triage',
    'regression_trigger_receipts',
)


def install_schema(conn) -> None:
    """Install all Regression Platform SQLite tables, indexes and immutability triggers."""
    conn.execute("""CREATE TABLE IF NOT EXISTS regression_revisions (
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('suite','environment','dataset','impact_mapping')),
        object_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
        schema_version INTEGER NOT NULL CHECK(schema_version=1),
        definition_json TEXT NOT NULL, definition_sha256 TEXT NOT NULL,
        actor_id TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(organization_id,department_id,kind,object_id,revision))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_plans (
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL, actor_id TEXT NOT NULL,
        request_key TEXT NOT NULL, request_sha256 TEXT NOT NULL, plan_id TEXT PRIMARY KEY,
        plan_json TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(organization_id,department_id,actor_id,request_key))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_runs (
        run_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        suite_id TEXT NOT NULL, suite_revision INTEGER NOT NULL CHECK(suite_revision>0),
        environment_id TEXT NOT NULL, environment_revision INTEGER NOT NULL CHECK(environment_revision>0),
        plan_id TEXT NOT NULL, plan_sha256 TEXT NOT NULL,
        initiator_id TEXT NOT NULL, target_commit TEXT NOT NULL,
        trigger_type TEXT NOT NULL, idempotency_key TEXT NOT NULL,
        request_sha256 TEXT NOT NULL, selection_json TEXT NOT NULL,
        status TEXT NOT NULL, verdict TEXT,
        workflow_execution_id TEXT, baseline_id TEXT,
        blocked_reason TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        completed_at TEXT,
        UNIQUE(organization_id,department_id,idempotency_key))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_case_runs (
        case_run_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        case_key TEXT NOT NULL, case_sha256 TEXT NOT NULL,
        adapter TEXT NOT NULL, state TEXT NOT NULL,
        final_verdict TEXT, attempt_count INTEGER NOT NULL DEFAULT 0,
        blocked_reason TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(run_id,case_key))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_attempts (
        attempt_id TEXT PRIMARY KEY,
        case_run_id TEXT NOT NULL, run_id TEXT NOT NULL,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        case_key TEXT NOT NULL, attempt_no INTEGER NOT NULL CHECK(attempt_no>0),
        case_sha256 TEXT NOT NULL, verdict TEXT NOT NULL,
        exit_code INTEGER, cleanup_confirmed INTEGER NOT NULL CHECK(cleanup_confirmed IN (0,1)),
        uncertain_effect INTEGER NOT NULL CHECK(uncertain_effect IN (0,1)),
        task_run_id TEXT, duration_ms INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(case_run_id,attempt_no))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_assertions (
        assertion_row_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL, run_id TEXT NOT NULL,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        assertion_id TEXT NOT NULL, status TEXT NOT NULL,
        reason TEXT, evidence_ref TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(attempt_id,assertion_id))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_artifacts (
        artifact_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        case_key TEXT, attempt_no INTEGER, kind TEXT NOT NULL,
        content_sha256 TEXT NOT NULL, byte_size INTEGER NOT NULL CHECK(byte_size>=0),
        redacted INTEGER NOT NULL CHECK(redacted IN (0,1)),
        storage_blob BLOB NOT NULL,
        retention_until TEXT NOT NULL,
        quarantined_at TEXT, quarantine_reason TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        event_type TEXT NOT NULL, payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_baselines (
        baseline_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        suite_id TEXT NOT NULL, suite_revision INTEGER NOT NULL,
        environment_id TEXT NOT NULL, environment_revision INTEGER NOT NULL,
        source_run_id TEXT NOT NULL, target_commit TEXT NOT NULL,
        cohort_sha256 TEXT NOT NULL, summary_json TEXT NOT NULL,
        approved_by TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_comparisons (
        comparison_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, baseline_id TEXT NOT NULL,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        comparison_json TEXT NOT NULL, comparison_sha256 TEXT NOT NULL,
        verdict TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(run_id,baseline_id))""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_gate_decisions (
        decision_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        plan_sha256 TEXT NOT NULL, decision_json TEXT NOT NULL,
        decision_sha256 TEXT NOT NULL, verdict TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_waivers (
        waiver_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        rule_key TEXT NOT NULL, case_keys_json TEXT NOT NULL,
        reason TEXT NOT NULL, approved_by TEXT NOT NULL,
        expires_at TEXT NOT NULL, revoked_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_case_quarantine (
        quarantine_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        suite_id TEXT NOT NULL, case_key TEXT NOT NULL,
        reason TEXT NOT NULL, approved_by TEXT NOT NULL,
        expires_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_triage (
        triage_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL, organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        case_key TEXT NOT NULL, fingerprint_sha256 TEXT NOT NULL,
        role TEXT NOT NULL, status TEXT NOT NULL,
        proposal_json TEXT NOT NULL, evidence_refs_json TEXT NOT NULL,
        budget_cap_usd REAL NOT NULL, created_by TEXT NOT NULL,
        reviewed_by TEXT, pr_url TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS regression_trigger_receipts (
        receipt_id TEXT PRIMARY KEY,
        organization_id TEXT NOT NULL, department_id TEXT NOT NULL,
        provider TEXT NOT NULL, delivery_id TEXT NOT NULL,
        repository TEXT NOT NULL, head_sha TEXT NOT NULL,
        suite_id TEXT NOT NULL, run_id TEXT,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(organization_id,provider,delivery_id))""")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_runs_scope ON regression_runs(organization_id,department_id,suite_id,created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_events_run ON regression_events(run_id,seq)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_artifacts_run ON regression_artifacts(organization_id,department_id,run_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reg_triage_fp ON regression_triage(organization_id,department_id,fingerprint_sha256)")

    for table in IMMUTABLE_TABLES:
        for action in ('UPDATE', 'DELETE'):
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{action}
                BEFORE {action} ON {table} BEGIN
                SELECT RAISE(ABORT,'immutable regression evidence'); END""")
