"""Unexecuted real PostgreSQL/file cases for source access and quarantine."""
import json
import time

import pytest

from storage.artifact_access import PostgresArtifactAccess
from storage.artifact_postgres import PostgresArtifacts
from storage.runner_postgres import RunnerConflict
from poc.tests.test_artifact_postgres import artifacts, args, commit
from poc.tests.test_runner_postgres import journal, owned, plan


SOURCE = dict(resource_id='repo:private', version='commit-a',
              classification='confidential', intended_use='analysis')


@pytest.mark.parametrize('state,operation_state', [
    ('Stopping', 'IDLE'), ('Released', 'IDLE'), ('CleanupFailed', 'IDLE'), ('Requested', 'UNKNOWN')])
def test_terminal_or_unknown_attempt_cannot_bind_inputs(secured, journal, state, operation_state):
    owner = owned(journal)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE sandbox_runner_attempts SET state=%s,operation_state=%s '
                       'WHERE organization_id=%s AND attempt_id=%s',
                       (state, operation_state, 'org-a', owner['attempt_id']))
    with pytest.raises(RunnerConflict):
        bind(secured, owner)


def test_idempotent_commit_cannot_bypass_snapshot_quarantine(secured, journal):
    owner = owned(journal)
    until = int(time.time()) + 600
    snapshot = secured.commit(*args(owner), b'approved data', provenance={}, retention_until=until)
    secured.access.quarantine('org-a', 'install-a', snapshot, 'user-a', reason='SUSPECT_INPUT')
    with pytest.raises(PermissionError):
        secured.commit(*args(owner), b'approved data', provenance={}, retention_until=until)


@pytest.fixture
def secured(artifacts, journal):
    with journal.transaction('org-a') as cursor:
        cursor.execute('CREATE TABLE test_source_authority '
            '(actor TEXT, resource_id TEXT, allowed BOOLEAN, PRIMARY KEY(actor,resource_id))')
        cursor.execute("INSERT INTO test_source_authority VALUES "
                       "('user-a','repo:private',TRUE),('user-b','repo:private',FALSE)")
        cursor.execute('CREATE TABLE test_artifact_managers '
                       '(actor TEXT PRIMARY KEY, allowed BOOLEAN)')
        cursor.execute("INSERT INTO test_artifact_managers VALUES ('user-a',TRUE)")

    def source_authorize(cursor, row, source):
        actor = json.loads(row['plan_json'])['initiator_id']
        cursor.execute('SELECT allowed FROM test_source_authority '
                       'WHERE actor=%s AND resource_id=%s FOR SHARE',
                       (actor, source['resource_id']))
        result = cursor.fetchone()
        return result is not None and result['allowed']

    def manage_authorize(cursor, actor, org, action):
        cursor.execute('SELECT allowed FROM test_artifact_managers WHERE actor=%s FOR SHARE',
                       (actor,))
        result = cursor.fetchone()
        return result is not None and result['allowed']

    access = PostgresArtifactAccess(journal, source_authorize, manage_authorize)
    return PostgresArtifacts(journal, artifacts.blobs, artifacts.authorize, access=access)


def next_owner(journal, marker, base=0, initiator='user-a'):
    updated = plan(attempt=marker * 32).model_copy(
        update={'base_version': base, 'initiator_id': initiator})
    journal.create(updated, 'install-a', 'execution-' + marker)
    return journal.claim('org-a', marker * 32, 1, 30)


def bind(secured, owner, *, sources=None, parents=None, audience=None):
    secured.access.bind_inputs(*args(owner), sources=[] if sources is None else sources,
        parents=[] if parents is None else parents, audience=audience)


def publish(secured, owner, content=b'private', base=0):
    snapshot = commit(secured, owner, content)
    secured.promote(*args(owner), snapshot, expected_base_version=base)
    return snapshot


def test_same_agent_and_domain_do_not_share_private_creator_data(secured, journal):
    first = owned(journal)
    publish(secured, first)
    other = next_owner(journal, 'e', base=1, initiator='user-b')
    with pytest.raises(PermissionError, match='Artifact unavailable'):
        secured.read_current(*args(other))


def test_current_source_revocation_blocks_read_promotion_and_new_output(secured, journal):
    owner = owned(journal)
    bind(secured, owner, sources=[SOURCE])
    snapshot = publish(secured, owner)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        secured.read_current(*args(owner))
    with pytest.raises(PermissionError):
        secured.promote(*args(owner), snapshot, expected_base_version=0)
    with pytest.raises(PermissionError):
        commit(secured, owner, b'new derived output')


def test_shared_audience_still_requires_current_source_access(secured, journal):
    first = owned(journal)
    bind(secured, first, sources=[SOURCE], audience=['user-a', 'user-b'])
    publish(secured, first)
    other = next_owner(journal, 'e', base=1, initiator='user-b')
    with pytest.raises(PermissionError):
        secured.read_current(*args(other))
    with journal.transaction('org-a') as cursor:
        cursor.execute("UPDATE test_source_authority SET allowed=TRUE WHERE actor='user-b'")
    assert secured.read_current(*args(other))['content'] == b'private'


