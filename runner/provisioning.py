"""Inactive host-only one-resource Provision coordinator; never creates a Job.

No registration, default credentials, loop, retry or workflow dispatch.
Server-side admission/fencing remains mandatory before any production use.
"""
import json
import secrets
import time

from governance.sandbox_manifests import build_sandbox_bundle
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_postgres_operations import PostgresRunnerOperations
from storage.runner_input_dispatch import commit_dispatch, current_binding, effect_id, locked_delivery
from storage.runner_ready import RunnerReadyTrust, record_verified_ready
from .cluster_create import submit_cluster_create
from .input_delivery import CompletedInputDelivery
from .input_delivery_http import RunnerInputDeliveryClient
from .kubernetes_inspect import Inspection
from .kubernetes_prerequisites import PREREQUISITES, RuntimeClassExpectation, inspect_prerequisites
from .kubernetes_protocol import ClusterConnection
from .kubernetes_transport import KubernetesTransport
from .models import OwnedResource, RunnerMachineProfiles, RunnerPlan, validate_plan
from .prepared_input import PreparedRunnerInput
from .readiness import ReadyEvidence, connection_sha256, verify_input_observation, verify_installation


class ProvisionReceiptPending(RuntimeError):
    """Private reconciliation evidence; no retry or success implied."""
    def __init__(self, kind, request_sha256, resource=None):
        super().__init__('PROVISION_RECEIPT_PENDING')
        self.kind, self.request_sha256, self.resource = kind, request_sha256, resource


class InputDeliveryPending(RuntimeError):
    """A committed delivery must be reconciled; never replay it."""


