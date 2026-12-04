"""Inactive host-only one-resource Provision coordinator; never creates a Job.

No registration, default credentials, loop, retry, readiness or workflow dispatch.
Server-side admission/fencing remains mandatory before any production use.
"""
import json

from governance.sandbox_manifests import build_sandbox_bundle
from storage.runner_cluster_dispatch import PostgresClusterCreateAuthority
from storage.runner_cluster_receipts import PostgresClusterCreateReceipts
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_effects import PostgresRunnerEffects
from storage.runner_postgres_operations import PostgresRunnerOperations
from .kubernetes_protocol import ClusterConnection, ClusterTransportError
from .kubernetes_transport import KubernetesTransport
from .models import OwnedResource, RunnerPlan, validate_plan


class ProvisionReceiptPending(RuntimeError):
    """Private reconciliation evidence; no retry or success implied."""
    def __init__(self, kind, request_sha256, resource=None):
        super().__init__('PROVISION_RECEIPT_PENDING')
        self.kind, self.request_sha256, self.resource = kind, request_sha256, resource


class PostgresClusterProvisioner:
    """Provision one next prerequisite, using concrete TLS and PostgreSQL only.

    Explicit host inputs are not an API or deployment activation switch.
    Successful return is an OwnedResource, not a readiness/lifecycle receipt.
    None means all four prerequisite create receipts were already acknowledged.
    """
    KINDS = ('Namespace', 'ServiceAccount', 'NetworkPolicy', 'ResourceQuota')

    def __init__(self, authority, connection, token_provider):
        if not isinstance(authority, PostgresClusterCreateAuthority) or not callable(token_provider):
            raise RunnerConflict('Explicit bound authority and cluster credentials required.')
        self.authority = authority
        self.connection = ClusterConnection.model_validate(connection.model_dump())
        self.token_provider = token_provider
        self.receipts = PostgresClusterCreateReceipts(authority)

    def _next(self):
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
            j.check_owner(cursor, row, installation, a.owner_token, a.owner_epoch)
            return (self.KINDS[len(resources)] if len(resources) < 4 else None,
                    resources[0] if resources else None)

    def provision_next(self):
        """One concrete create at most; never automatically retry a failure."""
        kind, namespace = self._next()
        if kind is None:
            return None
        committed_request = None
        resource = None

        def authorize(plan_sha256, action, actual_kind, request_sha256, namespace_uid):
            nonlocal committed_request
            if action != 'create' or actual_kind != kind or kind not in self.KINDS:
                return False
            permitted = self.authority(plan_sha256, action, actual_kind, request_sha256, namespace_uid)
            if permitted is True:
                committed_request = request_sha256
            return permitted

        try:
            with KubernetesTransport(self.authority.plan, self.connection, self.token_provider, authorize) as transport:
                resource = transport.create(kind, namespace_receipt=namespace)
        except ClusterTransportError as error:
            if committed_request is not None:
                try:
                    self.receipts.fail(committed_request, kind, error)
                except Exception:
                    raise ProvisionReceiptPending(kind, committed_request, error.resource) from None
            # A failed/ambiguous authorization commit may also have retained an
            # intent, even when this callback never returned True. Never retry.
            raise
        except BaseException as error:
            if committed_request is not None:
                try:
                    self.receipts.fail(committed_request, kind,
                        ClusterTransportError('PROVISION_TRANSPORT_INTERRUPTED', 'UNKNOWN', resource=resource))
                except Exception:
                    raise ProvisionReceiptPending(kind, committed_request, resource) from None
            if not isinstance(error, Exception):
                raise
            raise ClusterTransportError('PROVISION_TRANSPORT_INTERRUPTED', 'UNKNOWN') from None
        if committed_request is None:
            raise RunnerConflict('Transport returned without durable dispatch permission.')
        try:
            self.receipts.acknowledge(committed_request, resource)
        except Exception:
            raise ProvisionReceiptPending(kind, committed_request, resource) from None
        return resource
