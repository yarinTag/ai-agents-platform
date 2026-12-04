"""Atomic host-only create UID/effect receipts; no lifecycle success or dispatch."""
import json
import re
import secrets

from runner.models import OwnedResource, RunnerPlan, validate_plan
from runner.kubernetes_protocol import ClusterTransportError
from .runner_cluster_dispatch import PostgresClusterCreateAuthority
from .runner_postgres import RunnerConflict
from .runner_postgres_effects import PostgresRunnerEffects
from .runner_postgres_operations import PostgresRunnerOperations


class PostgresClusterCreateReceipts:
    """Trusted transport results only; never expose as user-supplied receipts.

    Valid late evidence can settle a create effect after revocation or UNKNOWN,
    but cannot clear attempt revocation, reset a claim or advance its lifecycle.
    """
    def __init__(self, authority):
        if not isinstance(authority, PostgresClusterCreateAuthority):
            raise RunnerConflict('Bound cluster-create authority required.')
        self.plan = validate_plan(authority.plan)
        self.plan_sha256 = authority._plan_sha256
        self.journal = authority.journal
        self.owner_token, self.owner_epoch = authority.owner_token, authority.owner_epoch
        self.operation_token = authority.operation_token

    def _locked_dispatch(self, cursor, kind, request_sha256):
        plan = validate_plan(self.plan)
        if plan.fingerprint() != self.plan_sha256:
            raise RunnerConflict('Bound receipt plan changed.')
        org, attempt = plan.attempt.organization_id, plan.attempt.attempt_id
        row, _ = self.journal.locked_attempt(cursor, org, attempt)
        PostgresRunnerOperations._matches(row, self.operation_token, late=True)
        stored = RunnerPlan.model_validate_json(row['plan_json'])
        if stored.fingerprint() != self.plan_sha256 or row['plan_sha256'] != self.plan_sha256:
            raise RunnerConflict('Stored receipt plan mismatch.')
        effect_id = PostgresClusterCreateAuthority.effect_id(attempt, kind)
        effect = PostgresRunnerEffects.effect(cursor, org, row['execution_id'], effect_id)
        if (effect['attempt_id'] != attempt or effect['request_sha256'] != request_sha256 or
                effect['owner_epoch'] != self.owner_epoch or row['owner_epoch'] != self.owner_epoch or
                effect['recovery_epoch'] != row['recovery_epoch'] or
                not secrets.compare_digest(row['claim_token'] or '', self.owner_token)):
            raise RunnerConflict('Create receipt does not match original dispatch authority.')
        return row, effect

    def acknowledge(self, request_sha256, resource):
        """Commit a transport-validated create UID and SUCCEEDED effect together.

        Metadata-drift error.resource must use fail(), retaining UNKNOWN instead.
        """
        if (not isinstance(resource, OwnedResource) or not isinstance(request_sha256, str)
                or not re.fullmatch('[0-9a-f]{64}', request_sha256)):
            raise RunnerConflict('Exact create request digest and validated UID required.')
        resource = OwnedResource.model_validate(resource.model_dump())
        org, attempt = self.plan.attempt.organization_id, self.plan.attempt.attempt_id
        effect_id = PostgresClusterCreateAuthority.effect_id(attempt, resource.kind)
        encoded = json.dumps({'kind': 'kubernetes-create', 'resource': resource.model_dump()},
                             sort_keys=True, separators=(',', ':'))
        j = self.journal
        with j.transaction(org) as cursor:
            row, effect = self._locked_dispatch(cursor, resource.kind, request_sha256)
            if effect['state'] == 'SUCCEEDED':
                if effect['receipt_json'] != encoded:
                    raise RunnerConflict('Successful create receipt is immutable.')
                # Reuse exact UID validation; idempotence cannot hide missing provenance.
                receipts = json.loads(row['resources_json'])
                if resource.model_dump() not in receipts:
                    raise RunnerConflict('Successful effect lacks its atomic resource receipt.')
                return dict(effect)
            if effect['state'] not in {'IN_FLIGHT', 'UNKNOWN'}:
                raise RunnerConflict('Only an unsettled dispatched create can acknowledge a UID.')
            updated = PostgresRunnerOperations(j)._record_resource(
                cursor, row, self.operation_token, resource)
            cursor.execute("UPDATE sandbox_runner_effects SET state='SUCCEEDED',receipt_json=%s,"
                'revision=revision+1,updated_at=%s WHERE organization_id=%s AND execution_id=%s '
                'AND effect_id=%s RETURNING *',
                (encoded, j.now(cursor), org, row['execution_id'], effect_id))
            result = dict(cursor.fetchone())
            j.history(cursor, updated, 'CLUSTER_CREATE_ACKNOWLEDGED', effect_id)
            return result

    def fail(self, request_sha256, kind, error):
        """Atomically fence a committed dispatch and retain optional late UID.

        NOT_DISPATCHED is deliberately UNKNOWN once durable permission committed:
        there is no safe automatic replay of that intent. No provider body stored.
        """
        if (not isinstance(request_sha256, str) or not re.fullmatch('[0-9a-f]{64}', request_sha256)
                or kind not in PostgresClusterCreateAuthority.ORDER
                or not isinstance(error, ClusterTransportError)
                or not isinstance(error.outcome, str)
                or error.outcome not in {'REJECTED', 'UNKNOWN', 'NOT_DISPATCHED'}
                or not isinstance(error.code, str) or not re.fullmatch('[A-Z0-9_]{1,80}', error.code)):
            raise RunnerConflict('Bound create-dispatch transport failure required.')
        resource = error.resource
        if resource is not None:
            if not isinstance(resource, OwnedResource) or resource.kind != kind or error.outcome != 'UNKNOWN':
                raise RunnerConflict('Late UID requires a matching ambiguous create.')
            resource = OwnedResource.model_validate(resource.model_dump())
        state = 'FAILED' if error.outcome == 'REJECTED' else 'UNKNOWN'
        encoded = (json.dumps({'kind': 'kubernetes-create-rejected', 'resource_kind': kind,
                              'code': error.code}, sort_keys=True, separators=(',', ':'))
                   if state == 'FAILED' else None)
        org, attempt = self.plan.attempt.organization_id, self.plan.attempt.attempt_id
        effect_id = PostgresClusterCreateAuthority.effect_id(attempt, kind)
        j = self.journal
        with j.transaction(org) as cursor:
            row, effect = self._locked_dispatch(cursor, kind, request_sha256)
            if effect['state'] in {'SUCCEEDED', 'FAILED'}:
                if (effect['state'] == 'FAILED' and state == 'FAILED' and effect['receipt_json'] == encoded
                        and row['revoked'] and row['operation_state'] == 'UNKNOWN'):
                    return dict(effect)
                raise RunnerConflict('Terminal create receipt is immutable.')
            if effect['state'] not in {'IN_FLIGHT', 'UNKNOWN'}:
                raise RunnerConflict('Undispatched create cannot have a transport failure.')
            if state == 'FAILED' and any(item['kind'] == kind for item in json.loads(row['resources_json'])):
                raise RunnerConflict('Acknowledged create UID contradicts a definite rejection.')
            if resource is not None:
                row = PostgresRunnerOperations(j)._record_resource(cursor, row, self.operation_token, resource)
            if (effect['state'] == state and effect['receipt_json'] == encoded
                    and row['revoked'] and row['operation_state'] == 'UNKNOWN'):
                return dict(effect)
            cursor.execute('UPDATE sandbox_runner_effects SET state=%s,receipt_json=%s,'
                'revision=revision+1,updated_at=%s WHERE organization_id=%s AND execution_id=%s '
                'AND effect_id=%s RETURNING *',
                (state, encoded, j.now(cursor), org, row['execution_id'], effect_id))
            result = dict(cursor.fetchone())
            cursor.execute("UPDATE sandbox_runner_attempts SET revoked=TRUE,operation_state='UNKNOWN',"
                "state=%s,reason=%s,revision=revision+1,updated_at=%s "
                'WHERE organization_id=%s AND attempt_id=%s RETURNING *',
                (row['state'] if row['state'] in {'Stopping', 'Released'} else 'CleanupFailed',
                 'CLUSTER_CREATE_' + state, j.now(cursor), org, attempt))
            j.history(cursor, dict(cursor.fetchone()), 'CLUSTER_CREATE_' + state, effect_id)
            return result
