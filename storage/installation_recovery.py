"""Offline v5 recovery. Advance authority and revoke surviving work in one transaction."""
from dataclasses import replace
import re

from .configuration_snapshot import MigrationConflict
from .domain_history_archive import verify_archive
from .postgres_installation import (
    Decisions, InstalledPostgres, _decision, require_restricted_role, PostgresLivePorts,
)
from .runner_postgres import PostgresRunnerJournal


def _locked(ports, cursor, actor, revision):
    config = ports.config
    org = config.organization_id
    require_restricted_role(cursor)
    decision = _decision(cursor, config, exclusive=True)
    if (type(revision) is not int or decision['revision'] != revision or
            decision.get('live_epoch') != config.recovery_epoch):
        raise MigrationConflict('Restored decision or epoch changed.')
    cursor.execute('SELECT id FROM organizations WHERE organization_id=%s AND id=%s FOR UPDATE', (org, org))
    Decisions.administrator(cursor, org, actor)
    verify_archive(cursor, org, config.authority_decision_id, decision['domain_archive_sha256'])
    return decision


def _change(change_id, evidence):
    if (not isinstance(change_id, str) or not re.fullmatch('[A-Za-z0-9_.-]{1,128}', change_id)
            or not isinstance(evidence, str) or not re.fullmatch('[a-f0-9]{64}', evidence)):
        raise ValueError('Reviewed change and independent evidence digest required.')


def fence_restored_target(config, *, actor_id, expected_revision, next_epoch, change_id,
                          backup_sha256, connect=None):
    """Call offline before serving a restored database. Epoch comes from independent inventory."""
    _change(change_id, backup_sha256)
    if type(next_epoch) is not int or not config.recovery_epoch < next_epoch < 2**63:
        raise ValueError('A strictly newer externally allocated epoch is required.')
    org = config.organization_id
    ports = InstalledPostgres(config, connect=connect)
    with PostgresLivePorts.transaction(ports, org) as cursor:
        _locked(ports, cursor, actor_id, expected_revision)
        cursor.execute("""SELECT installation_id,recovery_epoch FROM sandbox_runner_installations
                          WHERE organization_id=%s ORDER BY installation_id FOR UPDATE""", (org,))
        installations = cursor.fetchall()
        if not installations or any(row['recovery_epoch'] >= next_epoch for row in installations):
            raise MigrationConflict('Missing installation or stale recovery epoch.')
        cursor.execute("""UPDATE sandbox_runner_installations SET recovery_epoch=%s
                          WHERE organization_id=%s""", (next_epoch, org))
        now = PostgresRunnerJournal.now(cursor)
        cursor.execute("""UPDATE sandbox_runner_attempts SET revoked=TRUE, lease_until=0,
            state='Stopping', reason='RECOVERY_REVOKED', updated_at=%s, revision=revision+1,
            operation_state=CASE WHEN operation_state='STARTED' THEN 'UNKNOWN' ELSE operation_state END
            WHERE organization_id=%s AND state<>'Released' RETURNING attempt_id,owner_epoch""", (now, org))
        attempts = cursor.fetchall()
        for row in attempts:
            cursor.execute("""INSERT INTO sandbox_runner_history
                (organization_id,attempt_id,event,owner_epoch,recorded_at)
                VALUES (%s,%s,'RECOVERY_REVOKED',%s,%s)""", (org, row['attempt_id'], row['owner_epoch'], now))
        cursor.execute("""UPDATE sandbox_runner_effects SET state='UNKNOWN',revision=revision+1,updated_at=%s
                          WHERE organization_id=%s AND state='IN_FLIGHT'""", (now, org))
        uncertain = cursor.rowcount
        cursor.execute("""UPDATE sandbox_runner_cleanup SET state='UNKNOWN',revision=revision+1,updated_at=%s
                          WHERE organization_id=%s AND state='STARTED'""", (now, org))
        cleanup = cursor.rowcount
        cursor.execute("""UPDATE installation_cutover_decisions SET live_epoch=%s, recovery_hold=TRUE,
            revision=revision+1 WHERE organization_id=%s AND cutover_id=%s AND revision=%s
            AND live_epoch=%s RETURNING revision""", (next_epoch, org, config.authority_decision_id,
                                                       expected_revision, config.recovery_epoch))
        if not cursor.fetchone():
            raise MigrationConflict('Lost recovery revision.')
        ports._insert_audit(cursor, org, 'storage.recovery.fenced', actor_id, 'organization', org,
                            dict(epoch=next_epoch, previous=config.recovery_epoch, change=change_id,
                                 backup=backup_sha256, revoked=len(attempts), uncertain=uncertain, cleanup=cleanup))
    return replace(config, recovery_epoch=next_epoch)


def release_recovery_hold(config, *, actor_id, expected_revision, change_id, review_sha256, connect=None):
    """Explicit operator decision after external inventory reconciliation and OIDC rotation."""
    _change(change_id, review_sha256)
    org = config.organization_id
    ports = InstalledPostgres(config, connect=connect)
    with PostgresLivePorts.transaction(ports, org) as cursor:
        decision = _locked(ports, cursor, actor_id, expected_revision)
        if decision.get('recovery_hold') is not True:
            raise MigrationConflict('No pending recovery.')
        cursor.execute("""SELECT 1 FROM oidc_installation o JOIN sandbox_runner_installations i
            USING (organization_id,installation_id) WHERE o.organization_id=%s AND o.epoch=%s
            AND i.recovery_epoch=o.epoch AND o.expires IS NULL FOR SHARE""", (org, config.recovery_epoch))
        if not cursor.fetchone():
            raise MigrationConflict('A rotated permanent identity profile is required.')
        for table, condition in (
            ('sandbox_runner_attempts', "state<>'Released' OR operation_state<>'IDLE'"),
            ('sandbox_runner_effects', "state IN ('IN_FLIGHT','UNKNOWN')"),
            ('sandbox_runner_cleanup', "state IN ('STARTED','UNKNOWN')"),
        ):
            cursor.execute(f'SELECT 1 FROM {table} WHERE organization_id=%s AND ({condition}) LIMIT 1', (org,))
            if cursor.fetchone():
                raise MigrationConflict('Pending work requires reconciliation.')
        cursor.execute("""UPDATE installation_cutover_decisions SET recovery_hold=FALSE, revision=revision+1
            WHERE organization_id=%s AND cutover_id=%s AND revision=%s AND recovery_hold RETURNING revision""",
            (org, config.authority_decision_id, expected_revision))
        updated = cursor.fetchone()
        if not updated:
            raise MigrationConflict('Lost recovery revision.')
        ports._insert_audit(cursor, org, 'storage.recovery.released', actor_id, 'organization', org,
                            dict(epoch=config.recovery_epoch, change=change_id, review=review_sha256))
        return updated['revision']
