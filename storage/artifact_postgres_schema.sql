-- Explicit opt-in initialization only; no application startup integration.
CREATE TABLE IF NOT EXISTS agent_artifact_manifests (
    organization_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    environment_id TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, snapshot_id),
    FOREIGN KEY (organization_id, attempt_id) REFERENCES
        sandbox_runner_attempts (organization_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS agent_artifact_inputs (
    organization_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    PRIMARY KEY (organization_id, attempt_id),
    FOREIGN KEY (organization_id, attempt_id) REFERENCES
        sandbox_runner_attempts (organization_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS agent_artifact_quarantine (
    organization_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, snapshot_id),
    FOREIGN KEY (organization_id, installation_id) REFERENCES
        sandbox_runner_installations (organization_id, installation_id),
    FOREIGN KEY (organization_id, snapshot_id) REFERENCES
        agent_artifact_manifests (organization_id, snapshot_id)
);
CREATE TABLE IF NOT EXISTS agent_environment_heads (
    organization_id TEXT NOT NULL,
    environment_id TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    installation_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    version BIGINT NOT NULL DEFAULT 0 CHECK (version >= 0),
    snapshot_id TEXT,
    PRIMARY KEY (organization_id, environment_id, domain_id),
    FOREIGN KEY (organization_id, installation_id) REFERENCES
        sandbox_runner_installations (organization_id, installation_id),
    FOREIGN KEY (organization_id, snapshot_id) REFERENCES
        agent_artifact_manifests (organization_id, snapshot_id),
    CHECK ((version = 0 AND snapshot_id IS NULL) OR
           (version > 0 AND snapshot_id IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS agent_artifact_promotions (
    organization_id TEXT NOT NULL,
    environment_id TEXT NOT NULL,
    domain_id TEXT NOT NULL,
    version BIGINT NOT NULL CHECK (version > 0),
    snapshot_id TEXT NOT NULL,
    owner_epoch BIGINT NOT NULL,
    recovery_epoch BIGINT NOT NULL,
    promoted_at BIGINT NOT NULL,
    PRIMARY KEY (organization_id, environment_id, domain_id, version),
    UNIQUE (organization_id, snapshot_id),
    FOREIGN KEY (organization_id, snapshot_id) REFERENCES
        agent_artifact_manifests (organization_id, snapshot_id)
);
DO $$
DECLARE item TEXT;
BEGIN
  FOREACH item IN ARRAY ARRAY['agent_artifact_manifests', 'agent_artifact_inputs',
      'agent_artifact_quarantine',
      'agent_environment_heads', 'agent_artifact_promotions'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', item);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', item);
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname=current_schema()
                   AND tablename=item AND policyname='artifact_tenant') THEN
      EXECUTE format('CREATE POLICY artifact_tenant ON %I USING '
        '(organization_id=NULLIF(current_setting(''app.current_org_id'',true),'''')) '
        'WITH CHECK (organization_id=NULLIF(current_setting(''app.current_org_id'',true),''''))', item);
    END IF;
  END LOOP;
END $$;
