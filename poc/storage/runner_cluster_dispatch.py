"""Inactive create-dispatch authority backed by the existing effect journal.

No connection discovery, HTTP calls, success settlement or lifecycle transitions.
The callback's transaction commits before transport dispatch; server-side fencing
is still mandatory because locks do not span the eventual Kubernetes operation.
"""
import json
import re

from governance.sandbox_manifests import build_sandbox_bundle
from runner.models import OwnedResource, RunnerPlan, validate_plan
from .runner_postgres import RunnerConflict
from .runner_postgres_operations import PostgresRunnerOperations
from .runner_ready import require_current_ready


class PostgresClusterCreateAuthority:
    """Host-only KubernetesTransport authorization callback.

    current_policy(cursor, plan) must read current trusted authority and return
    exactly True, without committing, external I/O or changing transaction scope.
    It must cover current principal/agent/resource/budget and approved cluster
    profile gates; ownership alone is never authority. No permissive default.
    """
    ORDER = ('Namespace', 'ServiceAccount', 'NetworkPolicy', 'ResourceQuota', 'Job')

    def __init__(self, journal, plan, owner_token, owner_epoch, operation_token, current_policy, *, ready_trust=None):
        self.plan = validate_plan(plan)
        self._plan_sha256 = self.plan.fingerprint()
        for token in (owner_token, operation_token):
            if not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token):
                raise RunnerConflict('Exact private ownership and operation tokens required.')
        if type(owner_epoch) is not int or owner_epoch < 1 or not callable(current_policy):
            raise RunnerConflict('Current ownership epoch and policy reader required.')
        self.journal, self.owner_token, self.owner_epoch = journal, owner_token, owner_epoch
        self.operation_token, self.current_policy = operation_token, current_policy
        self.ready_trust = ready_trust

    def __call__(self, plan_sha256, action, kind, request_sha256, namespace_uid, *, cluster_connection_sha256=None):
        if (action != 'create' or kind not in self.ORDER or
                not isinstance(request_sha256, str) or
                not re.fullmatch('[0-9a-f]{64}', request_sha256)):
            raise RunnerConflict('Only exact create-dispatch requests are implemented.')
        plan = validate_plan(self.plan)
        if plan_sha256 != self._plan_sha256 or plan.fingerprint() != self._plan_sha256:
            raise RunnerConflict('Dispatch plan mismatch.')
        org, attempt = plan.attempt.organization_id, plan.attempt.attempt_id
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            j.check_owner(cursor, row, installation, self.owner_token, self.owner_epoch)
            PostgresRunnerOperations._matches(row, self.operation_token)
            stored = RunnerPlan.model_validate_json(row['plan_json'])
            if stored.fingerprint() != plan_sha256 or row['plan_sha256'] != plan_sha256:
                raise RunnerConflict('Stored immutable plan mismatch.')
            expected_operation = 'Start' if kind == 'Job' else 'Provision'
            expected_state = 'Ready' if kind == 'Job' else 'Preparing'
            if row['operation'] != expected_operation or row['state'] != expected_state:
                raise RunnerConflict('Create is outside the active lifecycle operation.')
            manifests = {item['kind']: item for item in build_sandbox_bundle(plan.profile, plan.attempt)}
            receipts = [OwnedResource.model_validate(item) for item in json.loads(row['resources_json'])]
            index = self.ORDER.index(kind)
            if tuple(item.kind for item in receipts) != self.ORDER[:index]:
                raise RunnerConflict('Missing prerequisites, duplicate create or unordered receipts.')
            if any(item.name != manifests[item.kind]['metadata']['name'] for item in receipts):
                raise RunnerConflict('Stored resource identity is outside the plan.')
            expected_uid = receipts[0].uid if receipts else None
            if namespace_uid != expected_uid:
                raise RunnerConflict('Namespace UID does not match durable ownership.')
            if self.current_policy(cursor, stored) is not True:
                raise RunnerConflict('Current create policy denied.')
            if kind == 'Job':
                evidence = require_current_ready(j, cursor, row, stored, receipts, self.ready_trust)
                if cluster_connection_sha256 != evidence.installation.claims.cluster_connection_sha256:
                    raise RunnerConflict('Job dispatch must use the approved cluster authority and CA.')
            # Recheck after policy evaluation; preparation cannot extend the lease.
            j.check_owner(cursor, row, installation, self.owner_token, self.owner_epoch)
            if not stored.requested_at <= j.now(cursor) < stored.deadline_at:
                raise RunnerConflict('Plan is outside its absolute lifetime.')
            cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s '
                "AND attempt_id=%s AND state IN ('IN_FLIGHT','UNKNOWN') LIMIT 1", (org, attempt))
            if cursor.fetchone():
                raise RunnerConflict('Unresolved effect prohibits another cluster dispatch.')
            effect_id = self.effect_id(attempt, kind)
            cursor.execute('INSERT INTO sandbox_runner_effects '
                '(organization_id,execution_id,effect_id,attempt_id,request_sha256,'
                'owner_epoch,recovery_epoch,state,updated_at) '
                "VALUES (%s,%s,%s,%s,%s,%s,%s,'IN_FLIGHT',%s) ON CONFLICT DO NOTHING",
                (org, row['execution_id'], effect_id, attempt, request_sha256,
                 self.owner_epoch, row['recovery_epoch'], j.now(cursor)))
            if cursor.rowcount != 1:
                raise RunnerConflict('Cluster create already has a dispatch intent; no replay.')
            j.history(cursor, row, 'CLUSTER_CREATE_DISPATCH_STARTED', effect_id)
        # Commit must have completed before the HTTP layer receives permission.
        return True

    @staticmethod
    def effect_id(attempt_id, kind):
        return 'cluster-create:' + attempt_id + ':' + kind
