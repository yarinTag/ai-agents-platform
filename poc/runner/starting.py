"""Explicit Ready-to-Job coordinator with no workflow or startup registration."""
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_postgres import PostgresRunnerJournal, RunnerConflict
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_ready import RunnerReadyTrust, require_current_ready
from storage.runner_running import check_running_candidate, record_running
from .cluster_create import submit_cluster_create
from .engine_start_evidence import SignedEngineStart, verify_engine_start
from .kubernetes_inspect import Inspection
from .kubernetes_prerequisites import inspect_prerequisites
from .kubernetes_protocol import ClusterConnection, ClusterTransportError
from .kubernetes_transport import KubernetesTransport
from .kubernetes_workload import verify_workload_objects
from .models import OwnedResource, RunnerPlan
from .readiness import connection_sha256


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
