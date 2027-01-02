-- Explicit opt-in fresh-schema migration; never run from application startup.
CREATE TABLE IF NOT EXISTS sandbox_runner_installations (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    recovery_epoch BIGINT NOT NULL DEFAULT 1 CHECK (recovery_epoch > 0),
    PRIMARY KEY (organization_id, installation_id)
);
CREATE TABLE IF NOT EXISTS sandbox_runner_attempts (
    organization_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    recovery_epoch BIGINT NOT NULL,
    plan_json TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'Requested' CHECK (state IN
      ('Requested','Preparing','Ready','Running','Stopping','Released','CleanupFailed')),
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0),
    revoked BOOLEAN NOT NULL DEFAULT FALSE,
    owner_epoch BIGINT NOT NULL DEFAULT 0 CHECK (owner_epoch >= 0),
    claim_token TEXT,
    lease_until BIGINT NOT NULL DEFAULT 0,
    deadline_at BIGINT NOT NULL,
    operation TEXT CHECK (operation IN ('Provision','Start','Stop','Delete')),
    operation_state TEXT NOT NULL DEFAULT 'IDLE' CHECK
      (operation_state IN ('IDLE','STARTED','UNKNOWN')),
    operation_token TEXT,
    resources_json TEXT NOT NULL DEFAULT '[]',
    reason TEXT NOT NULL DEFAULT 'CREATED',
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, attempt_id),
    FOREIGN KEY (organization_id, installation_id) REFERENCES
      sandbox_runner_installations (organization_id, installation_id)
);
CREATE TABLE IF NOT EXISTS sandbox_runner_effects (
    organization_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    effect_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    owner_epoch BIGINT NOT NULL,
    recovery_epoch BIGINT NOT NULL,
    state TEXT NOT NULL DEFAULT 'INTENT' CHECK
      (state IN ('INTENT','IN_FLIGHT','SUCCEEDED','FAILED','UNKNOWN')),
    receipt_json TEXT,
    revision BIGINT NOT NULL DEFAULT 1,
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, execution_id, effect_id),
    FOREIGN KEY (organization_id, attempt_id) REFERENCES
      sandbox_runner_attempts (organization_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS sandbox_runner_history (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    organization_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    event TEXT NOT NULL,
    effect_id TEXT,
    owner_epoch BIGINT NOT NULL,
    recorded_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS sandbox_runner_cleanup (
    organization_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    cleanup_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('Stop','Delete')),
    resource_kind TEXT NOT NULL,
    resource_name TEXT NOT NULL,
    resource_uid TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    recovery_epoch BIGINT NOT NULL,
    operation_token TEXT NOT NULL,
    state TEXT NOT NULL CHECK
      (state IN ('STARTED','NOT_DISPATCHED','UNKNOWN','REQUEST_ACCEPTED')),
    acknowledged_uid TEXT,
    revision BIGINT NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, attempt_id, cleanup_id),
    FOREIGN KEY (organization_id, attempt_id) REFERENCES
      sandbox_runner_attempts (organization_id, attempt_id),
    CHECK ((state = 'REQUEST_ACCEPTED' AND acknowledged_uid IS NOT NULL AND acknowledged_uid = resource_uid)
           OR (state <> 'REQUEST_ACCEPTED' AND acknowledged_uid IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS sandbox_runner_cleanup_pending
    ON sandbox_runner_cleanup (organization_id, attempt_id)
    WHERE state IN ('STARTED','UNKNOWN');
CREATE INDEX IF NOT EXISTS sandbox_runner_effect_attempt
    ON sandbox_runner_effects (organization_id, attempt_id, state);
CREATE INDEX IF NOT EXISTS sandbox_runner_attempt_deadline
    ON sandbox_runner_attempts (organization_id, installation_id, deadline_at, attempt_id)
    WHERE state <> 'Released';
-- Explicit initialization also upgrades an existing inactive journal additively.
ALTER TABLE sandbox_runner_attempts ADD COLUMN IF NOT EXISTS operation_token TEXT;
ALTER TABLE sandbox_runner_attempts ADD COLUMN IF NOT EXISTS submission_task_id TEXT;

CREATE TABLE IF NOT EXISTS sandbox_runner_submissions (
    organization_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    initiator_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('task','workflow','playground')),
    workflow_id TEXT,
    workflow_revision BIGINT,
    definition_sha256 TEXT,
    policy_sha256 TEXT NOT NULL,
    identity_sha256 TEXT NOT NULL,
    recovery_epoch BIGINT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (organization_id,execution_id),
    UNIQUE (organization_id,initiator_id,request_id)
);
CREATE TABLE IF NOT EXISTS sandbox_runner_queue (
    organization_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    task_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    agent_sha256 TEXT NOT NULL,
    depends_json TEXT NOT NULL,
    budget_id TEXT NOT NULL,
    attempt_id TEXT,
    PRIMARY KEY (organization_id,task_id),
    UNIQUE (organization_id,execution_id,step_key),
    UNIQUE (organization_id,attempt_id),
    FOREIGN KEY (organization_id,execution_id) REFERENCES sandbox_runner_submissions,
    FOREIGN KEY (organization_id,attempt_id) REFERENCES sandbox_runner_attempts
);

CREATE TABLE IF NOT EXISTS sandbox_runner_reviews (
    organization_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    expires_at BIGINT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('WAITING_APPROVAL','CLAIMED','REJECTED','TIMED_OUT','CANCELLED')),
    evidence_sha256 TEXT NOT NULL,
    decided_by TEXT,
    PRIMARY KEY (organization_id,execution_id,step_key),
    FOREIGN KEY (organization_id,execution_id) REFERENCES sandbox_runner_submissions
);
CREATE TABLE IF NOT EXISTS sandbox_runner_votes (
    organization_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    step_key TEXT NOT NULL,
    user_id TEXT NOT NULL,
    approved BOOLEAN NOT NULL,
    voted_at BIGINT NOT NULL,
    evidence_sha256 TEXT NOT NULL,
    PRIMARY KEY (organization_id,execution_id,step_key,user_id),
    FOREIGN KEY (organization_id,execution_id,step_key) REFERENCES sandbox_runner_reviews
);

CREATE TABLE IF NOT EXISTS sandbox_runner_outcomes (
    organization_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    signature BYTEA NOT NULL CHECK (octet_length(signature)=64),
    output_text TEXT NOT NULL CHECK (octet_length(output_text)<=262144),
    settled BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (organization_id,attempt_id),
    FOREIGN KEY (organization_id,attempt_id) REFERENCES sandbox_runner_attempts
);

-- Application role must not be superuser/BYPASSRLS. Migration role owns DDL.
DO $$
DECLARE table_name TEXT;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'sandbox_runner_installations', 'sandbox_runner_attempts',
    'sandbox_runner_effects', 'sandbox_runner_history', 'sandbox_runner_cleanup',
    'sandbox_runner_submissions', 'sandbox_runner_queue', 'sandbox_runner_outcomes',
    'sandbox_runner_reviews', 'sandbox_runner_votes'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', table_name);
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                   WHERE schemaname = current_schema() AND tablename = table_name
                     AND policyname = 'runner_tenant') THEN
      EXECUTE format(
        'CREATE POLICY runner_tenant ON %I USING '
        '(organization_id = NULLIF(current_setting(''app.current_org_id'', true), '''')) '
        'WITH CHECK '
        '(organization_id = NULLIF(current_setting(''app.current_org_id'', true), ''''))',
        table_name);
    END IF;
  END LOOP;
END $$;
