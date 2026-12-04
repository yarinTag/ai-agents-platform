"""Unexecuted real PostgreSQL/file contracts for exact immutable base inputs."""
import pytest

from storage.artifact_postgres import PostgresArtifacts
from storage.runner_postgres import RunnerConflict
from poc.tests.test_runner_postgres import journal, owned
from poc.tests.test_artifact_postgres import artifacts, args
from poc.tests.test_artifact_access import secured, next_owner, bind, publish


def test_planned_base_does_not_follow_later_head(secured, journal):
    first = owned(journal)
    base = publish(secured, first, b'base v1')
    consumer = next_owner(journal, 'e', base=1)
    bind(secured, consumer, parents=[base])
    publisher = next_owner(journal, 'f', base=1)
    bind(secured, publisher, parents=[base])
    publish(secured, publisher, b'newer v2', base=1)
    selected = secured.read_base(*args(consumer))
    assert selected['version'] == 1 and selected['snapshot_id'] == base
    assert selected['content'] == b'base v1'
    assert secured.read_current(*args(consumer))['content'] == b'newer v2'


def test_zero_base_has_no_implicit_inheritance_after_head_advance(secured, journal):
    first = owned(journal)
    publish(secured, first)
    consumer = next_owner(journal, 'e', base=0)
    assert secured.read_base(*args(consumer)) is None


def test_base_requires_bound_parent_and_transactional_source_authority(secured, journal):
    first = owned(journal)
    base = publish(secured, first)
    consumer = next_owner(journal, 'e', base=1)
    with pytest.raises(RunnerConflict, match='bound'):
        secured.read_base(*args(consumer))
    bind(secured, consumer, parents=[base])
    assert secured.read_base(*args(consumer))['snapshot_id'] == base
    unguarded = PostgresArtifacts(journal, secured.blobs, secured.authorize)
    with pytest.raises(PermissionError):
        unguarded.read_base(*args(consumer))


def test_missing_version_never_falls_back_to_current_head(secured, journal):
    first = owned(journal)
    publish(secured, first)
    consumer = next_owner(journal, 'e', base=2)
    with pytest.raises(RunnerConflict):
        secured.read_base(*args(consumer))


def test_quarantine_after_binding_blocks_pinned_input(secured, journal):
    first = owned(journal)
    base = publish(secured, first)
    consumer = next_owner(journal, 'e', base=1)
    bind(secured, consumer, parents=[base])
    secured.access.quarantine('org-a', 'install-a', base, 'user-a', reason='SUSPECT_INPUT')
    with pytest.raises(PermissionError):
        secured.read_base(*args(consumer))


def test_different_initiator_cannot_read_private_planned_base(secured, journal):
    first = owned(journal)
    publish(secured, first)
    consumer = next_owner(journal, 'e', base=1, initiator='user-b')
    with pytest.raises((PermissionError, RunnerConflict)):
        secured.read_base(*args(consumer))
