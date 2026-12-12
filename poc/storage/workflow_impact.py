"""Tenant-scoped GitHub impact observations with provider-natural deduplication."""
from .external_identities import connector_settings
from integrations.identity_proofs import InvalidProof
import time


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_pr_impact_events (
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        connector_id TEXT NOT NULL REFERENCES mcp_connectors(id) ON DELETE CASCADE,
        installation_id TEXT NOT NULL,
        repository_id TEXT NOT NULL,
        repository TEXT NOT NULL,
        pull_number INTEGER NOT NULL,
        pull_id INTEGER NOT NULL,
        head_ref TEXT NOT NULL,
        head_sha TEXT NOT NULL,
        opened_at INTEGER NOT NULL,
        event_key TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('OPEN','CLOSED','MERGED','REVIEW_COMMENT')),
        occurred_at INTEGER NOT NULL,
        merge_sha TEXT,
        PRIMARY KEY (organization_id, connector_id, installation_id, repository_id, pull_id, event_key)
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_workflow_pr_impact_scope ON workflow_pr_impact_events(
        organization_id, connector_id, repository, pull_number, head_ref, opened_at)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS workflow_pr_impact_reverts (
        organization_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        connector_id TEXT NOT NULL REFERENCES mcp_connectors(id) ON DELETE CASCADE,
        installation_id TEXT NOT NULL, repository_id TEXT NOT NULL, pull_id INTEGER NOT NULL,
        merge_sha TEXT NOT NULL, revert_sha TEXT NOT NULL, target_ref TEXT NOT NULL,
        observed_tip TEXT NOT NULL, observed_at INTEGER NOT NULL,
        PRIMARY KEY (organization_id,connector_id,installation_id,repository_id,pull_id,merge_sha,revert_sha)
    )""")


def record(db, connector_id, expected_version, observation):
    return record_observations(db, connector_id, expected_version, [observation]) == 1


def record_observations(db, connector_id, expected_version, observations, *, authorize=None, revert=None, settle=None):
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        organization_id, provider, settings, version = connector_settings(conn, connector_id)
        if provider != 'github' or version != expected_version:
            raise InvalidProof('PROVIDER_ROTATED')
        _, installation, (repositories, _, _) = settings
        if authorize is not None:
            authorize()
        if any(installation != item.installation_id or repositories.get(item.repository_id) != item.repository
               for item in observations):
            raise InvalidProof('PROVIDER_ROTATED')
        cursor = conn.executemany("""INSERT INTO workflow_pr_impact_events (
            organization_id,connector_id,installation_id,repository_id,repository,pull_number,pull_id,
            head_ref,head_sha,opened_at,event_key,state,occurred_at,merge_sha
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            [(organization_id, connector_id, installation, observation.repository_id, observation.repository,
             observation.pull_number, observation.pull_id, observation.head_ref, observation.head_sha, observation.opened_at,
             observation.event_key, observation.state, observation.occurred_at, observation.merge_sha)
             for observation in observations])
        if revert is not None:
            pull = observations[0]
            target_ref, revert_sha, observed_tip = revert
            if pull.state != 'MERGED' or not pull.merge_sha:
                raise ValueError('A verified revert requires the original merge observation.')
            conn.execute("""INSERT INTO workflow_pr_impact_reverts (
                organization_id,connector_id,installation_id,repository_id,pull_id,merge_sha,revert_sha,
                target_ref,observed_tip,observed_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (organization_id, connector_id, installation, pull.repository_id, pull.pull_id, pull.merge_sha,
                 revert_sha, target_ref, observed_tip, int(time.time())))
        if settle is not None:
            settle(conn)
        return cursor.rowcount
