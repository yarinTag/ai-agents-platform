"""Inactive artifact persistence with current authority and fenced promotion."""
import hashlib
import json
from pathlib import Path

from runner.models import RunnerPlan
from .artifact_access import canonical, check_quarantine, load_manifest, private_access
from .runner_postgres import RunnerConflict


def initialize(connection):
    with connection.cursor() as cursor:
        cursor.execute(Path(__file__).with_name('artifact_postgres_schema.sql').read_text())


class PostgresArtifacts:
    """Trusted service only. Validator must lock current policy on this cursor.

    authorize(cursor, attempt_record, action) must return exactly True and hold
    policy locks through transaction exit. It must not consult SQLite or cached
    authority. Blobs are opaque data, never executable configuration or a restore.
    """
    def __init__(self, journal, blobs, authorize, *, access=None):
        if not callable(authorize):
            raise TypeError('Current transactional policy validator required.')
        self.journal, self.blobs, self.authorize = journal, blobs, authorize
        if access is not None and access.journal is not journal:
            raise ValueError('Artifact access must use the same authority journal.')
        self.access = access

    def _check_access(self, cursor, row, plan, manifest, snapshot=None):
        if self.access is not None:
            return self.access.check(cursor, row, plan, manifest, snapshot)
        access = manifest.get('access', private_access(manifest['initiator_id']))
        # Absence of a source validator must never downgrade a shared artifact.
        if (access['sources'] or access['audience'] != [plan.initiator_id] or
                manifest['initiator_id'] != plan.initiator_id):
            raise PermissionError('Artifact unavailable.')
        check_quarantine(cursor, row['organization_id'], row['installation_id'], snapshot, access)
        return access

    def _commit_access(self, cursor, row, plan):
        if self.access is not None:
            return self.access.for_commit(cursor, row, plan)
        cursor.execute('SELECT 1 FROM agent_artifact_inputs WHERE '
                       'organization_id=%s AND attempt_id=%s',
                       (row['organization_id'], row['attempt_id']))
        if cursor.fetchone():
            raise PermissionError('Transactional source validator required.')
        return private_access(plan.initiator_id)

    def _owner(self, cursor, org, attempt, token, epoch, action):
        row, installation = self.journal.locked_attempt(cursor, org, attempt)
        self.journal.check_owner(cursor, row, installation, token, epoch)
        if row['state'] in {'Stopping', 'Released', 'CleanupFailed'} or row['operation_state'] == 'UNKNOWN':
            raise RunnerConflict('Attempt cannot publish artifacts.')
        if self.authorize(cursor, dict(row), action) is not True:
            raise PermissionError('Current artifact policy denied.')
        return row, RunnerPlan.model_validate_json(row['plan_json'])

    def commit(self, org, attempt, token, epoch, content, *, provenance, retention_until):
        """Blob first, immutable metadata second. Never advances a head."""
        if (not isinstance(provenance, dict) or len(canonical(provenance).encode()) > 16384
                or type(retention_until) is not int):
            raise RunnerConflict('Bounded provenance and explicit retention required.')
        provenance = json.loads(canonical(provenance))
        # Authorize before storage, then revalidate after I/O before committing.
        with self.journal.transaction(org) as cursor:
            row, plan = self._owner(cursor, org, attempt, token, epoch, 'commit')
            access = self._commit_access(cursor, row, plan)
            self._check_access(cursor, row, plan, dict(organization_id=org,
                installation_id=row['installation_id'], initiator_id=plan.initiator_id,
                retention_until=retention_until, access=access))
            if retention_until <= self.journal.now(cursor):
                raise RunnerConflict('Retention must be in the future.')
        digest = self.blobs.put(org, content)
        with self.journal.transaction(org) as cursor:
            row, plan = self._owner(cursor, org, attempt, token, epoch, 'commit')
            if retention_until <= self.journal.now(cursor):
                raise RunnerConflict('Retention expired during storage.')
            manifest = dict(schema_version=1, organization_id=org, attempt_id=attempt,
                installation_id=row['installation_id'], execution_id=row['execution_id'],
                environment_id=plan.environment_id, domain_id=plan.domain_id,
                agent_id=plan.agent_id, initiator_id=plan.initiator_id,
                base_version=plan.base_version, owner_epoch=epoch,
                recovery_epoch=row['recovery_epoch'], sha256=digest, size=len(content),
                provenance=provenance, retention_until=retention_until,
                state_type='opaque-data', trust_level='untrusted',
                access=self._commit_access(cursor, row, plan))
            self._check_access(cursor, row, plan, manifest, snapshot)
            body = canonical(manifest)
            snapshot = hashlib.sha256(body.encode()).hexdigest()
            self.blobs.read(org, digest, len(content))
            self.journal.check_owner(cursor, row,
                self.journal.installation(cursor, org, row['installation_id']), token, epoch)
            self._check_access(cursor, row, plan, manifest)
            cursor.execute('INSERT INTO agent_artifact_manifests '
                '(organization_id,snapshot_id,attempt_id,environment_id,domain_id,'
                'manifest_json,manifest_sha256,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) '
                'ON CONFLICT DO NOTHING', (org, snapshot, attempt, plan.environment_id,
                plan.domain_id, body, snapshot, self.journal.now(cursor)))
            created = cursor.rowcount == 1
            stored = self._manifest(cursor, org, snapshot)
            if canonical(stored) != body:
                raise RunnerConflict('Immutable manifest conflict.')
            if created:
                self.journal.history(cursor, row, 'ARTIFACT_COMMITTED', snapshot)
            return snapshot

    @staticmethod
    def _manifest(cursor, org, snapshot):
        return load_manifest(cursor, org, snapshot)

    def promote(self, org, attempt, token, epoch, snapshot, *, expected_base_version):
        """One CAS winner; manifest, head and promotion receipt commit together."""
        with self.journal.transaction(org) as cursor:
            row, plan = self._owner(cursor, org, attempt, token, epoch, 'promote')
            manifest = self._manifest(cursor, org, snapshot)
            self._check_access(cursor, row, plan, manifest, snapshot)
            if (type(expected_base_version) is not int or
                    (manifest['attempt_id'], manifest['owner_epoch'], manifest['recovery_epoch'],
                     manifest['environment_id'], manifest['domain_id'], manifest['base_version']) !=
                    (attempt, epoch, row['recovery_epoch'], plan.environment_id,
                     plan.domain_id, expected_base_version) or plan.base_version != expected_base_version):
                raise RunnerConflict('Manifest ownership or base version changed.')
            if manifest['retention_until'] <= self.journal.now(cursor):
                raise RunnerConflict('Artifact retention expired.')
            self.blobs.read(org, manifest['sha256'], manifest['size'])
            scope = (org, plan.environment_id, plan.domain_id)
            cursor.execute('INSERT INTO agent_environment_heads '
                '(organization_id,environment_id,domain_id,installation_id,agent_id) '
                'VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                (*scope, row['installation_id'], plan.agent_id))
            cursor.execute('SELECT * FROM agent_environment_heads WHERE '
                'organization_id=%s AND environment_id=%s AND domain_id=%s FOR UPDATE', scope)
            head = cursor.fetchone()
            self.journal.check_owner(cursor, row,
                self.journal.installation(cursor, org, row['installation_id']), token, epoch)
            if manifest['retention_until'] <= self.journal.now(cursor):
                raise RunnerConflict('Artifact retention expired.')
            self._check_access(cursor, row, plan, manifest, snapshot)
            if (head['installation_id'], head['agent_id']) != (row['installation_id'], plan.agent_id):
                raise RunnerConflict('Environment belongs to another owner scope.')
            if head['snapshot_id'] == snapshot and head['version'] == expected_base_version + 1:
                return dict(head)
            if head['version'] != expected_base_version:
                raise RunnerConflict('Environment base version conflict.')
            cursor.execute('UPDATE agent_environment_heads SET version=version+1,snapshot_id=%s '
                'WHERE organization_id=%s AND environment_id=%s AND domain_id=%s RETURNING *',
                (snapshot, *scope))
            updated = dict(cursor.fetchone())
            cursor.execute('INSERT INTO agent_artifact_promotions '
                '(organization_id,environment_id,domain_id,version,snapshot_id,owner_epoch,'
                'recovery_epoch,promoted_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                (*scope, updated['version'], snapshot, epoch, row['recovery_epoch'], self.journal.now(cursor)))
            self.journal.history(cursor, row, 'ARTIFACT_PROMOTED', snapshot)
            return updated

    def read_current(self, org, attempt, token, epoch):
        """Head inspection, not pinned execution input; use read_base for that."""
        with self.journal.transaction(org) as cursor:
            row, plan = self._owner(cursor, org, attempt, token, epoch, 'read')
            cursor.execute('SELECT * FROM agent_environment_heads WHERE '
                'organization_id=%s AND environment_id=%s AND domain_id=%s',
                (org, plan.environment_id, plan.domain_id))
            head = cursor.fetchone()
            if not head or not head['snapshot_id']:
                return None
            if (head['installation_id'], head['agent_id']) != (row['installation_id'], plan.agent_id):
                raise RunnerConflict('Environment belongs to another owner scope.')
            manifest = self._manifest(cursor, org, head['snapshot_id'])
            self._check_access(cursor, row, plan, manifest, head['snapshot_id'])
            if manifest['retention_until'] <= self.journal.now(cursor):
                raise RunnerConflict('Artifact retention expired.')
            content = self.blobs.read(org, manifest['sha256'], manifest['size'])
            self.journal.check_owner(cursor, row,
                self.journal.installation(cursor, org, row['installation_id']), token, epoch)
            if manifest['retention_until'] <= self.journal.now(cursor):
                raise RunnerConflict('Artifact retention expired.')
            self._check_access(cursor, row, plan, manifest, head['snapshot_id'])
            return dict(version=head['version'], manifest=manifest, content=content)

    def read_base(self, org, attempt, token, epoch):
        """Read only the exact promoted base pinned by the immutable attempt plan."""
        from .artifact_base import read_base
        return read_base(self, org, attempt, token, epoch)