class PostgresClusterProvisioner:
    """Provision one next prerequisite, using concrete TLS and PostgreSQL only.

    Explicit host inputs are not an API or deployment activation switch.
    provision_next returns an OwnedResource or None after all four prerequisites.
    mark_ready separately verifies pre-Job preparation.
    """
    KINDS = PREREQUISITES

    def __init__(self, authority, connection, token_provider):
        if not isinstance(authority, PostgresClusterCreateAuthority) or not callable(token_provider):
            raise RunnerConflict('Explicit bound authority and cluster credentials required.')
        self.authority = authority
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        self.token_provider = token_provider

    def _snapshot(self, verify_input=None):
        a = self.authority
        plan = validate_plan(a.plan)
        if plan.fingerprint() != a._plan_sha256:
            raise RunnerConflict('Provision plan changed.')
        org, attempt = plan.attempt.organization_id, plan.attempt.attempt_id
        j = a.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            j.check_owner(cursor, row, installation, a.owner_token, a.owner_epoch)
            PostgresRunnerOperations._matches(row, a.operation_token)
            stored = RunnerPlan.model_validate_json(row['plan_json'])
            if (stored.fingerprint() != a._plan_sha256 or row['plan_sha256'] != a._plan_sha256
                    or row['operation'] != 'Provision' or row['state'] != 'Preparing'):
                raise RunnerConflict('Provision requires its current immutable Preparing operation.')
            resources = [OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])]
            if len(resources) > 4 or tuple(item.kind for item in resources) != self.KINDS[:len(resources)]:
                raise RunnerConflict('Provision resource receipts are not an ordered prefix.')
            expected = {item['kind']: item['metadata']['name'] for item in
                        build_sandbox_bundle(plan.profile, plan.attempt)}
            for resource in resources:
                effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'],
                    a.effect_id(attempt, resource.kind))
                receipt = {'kind': 'kubernetes-create', 'resource': resource.model_dump()}
                if (resource.name != expected[resource.kind] or effect['attempt_id'] != attempt
                        or effect['owner_epoch'] != a.owner_epoch
                        or effect['recovery_epoch'] != row['recovery_epoch']
                        or effect['state'] != 'SUCCEEDED' or
                        json.loads(effect['receipt_json'] or 'null') != receipt):
                    raise RunnerConflict('Provision prerequisite lacks matching successful create provenance.')
            cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s '
                "AND attempt_id=%s AND state IN ('IN_FLIGHT','UNKNOWN') LIMIT 1", (org, attempt))
            if cursor.fetchone():
                raise RunnerConflict('Unresolved dispatch prohibits provisioning or replay.')
            if a.current_policy(cursor, stored) is not True:
                raise RunnerConflict('Current provisioning authority denied.')
            if verify_input is not None:
                verify_input(cursor, row, stored, tuple(resources))
            j.check_owner(cursor, row, installation, a.owner_token, a.owner_epoch)
            return stored, row['revision'], tuple(resources), row['installation_id']

    def verify_prerequisites(self, profiles, machine_size, runtime_class):
        """Observe exact guards for the current plan. The attempt stays Preparing."""
        if not isinstance(profiles, RunnerMachineProfiles) or not isinstance(runtime_class, RuntimeClassExpectation):
            raise RunnerConflict('Explicit machine profiles and an installed RuntimeClass pin are required.')
        snapshot = self._snapshot()
        plan, _, resources, _ = snapshot
        if len(resources) != len(self.KINDS) or profiles.for_size(machine_size) != plan.profile:
            raise RunnerConflict('Machine profile or acknowledged prerequisites do not match the plan.')
        with KubernetesTransport(plan, self.connection, self.token_provider, lambda *_: False) as transport:
            inspect_prerequisites(transport, plan, resources, runtime_class)
        if self._snapshot() != snapshot:
            raise RunnerConflict('Prerequisite authority or durable receipts changed during observation.')
        return Inspection('OBSERVED', 'CLUSTER_PREREQUISITES_MATCH')

    def prepare_pilot_input(self, blobs, parent):
        """Build an input receipt exclusively from current installed submission rows."""
        from .pilot_input import bind_pilot_input
        authority = self.authority
        attempt = authority.plan.attempt
        assembler, sources = bind_pilot_input(authority.journal, blobs, attempt.organization_id,
                                             attempt.attempt_id, authority.owner_token, authority.owner_epoch)
        return self.prepare_input(assembler, parent, sources=sources)

    def prepare_input(self, assembler, parent, *, sources):
        """Create a verified host-only input copy under the current Preparing operation."""
        if (not isinstance(assembler, PostgresArtifactInputAssembler)
                or assembler.artifacts.journal is not self.authority.journal):
            raise RunnerConflict('Input preparation requires the same Runner authority journal.')
        plan, _, resources, installation_id = self._snapshot()
        if len(resources) != len(self.KINDS):
            raise RunnerConflict('Input preparation requires acknowledged prerequisites.')
        a = self.authority
        payload = assembler.assemble(plan.attempt.organization_id, plan.attempt.attempt_id,
                                     a.owner_token, a.owner_epoch, sources=sources)

        def current(inventory):
            def verify(cursor, row, persisted, acknowledged):
                if (persisted != plan or row['installation_id'] != installation_id
                        or acknowledged != resources):
                    raise RunnerConflict('Staged input no longer matches its Preparing operation.')
                assembler._verify_inventory(cursor, row, persisted, inventory)

            self._snapshot(verify)
            return True

        return PreparedRunnerInput(plan, installation_id, payload, parent, current)

    def deliver_input(self, assembler, prepared, client):
        """Send once after durable dispatch, then settle the signed destination proof."""
        if (not isinstance(assembler, PostgresArtifactInputAssembler)
                or assembler.artifacts.journal is not self.authority.journal
                or not isinstance(prepared, PreparedRunnerInput)
                or not isinstance(client, RunnerInputDeliveryClient)):
            raise RunnerConflict('Input delivery requires the bound staged copy and an explicit receiver.')
        authority = self.authority
        plan = validate_plan(authority.plan)
        effects = PostgresRunnerEffects(authority.journal)
        identity = (plan.attempt.organization_id, plan.attempt.attempt_id,
                    authority.owner_token, authority.owner_epoch, effect_id(plan.attempt.attempt_id))

        def send(payload, inventory):
            dispatch = None

            def authorize(cursor, row, persisted, resources):
                nonlocal dispatch
                if prepared._plan_sha256 != persisted.fingerprint() or prepared._installation != row['installation_id']:
                    raise RunnerConflict('Staged input belongs to another immutable attempt.')
                assembler._verify_inventory(cursor, row, persisted, inventory)
                binding = current_binding(row, persisted, client.receiver_id, len(payload))
                dispatch = binding, commit_dispatch(authority.journal, cursor, row, binding)

            self._snapshot(authorize)
            binding, issued_at = dispatch
            try:
                receipt = client.deliver(binding, payload, not_before=issued_at)
            except BaseException as error:
                try:
                    effects.settle(*identity, 'UNKNOWN')
                except Exception:
                    raise InputDeliveryPending('INPUT_DELIVERY_SETTLEMENT_PENDING') from None
                if not isinstance(error, Exception):
                    raise
                raise InputDeliveryPending('INPUT_DELIVERY_OUTCOME_UNKNOWN') from None
            try:
                delivery = CompletedInputDelivery(binding=binding, readback=receipt, dispatched_at=issued_at)
                effects.settle(*identity, 'SUCCEEDED', delivery.model_dump())
            except Exception:
                raise InputDeliveryPending('INPUT_DELIVERY_SETTLEMENT_PENDING') from None
            self._snapshot(lambda cursor, row, persisted, _: assembler._verify_inventory(cursor, row, persisted, inventory))
            return receipt

        return prepared._with_verified_bytes(send)

    def mark_ready(self, prepared, client, profiles, machine_size, approval, trust):
        """Settle pre-Job Ready only after fresh cluster and destination observations."""
        if (not isinstance(trust, RunnerReadyTrust) or not isinstance(trust.assembler, PostgresArtifactInputAssembler)
                or trust.assembler.artifacts.journal is not self.authority.journal
                or not isinstance(prepared, PreparedRunnerInput) or not isinstance(client, RunnerInputDeliveryClient)
                or not isinstance(profiles, RunnerMachineProfiles)):
            raise RunnerConflict('Ready requires explicit installation, input and source authority.')
        journal = self.authority.journal

        def inspect(payload, inventory):
            delivery = None

            def authorize(cursor, row, plan, resources):
                nonlocal delivery
                if (len(resources) != len(self.KINDS) or prepared._plan_sha256 != plan.fingerprint()
                        or prepared._installation != row['installation_id']):
                    raise RunnerConflict('Ready requires the exact staged input and owned resources.')
                trust.assembler._verify_inventory(cursor, row, plan, inventory)
                delivery = locked_delivery(cursor, row, plan)
                if delivery.binding.size != len(payload):
                    raise RunnerConflict('Delivered byte count differs from the host read-back.')

            snapshot = self._snapshot(authorize)
            plan, revision, resources, installation_id = snapshot
            claims = verify_installation(approval, trust.installation_key, trust.receiver_key, plan,
                                         installation_id, now=int(time.time()))
            if (profiles.for_size(machine_size) != plan.profile or claims.receiver_id != client.receiver_id
                    or client.receipt_key.public_bytes_raw() != trust.receiver_key.public_bytes_raw()
                    or claims.cluster_connection_sha256 != connection_sha256(self.connection)
                    or claims.receiver_connection_sha256 != connection_sha256(client.connection)):
                raise RunnerConflict('Ready installation does not match the configured cluster and recipient.')
            preparation_started_at = int(time.time())
            with KubernetesTransport(plan, self.connection, self.token_provider, lambda *_: False) as transport:
                inspect_prerequisites(transport, plan, resources, claims.runtime_class)
            challenge, started_at = secrets.token_hex(32), int(time.time())
            observation = client.observe(delivery, challenge, started_at=started_at)
            verify_input_observation(delivery, observation, trust.receiver_key, challenge=challenge,
                                     started_at=started_at, now=int(time.time()))
            expected_delivery = delivery

            def settle(cursor, row, persisted, acknowledged):
                authorize(cursor, row, persisted, acknowledged)
                if ((persisted, row['revision'], acknowledged, row['installation_id']) != snapshot
                        or delivery != expected_delivery):
                    raise RunnerConflict('Preparing authority changed during Ready observation.')
                evidence = ReadyEvidence(plan_sha256=plan.fingerprint(), owner_epoch=row['owner_epoch'],
                    recovery_epoch=row['recovery_epoch'], resources=resources, installation=approval,
                    input_observation=observation, prepared_revision=revision,
                    preparation_started_at=preparation_started_at,
                    expires_at=min(plan.deadline_at, row['lease_until'], claims.expires_at,
                                   preparation_started_at + claims.observation_max_age_seconds))
                record_verified_ready(journal, cursor, row, persisted, acknowledged, evidence, trust)

            self._snapshot(settle)
            return Inspection('READY', 'PREPARATION_VERIFIED')

        return prepared._with_verified_bytes(inspect)

    def provision_next(self):
        """One concrete create at most; never automatically retry a failure."""
        plan, _, resources, _ = self._snapshot()
        if len(resources) == len(self.KINDS):
            return None
        kind = self.KINDS[len(resources)]
        namespace = resources[0] if resources else None
        return submit_cluster_create(self.authority, self.connection, self.token_provider, kind, namespace,
                                     pending=ProvisionReceiptPending)
