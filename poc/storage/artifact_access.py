"""Inactive trusted-input lineage, current source authorization and quarantine.

Only admission/input brokers may bind inputs. No model/HTTP tool exposes this
service. The caller must record every consumed input before producing output.
"""
import hashlib
import json
import re

from runner.models import RunnerPlan
from .runner_postgres import RunnerConflict


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def load_manifest(cursor, org, snapshot):
    cursor.execute('SELECT * FROM agent_artifact_manifests '
                   'WHERE organization_id=%s AND snapshot_id=%s', (org, snapshot))
    row = cursor.fetchone()
    if row is None:
        raise PermissionError('Artifact unavailable.')
    body = row['manifest_json']
    if hashlib.sha256(body.encode()).hexdigest() != snapshot or row['manifest_sha256'] != snapshot:
        raise RunnerConflict('Manifest integrity mismatch.')
    return json.loads(body)


def private_access(initiator):
    return dict(schema_version=1, audience=[initiator], sources=[], ancestors=[])


def check_quarantine(cursor, org, installation, snapshot, access):
    # Installation SHARE held by the caller serializes against quarantine UPDATE.
    snapshots = sorted(set(access['ancestors'] + ([snapshot] if snapshot else [])))
    cursor.execute('SELECT 1 FROM agent_artifact_quarantine WHERE organization_id=%s '
                   'AND installation_id=%s AND snapshot_id=ANY(%s) LIMIT 1',
                   (org, installation, snapshots))
    if cursor.fetchone():
        raise PermissionError('Artifact unavailable.')
    # Flattened ancestry remains a live dependency, not a way to extend source
    # retention or keep using metadata whose origin was removed/corrupted.
    cursor.execute('SELECT snapshot_id,manifest_json,manifest_sha256 '
                   'FROM agent_artifact_manifests WHERE organization_id=%s '
                   'AND snapshot_id=ANY(%s)', (org, access['ancestors']))
    ancestors = cursor.fetchall()
    if len(ancestors) != len(access['ancestors']):
        raise PermissionError('Artifact unavailable.')
    cursor.execute('SELECT floor(extract(epoch FROM clock_timestamp()))::bigint AS now')
    now = cursor.fetchone()['now']
    for ancestor in ancestors:
        body = ancestor['manifest_json']
        digest = hashlib.sha256(body.encode()).hexdigest()
        if digest != ancestor['snapshot_id'] or digest != ancestor['manifest_sha256']:
            raise PermissionError('Artifact unavailable.')
        manifest = json.loads(body)
        if (manifest['organization_id'] != org or manifest['installation_id'] != installation or
                manifest['retention_until'] <= now):
            raise PermissionError('Artifact unavailable.')


