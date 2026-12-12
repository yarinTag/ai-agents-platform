"""Inactive exact planned-base input reads; opaque bytes, never filesystem restore."""
import json

from .runner_postgres import RunnerConflict


def planned_base(artifacts, cursor, row, plan):
    """Load the exact promoted base metadata on the owning attempt cursor."""
    if plan.base_version == 0:
        return None
    org = row['organization_id']
    scope = (org, plan.environment_id, plan.domain_id)
    cursor.execute('SELECT * FROM agent_environment_heads WHERE organization_id=%s '
                   'AND environment_id=%s AND domain_id=%s FOR SHARE', scope)
    head = cursor.fetchone()
    if (head is None or head['version'] < plan.base_version or
            (head['installation_id'], head['agent_id']) != (row['installation_id'], plan.agent_id)):
        raise RunnerConflict('Planned environment base is unavailable.')
    cursor.execute('SELECT * FROM agent_artifact_promotions WHERE organization_id=%s '
                   'AND environment_id=%s AND domain_id=%s AND version=%s',
                   (*scope, plan.base_version))
    promotion = cursor.fetchone()
    if promotion is None:
        raise RunnerConflict('Planned base lacks its exact promotion receipt.')
    snapshot = promotion['snapshot_id']
    manifest = artifacts._manifest(cursor, org, snapshot)
    if ((manifest['organization_id'], manifest['installation_id'], manifest['agent_id'],
         manifest['environment_id'], manifest['domain_id'], manifest['base_version'] + 1,
         manifest['owner_epoch'], manifest['recovery_epoch']) !=
            (org, row['installation_id'], plan.agent_id, plan.environment_id, plan.domain_id,
             plan.base_version, promotion['owner_epoch'], promotion['recovery_epoch']) or
            manifest['state_type'] != 'opaque-data' or manifest['trust_level'] != 'untrusted'):
        raise RunnerConflict('Planned base provenance or state type mismatch.')
    return snapshot, manifest


def read_base(artifacts, org, attempt, token, epoch):
    """Trusted input broker only. An immutable bound parent receipt is mandatory.

    read_current remains a head-inspection operation; execution input must use
    this exact-version path. No head fallback, config loading or path restoration.
    """
    if artifacts.access is None:
        raise PermissionError('Transactional input/source authority required.')
    j = artifacts.journal
    with j.transaction(org) as cursor:
        row, plan = artifacts._owner(cursor, org, attempt, token, epoch, 'read')
        base = planned_base(artifacts, cursor, row, plan)
        if base is None:
            return None
        snapshot, manifest = base
        cursor.execute('SELECT inputs_json FROM agent_artifact_inputs WHERE '
                       'organization_id=%s AND attempt_id=%s', (org, attempt))
        receipt = cursor.fetchone()
        inputs = json.loads(receipt['inputs_json']) if receipt else None
        if (not inputs or inputs['input_sha256'] != plan.input_sha256 or snapshot not in inputs['parents']):
            raise RunnerConflict('Planned base must be bound before input consumption.')
        artifacts._check_access(cursor, row, plan, manifest, snapshot)
        # Validate inherited sources/quarantine captured for the entire input set,
        # including any additional parent, not just the selected base snapshot.
        input_manifest = dict(organization_id=org, installation_id=row['installation_id'],
            initiator_id=plan.initiator_id, retention_until=plan.deadline_at, access=inputs['access'])
        artifacts._check_access(cursor, row, plan, input_manifest)
        content = artifacts.blobs.read(org, manifest['sha256'], manifest['size'])
        j.check_owner(cursor, row, j.installation(cursor, org, row['installation_id']), token, epoch)
        artifacts._check_access(cursor, row, plan, manifest, snapshot)
        artifacts._check_access(cursor, row, plan, input_manifest)
        return dict(version=plan.base_version, snapshot_id=snapshot, manifest=manifest, content=content)
