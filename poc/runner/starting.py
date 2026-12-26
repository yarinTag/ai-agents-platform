"""Explicit Ready-to-Job coordinator with no workflow or startup registration."""
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_postgres import PostgresRunnerJournal, RunnerConflict
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_ready import RunnerReadyTrust, persisted_ready, require_current_ready
from storage.runner_running import check_running_candidate, record_running
from .cluster_create import submit_cluster_create
from .engine_start_evidence import SignedEngineStart, verify_engine_start
from .kubernetes_inspect import Inspection, inspect_job
from .kubernetes_prerequisites import inspect_prerequisites
from .kubernetes_protocol import ClusterConnection, ClusterTransportError
from .kubernetes_transport import KubernetesTransport
from .kubernetes_workload import verify_workload_objects
from .models import OwnedResource, RunnerPlan
from .readiness import connection_sha256, verify_installation


class PostgresClusterStarter:
    """Launch one plan-bound Job and retain its acknowledged UID for bootstrap."""
    def __init__(self, journal, connection, token_provider, current_policy, ready_trust, *, monitor_key=None):
        if (not isinstance(journal, PostgresRunnerJournal) or not isinstance(ready_trust, RunnerReadyTrust)
                or not callable(token_provider) or not callable(current_policy)):
            raise RunnerConflict('Explicit cluster, Ready and current Start authority required.')
        if monitor_key is not None and (not isinstance(monitor_key, Ed25519PublicKey) or any(
                monitor_key.public_bytes_raw() == key.public_bytes_raw()
                for key in (ready_trust.receiver_key, ready_trust.installation_key))):
            raise RunnerConflict('The engine monitor requires a separate pinned public key.')
        self.journal = journal
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        self.token_provider, self.current_policy, self.ready_trust = token_provider, current_policy, ready_trust
        self.monitor_key = monitor_key

    def _preflight(self, org, attempt, owner_token, owner_epoch, revision):
        journal = self.journal
        with journal.transaction(org) as cursor:
            row, installation = journal.locked_attempt(cursor, org, attempt)
            journal.check_owner(cursor, row, installation, owner_token, owner_epoch)
            if (row['state'] != 'Ready' or row['operation_state'] != 'IDLE'
                    or type(revision) is not int or row['revision'] != revision):
                raise RunnerConflict('Start requires the current Ready revision.')
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            if row['plan_sha256'] != plan.fingerprint() or self.current_policy(cursor, plan) is not True:
                raise RunnerConflict('Current Start policy denied.')
            resources = tuple(OwnedResource.model_validate(item) for item in json.loads(row['resources_json']))
            evidence = require_current_ready(journal, cursor, row, plan, resources, self.ready_trust)
            accepted = evidence.installation.claims
            if connection_sha256(self.connection) != accepted.cluster_connection_sha256:
                raise RunnerConflict('Start requires the approved cluster authority and CA.')
        with KubernetesTransport(plan, self.connection, self.token_provider, lambda *_: False) as transport:
            inspect_prerequisites(transport, plan, resources, accepted.runtime_class)
        return plan, resources[0]

    def start(self, org, attempt, owner_token, owner_epoch, revision):
        """Return the acknowledged Job UID. The attempt stays Ready during bootstrap."""
        plan, namespace = self._preflight(org, attempt, owner_token, owner_epoch, revision)
        operations = PostgresRunnerOperations(self.journal)
        started = operations.begin(org, attempt, owner_token, owner_epoch, revision, 'Start',
                                   ready_trust=self.ready_trust)
        operation_token = started['operation_token']
        authority = PostgresClusterCreateAuthority(self.journal, plan, owner_token, owner_epoch,
            operation_token, self.current_policy, ready_trust=self.ready_trust)
        try:
            return submit_cluster_create(authority, self.connection, self.token_provider, 'Job', namespace)
        except ClusterTransportError as error:
            if error.outcome == 'NOT_DISPATCHED':
                # A lost commit acknowledgement can still leave an effect in PostgreSQL.
                # The locked finish operation can clear Start only if that effect is absent.
                try:
                    operations.finish(org, attempt, operation_token, outcome='NOT_DISPATCHED')
                except RunnerConflict:
                    pass
            raise

    def inspect_current_job(self, org, attempt, revision):
        """Read a job through the signed installation and current diagnostic authority."""
        journal, trust = self.journal, self.ready_trust
        connection = self.connection
        cluster_digest = connection_sha256(connection)

        def snapshot():
            with journal.transaction(org) as cursor:
                row, installation = journal.locked_attempt(cursor, org, attempt)
                if (type(revision) is not int or row['revision'] != revision
                        or row['recovery_epoch'] != installation['recovery_epoch']
                        or row['state'] not in ('Ready', 'Running', 'Stopping', 'CleanupFailed')):
                    raise RunnerConflict('Job inspection requires the current attempt revision.')
                plan = RunnerPlan.model_validate_json(row['plan_json'])
                if plan.fingerprint() != row['plan_sha256'] or self.current_policy(cursor, plan) is not True:
                    raise RunnerConflict('Current Job inspection policy denied.')
                resources = tuple(OwnedResource.model_validate(item) for item in json.loads(row['resources_json']))
                if tuple(item.kind for item in resources) != PostgresClusterCreateAuthority.ORDER:
                    raise RunnerConflict('Job inspection requires the acknowledged resource inventory.')
                ready = persisted_ready(journal, cursor, row, trust)
                # Prove the historical cluster binding. The observation grants no
                # Start permission when the original Ready window has elapsed.
                accepted = verify_installation(ready.installation, trust.installation_key, trust.receiver_key,
                    plan, row['installation_id'], now=ready.preparation_started_at)
                if (ready.preparation_started_at > journal.now(cursor) or ready.plan_sha256 != plan.fingerprint()
                        or ready.resources != resources[:-1] or accepted.cluster_connection_sha256 != cluster_digest):
                    raise RunnerConflict('Job inspection requires the approved cluster and Ready binding.')
                acknowledgements = []
                for resource in (resources[0], resources[-1]):
                    effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'],
                        PostgresClusterCreateAuthority.effect_id(attempt, resource.kind))
                    if (effect['state'], effect['attempt_id'], effect['owner_epoch'], effect['recovery_epoch'],
                            json.loads(effect['receipt_json'] or 'null')) != (
                            'SUCCEEDED', attempt, row['owner_epoch'], row['recovery_epoch'],
                            {'kind': 'kubernetes-create', 'resource': resource.model_dump()}):
                        raise RunnerConflict('Job inspection requires durable create acknowledgements.')
                    acknowledgements.append((effect['request_sha256'], effect['revision']))
                return plan, resources, ready, tuple(acknowledgements)

        captured = snapshot()
        plan, resources, _, _ = captured

        def recheck():
            if snapshot() != captured:
                raise RunnerConflict('Job inspection binding changed during cluster observation.')

        def credentials():
            recheck()
            return self.token_provider()

        with KubernetesTransport(plan, connection, credentials, lambda *_: False) as transport:
            observed = inspect_job(transport, plan, resources)
        recheck()
        return observed

    def mark_running(self, proof, current_workload_policy, *, expected_revision=None):
        """Observe the signed engine's live container and settle Running atomically."""
        monitor_key = self.monitor_key
        if (not isinstance(proof, SignedEngineStart) or monitor_key is None or not callable(current_workload_policy)):
            raise RunnerConflict('A separate engine monitor key and current workload policy are required.')
        journal = self.journal
        org = proof.observation.workload.organization_id
        digest = connection_sha256(self.connection)

        def candidate(cursor):
            observation = verify_engine_start(proof, monitor_key, now=journal.now(cursor))
            row, plan, resources = check_running_candidate(journal, cursor, observation, self.ready_trust,
                                                            current_workload_policy, digest)
            if self.current_policy(cursor, plan) is not True:
                raise RunnerConflict('Current execution policy denied.')
            return row, plan, resources, observation

        with journal.transaction(org) as cursor:
            row, plan, resources, observed = candidate(cursor)
            revision = row['revision']
            if expected_revision is not None and revision != expected_revision:
                raise RunnerConflict('Start revision changed while obtaining engine evidence.')
        with KubernetesTransport(plan, self.connection, self.token_provider, lambda *_: False) as transport:
            verify_workload_objects(transport, plan, resources, observed.workload, container_id=observed.container_id)
        with journal.transaction(org) as cursor:
            row, persisted, owned, current = candidate(cursor)
            if (row['revision'], persisted, owned, current) != (revision, plan, resources, observed):
                raise RunnerConflict('Start authority changed during workload observation.')
            verify_engine_start(proof, monitor_key, now=journal.now(cursor))
            record_running(journal, cursor, row, proof)
        return Inspection('RUNNING', 'ENGINE_START_VERIFIED')
