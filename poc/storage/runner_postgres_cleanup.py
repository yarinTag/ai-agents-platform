"""Opt-in UID-bound cleanup intents. Caller supplies trusted transport evidence."""
import hashlib
import json
import secrets

from runner.models import OwnedResource, RunnerPlan
from .runner_cleanup_evidence import CleanupTrust, record_termination, require_guard_cleanup
from .runner_postgres import RunnerConflict


class PostgresRunnerCleanup:
    """Revoke execution before cleanup, preserving creation and effect journals.

    Internal callers must authorize cleanup before calling begin. Expired or
    revoked execution ownership is deliberately unnecessary for retiring a known
    resource. REQUEST_ACCEPTED records API acknowledgement only. Cluster process
    termination and release are settled through separate evidence gates.
    """

    def __init__(self, journal, *, trust=None):
        if trust is not None and not isinstance(trust, CleanupTrust):
            raise RunnerConflict('Explicit cleanup trust required.')
        self.journal = journal
        self.trust = trust

    def verify_termination(self, org, attempt, revision, proof, *, authorize):
        """Store signed evidence from an independent monitor after revocation."""
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            if type(revision) is not int or row['revision'] != revision:
                raise RunnerConflict('Stale termination revision.')
            plan = RunnerPlan.model_validate_json(row['plan_json'])
            if plan.fingerprint() != row['plan_sha256'] or authorize(cursor, plan) is not True:
                raise RunnerConflict('Current termination policy denied.')
            return record_termination(j, cursor, row, installation, self.trust, proof)

    def check_guard(self, org, attempt, revision):
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            if row['revision'] != revision:
                raise RunnerConflict('Stale cleanup revision.')
            require_guard_cleanup(j, cursor, row, installation, self.trust)

    def expired_jobs(self, org, installation, *, after=None, limit=32):
        """List bounded Stop candidates. Eligibility is rechecked by begin."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RunnerConflict('Deadline Stop batch must contain 1..100 attempts.')
        j = self.journal
        with j.transaction(org) as cursor:
            j.installation(cursor, org, installation)
            now = j.now(cursor)
            cursor.execute("""
                SELECT a.deadline_at, a.attempt_id
                FROM sandbox_runner_attempts a
                WHERE a.organization_id=%s AND a.installation_id=%s
                  AND a.deadline_at <= %s AND a.state <> 'Released'
                  AND (a.deadline_at, a.attempt_id) > (%s, %s)
                  AND a.resources_json::jsonb @> '[{"kind":"Job"}]'::jsonb
                  AND NOT EXISTS (
                    SELECT 1 FROM sandbox_runner_cleanup c
                    WHERE c.organization_id=a.organization_id AND c.attempt_id=a.attempt_id
                      AND (c.state IN ('STARTED','UNKNOWN') OR
                           (c.resource_kind='Job' AND (c.state='REQUEST_ACCEPTED' OR
                            (c.state='NOT_DISPATCHED' AND c.updated_at > %s))))
                  )
                ORDER BY a.deadline_at, a.attempt_id LIMIT %s
            """, (org, installation, now, *(after or (0, '')), now - 30, limit))
            return [(row['deadline_at'], row['attempt_id']) for row in cursor.fetchall()]

    def begin(self, org, attempt, revision, operation, resource, *, expired_only=False):
        if (operation not in {'Stop', 'Delete'} or not isinstance(resource, OwnedResource)
                or (operation == 'Stop' and resource.kind != 'Job')
                or type(expired_only) is not bool or (expired_only and operation != 'Stop')):
            raise RunnerConflict('Cleanup requires Stop on a Job or Delete on an owned resource.')
        resource = OwnedResource.model_validate(resource.model_dump())
        identity = json.dumps([operation, resource.kind, resource.name, resource.uid],
                              separators=(',', ':'))
        cleanup_id = hashlib.sha256(identity.encode()).hexdigest()
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            if type(revision) is not int or row['revision'] != revision or row['state'] == 'Released':
                raise RunnerConflict('Stale revision or already released attempt.')
            if expired_only:
                plan = RunnerPlan.model_validate_json(row['plan_json'])
                if (plan.fingerprint() != row['plan_sha256'] or plan.deadline_at != row['deadline_at']
                        or plan.deadline_at > j.now(cursor)):
                    raise RunnerConflict('Stop requires an expired immutable attempt deadline.')
            if resource.model_dump() not in json.loads(row['resources_json']):
                raise RunnerConflict('Cleanup target has no exact acknowledged UID.')
            cursor.execute('SELECT 1 FROM sandbox_runner_cleanup WHERE organization_id=%s '
                "AND attempt_id=%s AND state IN ('STARTED','UNKNOWN') LIMIT 1", (org, attempt))
            if cursor.fetchone():
                raise RunnerConflict('Unresolved cleanup prohibits another dispatch.')
            if resource.kind != 'Job':
                require_guard_cleanup(j, cursor, row, installation, self.trust)
            cursor.execute('SELECT * FROM sandbox_runner_cleanup WHERE organization_id=%s '
                'AND attempt_id=%s AND cleanup_id=%s FOR UPDATE', (org, attempt, cleanup_id))
            previous = cursor.fetchone()
            if previous and previous['state'] != 'NOT_DISPATCHED':
                raise RunnerConflict('Acknowledged cleanup cannot dispatch again.')
            token = secrets.token_hex(32)
            now = j.now(cursor)
            cursor.execute("UPDATE sandbox_runner_attempts SET revoked=TRUE,state='Stopping',"
                "reason='CLEANUP_STARTED',revision=revision+1,updated_at=%s "
                'WHERE organization_id=%s AND attempt_id=%s RETURNING *', (now, org, attempt))
            stopped = cursor.fetchone()
            if previous:
                cursor.execute("UPDATE sandbox_runner_cleanup SET state='STARTED',operation_token=%s,"
                    'recovery_epoch=%s,revision=revision+1,updated_at=%s WHERE organization_id=%s '
                    'AND attempt_id=%s AND cleanup_id=%s RETURNING *',
                    (token, installation['recovery_epoch'], now, org, attempt, cleanup_id))
            else:
                cursor.execute('INSERT INTO sandbox_runner_cleanup '
                    '(organization_id,attempt_id,cleanup_id,operation,resource_kind,resource_name,'
                    'resource_uid,plan_sha256,recovery_epoch,operation_token,state,updated_at) '
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'STARTED',%s) RETURNING *",
                    (org, attempt, cleanup_id, operation, resource.kind, resource.name, resource.uid,
                     row['plan_sha256'], installation['recovery_epoch'], token, now))
            result = dict(cursor.fetchone())
            event = 'DEADLINE_STOP_STARTED' if expired_only else 'CLEANUP_' + operation.upper() + '_STARTED'
            j.history(cursor, stopped, event, cleanup_id)
            return result

    def require_dispatch(self, org, attempt, cleanup_id, token):
        """Recheck the cleanup claim and installation epoch immediately before IO."""
        j = self.journal
        with j.transaction(org) as cursor:
            row, installation = j.locked_attempt(cursor, org, attempt)
            cursor.execute('SELECT * FROM sandbox_runner_cleanup WHERE organization_id=%s '
                'AND attempt_id=%s AND cleanup_id=%s FOR UPDATE', (org, attempt, cleanup_id))
            claim = cursor.fetchone()
            if (not claim or claim['state'] != 'STARTED' or not row['revoked']
                    or row['state'] not in {'Stopping', 'CleanupFailed'}
                    or claim['plan_sha256'] != row['plan_sha256']
                    or claim['recovery_epoch'] != installation['recovery_epoch']
                    or not isinstance(token, str)
                    or not secrets.compare_digest(claim['operation_token'], token)):
                raise RunnerConflict('Cleanup dispatch authority changed.')
            if claim['resource_kind'] != 'Job':
                require_guard_cleanup(j, cursor, row, installation, self.trust)

    def finish(self, org, attempt, cleanup_id, token, *, outcome, acknowledged_uid=None):
        if outcome not in {'NOT_DISPATCHED', 'UNKNOWN', 'REQUEST_ACCEPTED'}:
            raise RunnerConflict('Cleanup outcome cannot assert process termination or release.')
        if (outcome == 'REQUEST_ACCEPTED') != (acknowledged_uid is not None):
            raise RunnerConflict('Only an accepted request supplies its acknowledged UID.')
        j = self.journal
        with j.transaction(org) as cursor:
            row, _ = j.locked_attempt(cursor, org, attempt)
            cursor.execute('SELECT * FROM sandbox_runner_cleanup WHERE organization_id=%s '
                'AND attempt_id=%s AND cleanup_id=%s FOR UPDATE', (org, attempt, cleanup_id))
            claim = cursor.fetchone()
            if (not claim or not isinstance(token, str)
                    or not secrets.compare_digest(claim['operation_token'], token)):
                raise RunnerConflict('No matching cleanup claim.')
            if acknowledged_uid is not None and acknowledged_uid != claim['resource_uid']:
                raise RunnerConflict('Cleanup acknowledgement has another UID.')
            if claim['state'] == outcome and claim['acknowledged_uid'] == acknowledged_uid:
                return dict(claim)
            if claim['state'] != 'STARTED' and not (
                    claim['state'] == 'UNKNOWN' and outcome == 'REQUEST_ACCEPTED'):
                raise RunnerConflict('Cleanup receipt is immutable or still uncertain.')
            now = j.now(cursor)
            cursor.execute('UPDATE sandbox_runner_cleanup SET state=%s,acknowledged_uid=%s,'
                'revision=revision+1,updated_at=%s WHERE organization_id=%s AND attempt_id=%s '
                'AND cleanup_id=%s RETURNING *',
                (outcome, acknowledged_uid, now, org, attempt, cleanup_id))
            result = dict(cursor.fetchone())
            state = 'CleanupFailed' if outcome == 'UNKNOWN' else row['state']
            cursor.execute('UPDATE sandbox_runner_attempts SET revoked=TRUE,state=%s,reason=%s,'
                'revision=revision+1,updated_at=%s WHERE organization_id=%s AND attempt_id=%s RETURNING *',
                (state, 'CLEANUP_' + outcome, now, org, attempt))
            j.history(cursor, cursor.fetchone(), 'CLEANUP_' + outcome, cleanup_id)
            return result
