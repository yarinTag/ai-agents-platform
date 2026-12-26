"""Fetch independently produced evidence and settle it through existing Runner gates."""
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from storage.runner_cleanup_evidence import CleanupTrust
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from .models import RunnerPlan
from .monitor_evidence import monitor_scope
from .monitor_http import RunnerMonitorClient
from .readiness import connection_sha256
from .releasing import PostgresClusterReleaser
from .starting import PostgresClusterStarter


class RunnerLifecycleMonitor:
    """Explicit control-plane integration. Each call performs one observation."""
    def __init__(self, client):
        if not isinstance(client, RunnerMonitorClient):
            raise TypeError('An explicitly pinned Runner monitor client is required.')
        self.client = client

    def _require_observation_key(self, evidence_key):
        if (not isinstance(evidence_key, Ed25519PublicKey)
                or self.client.reply_key.public_bytes_raw() == evidence_key.public_bytes_raw()):
            raise RunnerConflict('The monitor channel and underlying evidence require separate pinned keys.')

    def observe_running(self, starter, org, attempt, owner_token, owner_epoch, revision, current_workload_policy):
        if not isinstance(starter, PostgresClusterStarter):
            raise TypeError('Explicit Start coordinator required.')
        self._require_observation_key(starter.monitor_key)
        journal = starter.journal
        with journal.transaction(org) as cursor:
            row, installation = journal.locked_attempt(cursor, org, attempt)
            journal.check_owner(cursor, row, installation, owner_token, owner_epoch)
            if (type(revision) is not int or row['revision'] != revision
                    or (row['state'], row['operation'], row['operation_state']) != ('Ready', 'Start', 'STARTED')
                    or not any(item['kind'] == 'Job' for item in json.loads(row['resources_json']))):
                raise RunnerConflict('Engine observation requires the current acknowledged Start revision.')
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            if plan.fingerprint() != row['plan_sha256'] or starter.current_policy(cursor, plan) is not True:
                raise RunnerConflict('Current engine observation policy denied.')
            scope = monitor_scope('engine-start', row, installation, connection_sha256(starter.connection))
        proof = self.client.observe(scope)
        return starter.mark_running(proof, current_workload_policy, expected_revision=revision)

    def observe_termination(self, cleanup, org, attempt, revision, *, authorize):
        if not isinstance(cleanup, PostgresRunnerCleanup) or not isinstance(cleanup.trust, CleanupTrust):
            raise TypeError('Explicit cleanup coordinator and monitor trust required.')
        self._require_observation_key(cleanup.trust.monitor_key)
        with cleanup.journal.transaction(org) as cursor:
            row, installation = cleanup.journal.locked_attempt(cursor, org, attempt)
            if (type(revision) is not int or row['revision'] != revision or not row['revoked']
                    or row['state'] not in {'Stopping', 'CleanupFailed'}
                    or not any(item['kind'] == 'Job' for item in json.loads(row['resources_json']))):
                raise RunnerConflict('Termination observation requires the revoked Job revision.')
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            if plan.fingerprint() != row['plan_sha256'] or authorize(cursor, plan) is not True:
                raise RunnerConflict('Current termination observation policy denied.')
            scope = monitor_scope('termination', row, installation, cleanup.trust.cluster_connection_sha256)
        proof = self.client.observe(scope)
        return cleanup.verify_termination(org, attempt, revision, proof, authorize=authorize)

    def observe_release(self, releaser, org, attempt, revision):
        if not isinstance(releaser, PostgresClusterReleaser):
            raise TypeError('Explicit release coordinator required.')
        trust = releaser.cleanup.trust
        self._require_observation_key(trust.monitor_key)
        with releaser.cleanup.journal.transaction(org) as cursor:
            row, installation, _, _, digest = releaser._snapshot(cursor, org, attempt, revision)
            scope = monitor_scope('release', row, installation, trust.cluster_connection_sha256,
                                  receipts_sha256=digest)
        proof = self.client.observe(scope)
        return releaser.release(org, attempt, revision, proof)
