"""Inactive trusted input assembly with exact plan checksum and live lineage."""
import json

from runner.input_payload import InputPayloadConflict, encode_input_payload, source_key, verify_input_payload
from .artifact_base import planned_base
from .runner_postgres import RunnerConflict


class PostgresArtifactInputAssembler:
    """Explicit input broker only; no endpoint, file restore, upload or Ready claim.

    The closed first envelope supports one exact base parent plus explicit source
    byte parts. Other parent sets reject rather than omit consumed inputs.
    """
    def __init__(self, artifacts):
        if artifacts.access is None:
            raise PermissionError('Transactional input/source authority required.')
        self.artifacts = artifacts

    def assemble(self, org, attempt, token, epoch, *, sources):
        # Copy caller-owned bytes/metadata through a pure canonical renderer below;
        # no model or client may choose this trusted broker's input inventory.
        a = self.artifacts
        base = a.read_base(org, attempt, token, epoch)
        with a.journal.transaction(org) as cursor:
            row, plan = a._owner(cursor, org, attempt, token, epoch, 'read')
            body = encode_input_payload(plan, row['installation_id'], sources, base)
            try:
                inventory = verify_input_payload(plan, row['installation_id'], body)
            except InputPayloadConflict as error:
                raise RunnerConflict(str(error)) from None
            self._verify_inventory(cursor, row, plan, inventory)
            a.journal.check_owner(cursor, row,
                a.journal.installation(cursor, org, row['installation_id']), token, epoch)
            return body

    def _bound_inputs(self, cursor, row, plan):
        """Recheck bound parents and sources on the caller's locked authority."""
        a = self.artifacts
        if a.authorize(cursor, dict(row), 'read') is not True:
            raise PermissionError('Current artifact policy denied.')
        org = row['organization_id']
        cursor.execute('SELECT inputs_json FROM agent_artifact_inputs WHERE '
                       'organization_id=%s AND attempt_id=%s', (org, row['attempt_id']))
        record = cursor.fetchone()
        if record is None:
            raise RunnerConflict('Complete input inventory must be bound before assembly.')
        inputs = json.loads(record['inputs_json'])
        base = planned_base(a, cursor, row, plan)
        parents = []
        inherited = set()
        if base is not None:
            snapshot, manifest = base
            parents.append(snapshot)
            access = a._check_access(cursor, row, plan, manifest, snapshot)
            inherited = {source_key(item) for item in access['sources']}
        if inputs['input_sha256'] != plan.input_sha256 or inputs['parents'] != parents:
            raise RunnerConflict('Bound input parent set does not match assembled base.')
        input_manifest = dict(organization_id=org, installation_id=row['installation_id'],
            initiator_id=plan.initiator_id, retention_until=plan.deadline_at, access=inputs['access'])
        a._check_access(cursor, row, plan, input_manifest)
        return base, inherited, {source_key(item) for item in inputs['access']['sources']}

    def _verify_inventory(self, cursor, row, plan, inventory):
        """Use the caller's locked attempt and current policy transaction."""
        base, inherited, bound = self._bound_inputs(cursor, row, plan)
        if base is not None:
            snapshot, manifest = base
            if (inventory.base_snapshot_id, inventory.base_sha256, inventory.base_size) != (
                    snapshot, manifest['sha256'], manifest['size']):
                raise RunnerConflict('Read-back base does not match the exact promoted artifact.')
        if set(inventory.source_keys) | inherited != bound:
            raise RunnerConflict('Assembled source inventory is incomplete or widened.')
