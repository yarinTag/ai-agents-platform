"""Explicit release after independent cleanup evidence and live Kubernetes reads."""
from governance.sandbox_manifests import build_sandbox_bundle
from storage.runner_cleanup_evidence import CleanupTrust
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from storage.runner_release import check_release_observation, record_released, release_snapshot
from .kubernetes_api import KubernetesCleanupApi
from .kubernetes_cleanup import resource_path


class PostgresClusterReleaser:
    def __init__(self, cleanup, api, current_policy):
        if (not isinstance(cleanup, PostgresRunnerCleanup) or not isinstance(cleanup.trust, CleanupTrust)
                or not isinstance(api, KubernetesCleanupApi) or not callable(current_policy)
                or cleanup.trust.cluster_connection_sha256 != api.connection_sha256):
            raise RunnerConflict('Release requires the pinned cleanup cluster, monitor and current policy.')
        self.cleanup, self.api, self.current_policy = cleanup, api, current_policy

    def _snapshot(self, cursor, org, attempt, revision):
        snapshot = release_snapshot(self.cleanup.journal, cursor, org, attempt, revision,
                                    self.cleanup.trust, self.current_policy)
        if snapshot[0]['installation_id'] != self.api.installation_id:
            raise RunnerConflict('Release belongs to another cluster installation.')
        return snapshot

    def receipts_sha256(self, org, attempt, revision):
        """Return the scoped digest for the installation's independent release monitor."""
        with self.cleanup.journal.transaction(org) as cursor:
            return self._snapshot(cursor, org, attempt, revision)[-1]

    def release(self, org, attempt, revision, proof):
        journal, trust = self.cleanup.journal, self.cleanup.trust
        with journal.transaction(org) as cursor:
            snapshot = self._snapshot(cursor, org, attempt, revision)
            check_release_observation(journal, cursor, snapshot, proof, trust)
        _, _, plan, owned, _ = snapshot
        namespace = build_sandbox_bundle(plan.profile, plan.attempt)[0]['metadata']['name']
        # Check children first, then the exact attempt namespace. The signed
        # infrastructure fence prevents workload recreation during observation.
        paths = [resource_path(namespace, item) for item in owned if item.kind != 'Namespace']
        paths.append(f'/api/v1/namespaces/{namespace}')
        if any(self.api.get(path) is not None for path in paths):
            raise RunnerConflict('Cluster resources are still present.')
        with journal.transaction(org) as cursor:
            current = self._snapshot(cursor, org, attempt, revision)
            if current != snapshot:
                raise RunnerConflict('Cleanup evidence or ownership changed during observation.')
            check_release_observation(journal, cursor, current, proof, trust)
            return record_released(journal, cursor, current, proof)