class PostgresArtifactAccess:
    """Callbacks must lock current PostgreSQL policy until transaction exit.

    source_authorize(cursor, attempt_row, source) checks the current initiator's
    exact resource/version/classification/intended-use access. manage_authorize
    (cursor, actor_id, organization_id, action) gates explicit sharing/quarantine.
    Neither callback may use cached/SQLite authority. Exactly True is required.
    """
    def __init__(self, journal, source_authorize, manage_authorize):
        if not callable(source_authorize) or not callable(manage_authorize):
            raise TypeError('Transactional source and management validators required.')
        self.journal = journal
        self.source_authorize = source_authorize
        self.manage_authorize = manage_authorize

    @staticmethod
    def _identities(values):
        if (not isinstance(values, list) or not 1 <= len(values) <= 64 or
                any(not isinstance(x, str) or not re.fullmatch(
                    r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}', x) for x in values) or
                len(set(values)) != len(values)):
            raise RunnerConflict('Bounded exact audience identities required.')
        return sorted(values)

    @staticmethod
    def _sources(values):
        keys = {'resource_id', 'version', 'classification', 'intended_use'}
        if not isinstance(values, list) or len(values) > 4160:
            raise RunnerConflict('Bounded source descriptors required.')
        for item in values:
            if (not isinstance(item, dict) or set(item) != keys or
                    any(not isinstance(x, str) or not x or len(x) > 200 or
                        x != x.strip() or any(ord(c) < 32 for c in x) for x in item.values())):
                raise RunnerConflict('Exact source identity and use required.')
        unique = sorted({canonical(x) for x in values})
        if len(unique) > 64:
            raise RunnerConflict('Artifact source limit exceeded.')
        return [json.loads(x) for x in unique]

    def check(self, cursor, row, plan, manifest, snapshot=None):
        access = manifest.get('access')
        if access is None:
            access = private_access(manifest['initiator_id'])
        if (manifest['organization_id'] != row['organization_id'] or
                manifest['installation_id'] != row['installation_id'] or
                plan.initiator_id not in access['audience'] or
                manifest['retention_until'] <= self.journal.now(cursor)):
            raise PermissionError('Artifact unavailable.')
        check_quarantine(cursor, row['organization_id'], row['installation_id'], snapshot, access)
        for source in access['sources']:
            if self.source_authorize(cursor, dict(row), source) is not True:
                raise PermissionError('Artifact unavailable.')
        return access

    def bind_inputs(self, org, attempt, token, epoch, *, sources, parents, audience=None):
        """Immutable input receipt, bound before any output manifest is committed.

        Audience defaults to the initiator. Wider sharing needs explicit current
        management authority, and cannot exceed any parent's existing audience.
        """
        if not isinstance(sources, list) or len(sources) > 64:
            raise RunnerConflict('Bounded source descriptors required.')
        sources = self._sources(sources)
        if (not isinstance(parents, list) or len(parents) > 64 or
                any(not isinstance(x, str) or not re.fullmatch('[0-9a-f]{64}', x) for x in parents) or
                len(set(parents)) != len(parents)):
            raise RunnerConflict('Bounded exact parent snapshot identities required.')
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            j.check_owner(cursor, row, installation, token, epoch)
            if row['state'] in {'Stopping', 'Released', 'CleanupFailed'} or row['operation_state'] == 'UNKNOWN':
                raise RunnerConflict('Attempt cannot bind artifact inputs.')
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            allowed = self._identities([plan.initiator_id] if audience is None else audience)
            if plan.initiator_id not in allowed:
                raise PermissionError('Input audience must include the initiator.')
            if allowed != [plan.initiator_id] and self.manage_authorize(
                    cursor, plan.initiator_id, org, 'share_artifact') is not True:
                raise PermissionError('Explicit artifact sharing denied.')
            ancestors = set(parents)
            for parent in sorted(parents):
                manifest = load_manifest(cursor, org, parent)
                parent_access = self.check(cursor, row, plan, manifest, parent)
                cursor.execute('SELECT 1 FROM agent_artifact_promotions '
                               'WHERE organization_id=%s AND snapshot_id=%s', (org, parent))
                if not cursor.fetchone() or not set(allowed) <= set(parent_access['audience']):
                    raise PermissionError('Artifact unavailable.')
                ancestors.update(parent_access['ancestors'])
                sources.extend(parent_access['sources'])
            sources = self._sources(sources)
            if len(ancestors) > 256:
                raise RunnerConflict('Artifact lineage limit exceeded.')
            access = dict(schema_version=1, audience=allowed, sources=sources,
                          ancestors=sorted(ancestors))
            self.check(cursor, row, plan, dict(organization_id=org,
                installation_id=row['installation_id'], initiator_id=plan.initiator_id,
                retention_until=plan.deadline_at, access=access))
            body = canonical(dict(input_sha256=plan.input_sha256,
                                  parents=sorted(parents), access=access))
            cursor.execute('SELECT inputs_json FROM agent_artifact_inputs WHERE '
                           'organization_id=%s AND attempt_id=%s', (org, attempt))
            existing = cursor.fetchone()
            if existing:
                if existing['inputs_json'] != body:
                    raise RunnerConflict('Attempt inputs are immutable.')
                return
            cursor.execute('SELECT 1 FROM agent_artifact_manifests '
                           'WHERE organization_id=%s AND attempt_id=%s LIMIT 1', (org, attempt))
            if cursor.fetchone():
                raise RunnerConflict('Inputs must be bound before output commit.')
            j.check_owner(cursor, row, installation, token, epoch)
            cursor.execute('INSERT INTO agent_artifact_inputs '
                '(organization_id,attempt_id,inputs_json) VALUES (%s,%s,%s)', (org, attempt, body))
            j.history(cursor, row, 'ARTIFACT_INPUTS_BOUND')

    def for_commit(self, cursor, row, plan):
        cursor.execute('SELECT inputs_json FROM agent_artifact_inputs '
                       'WHERE organization_id=%s AND attempt_id=%s',
                       (row['organization_id'], row['attempt_id']))
        record = cursor.fetchone()
        if record is None:
            return private_access(plan.initiator_id)
        inputs = json.loads(record['inputs_json'])
        if inputs['input_sha256'] != plan.input_sha256:
            raise RunnerConflict('Input receipt does not match plan.')
        return inputs['access']

    def quarantine(self, org, installation, snapshot, actor_id, *, reason):
        """Sticky metadata-only block. Never rewrites heads or restores config."""
        if not isinstance(reason, str) or not re.fullmatch('[A-Z][A-Z0-9_]{0,63}', reason):
            raise RunnerConflict('Categorical quarantine reason required.')
        j = self.journal
        with j.transaction(org) as cursor:
            j.installation(cursor, org, installation, exclusive=True)
            if self.manage_authorize(cursor, actor_id, org, 'quarantine_artifact') is not True:
                raise PermissionError('Artifact management denied.')
            manifest = load_manifest(cursor, org, snapshot)
            if manifest['installation_id'] != installation:
                raise PermissionError('Artifact unavailable.')
            cursor.execute('INSERT INTO agent_artifact_quarantine '
                '(organization_id,installation_id,snapshot_id,actor_id,reason,created_at) '
                'VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                (org, installation, snapshot, actor_id, reason, j.now(cursor)))
            if cursor.rowcount:
                row, _ = j.locked_attempt(cursor, org, manifest['attempt_id'])
                j.history(cursor, row, 'ARTIFACT_QUARANTINED', snapshot)
