"""Inactive trusted input assembly with exact plan checksum and live lineage."""
import hashlib
import json
import secrets

from runner.input_payload import encode_input_payload, source_key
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
            cursor.execute('SELECT inputs_json FROM agent_artifact_inputs WHERE '
                           'organization_id=%s AND attempt_id=%s', (org, attempt))
            record = cursor.fetchone()
            if record is None:
                raise RunnerConflict('Complete input inventory must be bound before assembly.')
            inputs = json.loads(record['inputs_json'])
            parents = [base['snapshot_id']] if base is not None else []
            if inputs['input_sha256'] != plan.input_sha256 or inputs['parents'] != parents:
                raise RunnerConflict('Bound input parent set does not match assembled base.')
            body = encode_input_payload(plan, row['installation_id'], sources, base)
            if not secrets.compare_digest(hashlib.sha256(body).hexdigest(), plan.input_sha256):
                raise RunnerConflict('Assembled input checksum does not match immutable plan.')
            # Compare the canonical copied inventory, not mutable caller objects.
            copied = json.loads(body)
            supplied = {source_key(part['source']) for part in copied['sources']}
            inherited = {source_key(item) for item in
                         (base['manifest'].get('access', {}).get('sources', []) if base else [])}
            bound = {source_key(item) for item in inputs['access']['sources']}
            if supplied | inherited != bound:
                raise RunnerConflict('Assembled source inventory is incomplete or widened.')
            input_manifest = dict(organization_id=org, installation_id=row['installation_id'],
                initiator_id=plan.initiator_id, retention_until=plan.deadline_at, access=inputs['access'])
            a._check_access(cursor, row, plan, input_manifest)
            if base is not None:
                a._check_access(cursor, row, plan, base['manifest'], base['snapshot_id'])
            a.journal.check_owner(cursor, row,
                a.journal.installation(cursor, org, row['installation_id']), token, epoch)
            return body
