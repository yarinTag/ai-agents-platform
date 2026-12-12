"""A revoked attempt is releasable only with settled effects and complete evidence."""
import hashlib
import json

from runner.cleanup_evidence import ReleaseObservation, verify_cleanup_observation
from runner.input_payload import canonical
from runner.models import OwnedResource, RunnerPlan
from .runner_cleanup_evidence import insert_evidence, require_guard_cleanup, verify_binding
from .runner_postgres import RunnerConflict


def release_snapshot(journal, cursor, org, attempt, revision, trust, authorize):
    row, installation = journal.locked_attempt(cursor, org, attempt)
    if (type(revision) is not int or row['revision'] != revision or not row['revoked']
            or row['state'] not in {'Stopping', 'CleanupFailed'}):
        raise RunnerConflict('Release requires the current revoked attempt revision.')
    plan = RunnerPlan.model_validate_json(row['plan_json'])
    if plan.fingerprint() != row['plan_sha256'] or authorize(cursor, plan) is not True:
        raise RunnerConflict('Current release policy denied.')
    require_guard_cleanup(journal, cursor, row, installation, trust)
    cursor.execute('SELECT 1 FROM sandbox_runner_effects WHERE organization_id=%s AND attempt_id=%s '
                   "AND state IN ('IN_FLIGHT','UNKNOWN') LIMIT 1", (org, attempt))
    if cursor.fetchone():
        raise RunnerConflict('Unresolved effects prohibit release.')
    cursor.execute('SELECT cleanup_id,resource_uid,state,revision FROM sandbox_runner_cleanup '
                   'WHERE organization_id=%s AND attempt_id=%s ORDER BY cleanup_id', (org, attempt))
    receipts = [dict(item) for item in cursor.fetchall()]
    if any(item['state'] in {'STARTED', 'UNKNOWN'} for item in receipts):
        raise RunnerConflict('Unresolved cleanup prohibits release.')
    owned = tuple(OwnedResource.model_validate(item) for item in json.loads(row['resources_json']))
    summary = {'owned': [item.model_dump() for item in owned], 'cleanup': receipts}
    return row, installation, plan, owned, hashlib.sha256(canonical(summary)).hexdigest()


def check_release_observation(journal, cursor, snapshot, proof, trust):
    row, installation, _, _, receipts_sha256 = snapshot
    now = journal.now(cursor)
    observation = verify_cleanup_observation(proof, trust.monitor_key, ReleaseObservation, now=now, fresh=True)
    verify_binding(now, row, installation, trust, observation, not_before=row['updated_at'])
    if (observation.attempt_revision, observation.receipts_sha256) != (row['revision'], receipts_sha256):
        raise RunnerConflict('Release evidence does not match the current cleanup receipts.')


def record_released(journal, cursor, snapshot, proof):
    row, installation, _, _, _ = snapshot
    identifier = 'runner-release:' + row['attempt_id']
    insert_evidence(journal, cursor, row, installation, identifier, proof)
    cursor.execute("UPDATE sandbox_runner_attempts SET state='Released',reason='RELEASE_VERIFIED',"
        "operation=NULL,operation_state='IDLE',operation_token=NULL,claim_token=NULL,lease_until=0,"
        "revision=revision+1,updated_at=%s WHERE organization_id=%s AND attempt_id=%s AND revision=%s "
        "AND revoked=TRUE AND state IN ('Stopping','CleanupFailed') RETURNING *",
        (journal.now(cursor), row['organization_id'], row['attempt_id'], row['revision']))
    changed = cursor.fetchone()
    if changed is None:
        raise RunnerConflict('Cleanup authority changed before release settlement.')
    journal.history(cursor, changed, 'RELEASE_VERIFIED', identifier)
    return dict(changed)