def test_mixed_sources_intersect_and_are_inherited_by_descendants(secured, journal):
    first = owned(journal)
    bind(secured, first, sources=[SOURCE])
    parent = publish(secured, first)
    other_source = dict(SOURCE, resource_id='document:restricted')
    second = next_owner(journal, 'e', base=1)
    with pytest.raises(PermissionError):
        bind(secured, second, sources=[other_source], parents=[parent])
    with journal.transaction('org-a') as cursor:
        cursor.execute("INSERT INTO test_source_authority VALUES "
                       "('user-a','document:restricted',TRUE)")
    bind(secured, second, sources=[other_source], parents=[parent])
    publish(secured, second, base=1)
    current = secured.read_current(*args(second))
    assert len(current['manifest']['access']['sources']) == 2
    with journal.transaction('org-a') as cursor:
        cursor.execute("UPDATE test_source_authority SET allowed=FALSE WHERE resource_id='repo:private'")
    with pytest.raises(PermissionError):
        secured.read_current(*args(second))


def test_parent_audience_cannot_be_widened_by_new_snapshot(secured, journal):
    first = owned(journal)
    parent = publish(secured, first)
    second = next_owner(journal, 'e', base=1)
    with pytest.raises(PermissionError):
        bind(secured, second, parents=[parent], audience=['user-a', 'user-b'])


def test_input_receipt_is_idempotent_immutable_and_precedes_output(secured, journal):
    owner = owned(journal)
    bind(secured, owner, sources=[SOURCE])
    bind(secured, owner, sources=[SOURCE])
    with pytest.raises(RunnerConflict, match='immutable'):
        bind(secured, owner)
    publish(secured, owner)
    second = next_owner(journal, 'e', base=1)
    commit(secured, second)
    with pytest.raises(RunnerConflict, match='before output'):
        bind(secured, second)


def test_omitting_source_validator_cannot_bypass_bound_inputs_or_reads(secured, journal):
    owner = owned(journal)
    bind(secured, owner, sources=[SOURCE])
    unguarded = PostgresArtifacts(journal, secured.blobs, secured.authorize)
    with pytest.raises(PermissionError):
        commit(unguarded, owner)
    publish(secured, owner)
    with pytest.raises(PermissionError):
        unguarded.read_current(*args(owner))


def test_quarantine_blocks_transitive_descendants_without_rewriting_head(secured, journal):
    first = owned(journal)
    parent = publish(secured, first)
    second = next_owner(journal, 'e', base=1)
    bind(secured, second, parents=[parent])
    child = publish(secured, second, b'child', base=1)
    third = next_owner(journal, 'f', base=2)
    bind(secured, third, parents=[child])
    descendant = publish(secured, third, b'descendant', base=2)
    secured.access.quarantine('org-a', 'install-a', parent, 'user-a', reason='SUSPECT_INPUT')
    secured.access.quarantine('org-a', 'install-a', parent, 'user-a', reason='SUSPECT_INPUT')
    with pytest.raises(PermissionError):
        secured.read_current(*args(third))
    with pytest.raises(PermissionError):
        commit(secured, third, b'late descendant')
    with journal.transaction('org-a') as cursor:
        cursor.execute('SELECT snapshot_id,version FROM agent_environment_heads')
        assert dict(cursor.fetchone()) == dict(snapshot_id=descendant, version=3)
        cursor.execute('SELECT count(*) AS n FROM agent_artifact_quarantine')
        assert cursor.fetchone()['n'] == 1


def test_pending_parent_or_foreign_tenant_cannot_be_consumed(secured, journal):
    first = owned(journal)
    pending = commit(secured, first)
    second = next_owner(journal, 'e')
    with pytest.raises(PermissionError):
        bind(secured, second, parents=[pending])
    with journal.transaction('org-b') as cursor:
        for table in ('agent_artifact_inputs', 'agent_artifact_quarantine'):
            cursor.execute('SELECT * FROM ' + table)
            assert cursor.fetchall() == []
    with pytest.raises(RunnerConflict):
        secured.access.quarantine('org-b', 'install-a', pending, 'user-a', reason='SUSPECT_INPUT')


def test_sharing_and_quarantine_require_current_manager_authority(secured, journal):
    owner = owned(journal)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_artifact_managers SET allowed=FALSE')
    with pytest.raises(PermissionError):
        bind(secured, owner, audience=['user-a', 'user-b'])
    snapshot = publish(secured, owner)
    with pytest.raises(PermissionError):
        secured.access.quarantine('org-a', 'install-a', snapshot, 'user-a', reason='SUSPECT_INPUT')


def test_ancestor_retention_cannot_be_extended_by_derived_output(secured, journal):
    first = owned(journal)
    parent = secured.commit(*args(first), b'short-lived input', provenance={},
                           retention_until=int(time.time()) + 3)
    secured.promote(*args(first), parent, expected_base_version=0)
    second = next_owner(journal, 'e', base=1)
    bind(secured, second, parents=[parent])
    publish(secured, second, b'longer-lived derivative', base=1)
    time.sleep(4)
    with pytest.raises(PermissionError):
        secured.read_current(*args(second))
    with pytest.raises(PermissionError):
        commit(secured, second, b'late derivative')


def test_provenance_cannot_override_private_authority(secured, journal):
    first = owned(journal)
    snapshot = secured.commit(*args(first), b'private prompt',
        provenance={'access': {'audience': ['user-b'], 'sources': []}},
        retention_until=first['deadline_at'] + 3600)
    secured.promote(*args(first), snapshot, expected_base_version=0)
    other = next_owner(journal, 'e', base=1, initiator='user-b')
    with pytest.raises(PermissionError):
        secured.read_current(*args(other))


@pytest.mark.parametrize('sources', [[dict(SOURCE, extra='grant')],
    [dict(SOURCE, version='')], [dict(SOURCE, resource_id=' repo:private')], ['repo:private']])
def test_incomplete_or_extended_source_descriptors_are_rejected(secured, journal, sources):
    owner = owned(journal)
    with pytest.raises(RunnerConflict):
        bind(secured, owner, sources=sources)
