"""Opt-in loop for stopping expired Runner Jobs in one installation."""
import logging

from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from .kubernetes_api import KubernetesCleanupApi
from .kubernetes_cleanup import dispatch_expired_job

logger = logging.getLogger(__name__)


class RunnerDeadlineController:
    def __init__(self, cleanup, api, organization_id, *, authorize, interval_seconds=1, batch_size=32):
        if (not isinstance(cleanup, PostgresRunnerCleanup) or not isinstance(api, KubernetesCleanupApi)
                or not isinstance(organization_id, str) or not organization_id or organization_id != organization_id.strip()
                or not callable(authorize) or type(interval_seconds) is not int or not 1 <= interval_seconds <= 60
                or type(batch_size) is not int or not 1 <= batch_size <= 100):
            raise RunnerConflict('Explicit organization, cluster, policy and bounded polling required.')
        if cleanup.trust is not None and cleanup.trust.cluster_connection_sha256 != api.connection_sha256:
            raise RunnerConflict('Deadline Stop connection differs from the approved cluster.')
        self.cleanup, self.api, self.organization_id = cleanup, api, organization_id
        self.authorize, self.interval_seconds, self.batch_size = authorize, interval_seconds, batch_size

    def run(self, stop):
        """Run in the installation worker until the caller's threading.Event is set."""
        after = None
        while not stop.is_set():
            try:
                candidates = self.cleanup.expired_jobs(self.organization_id, self.api.installation_id,
                                                       after=after, limit=self.batch_size)
                for candidate in candidates:
                    if stop.is_set():
                        return
                    after = candidate
                    self._stop(candidate[1])
                if len(candidates) < self.batch_size:
                    after = None
            except Exception:
                logger.warning('Runner deadline scan is temporarily unavailable.')
            stop.wait(self.interval_seconds)

    def _stop(self, attempt):
        try:
            result = dispatch_expired_job(self.cleanup, self.api, self.organization_id, attempt,
                                          authorize=self.authorize)
        except RunnerConflict:
            # Concurrent cleanup or current policy can reject a scanned candidate.
            return
        except Exception:
            logger.warning('Runner deadline Stop could not be evaluated.')
            return
        if result.state == 'UNKNOWN':
            logger.warning('Runner deadline Stop requires reconciliation.')
