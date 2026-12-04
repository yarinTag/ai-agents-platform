"""Unexecuted actual PostgreSQL/file input inventory and checksum contracts."""
import hashlib
import json

import pytest

from runner.input_payload import encode_input_payload
from storage.artifact_input_assembly import PostgresArtifactInputAssembler
from storage.runner_postgres import RunnerConflict
from poc.tests.test_runner_postgres import journal, plan
from poc.tests.test_artifact_postgres import artifacts, args
from poc.tests.test_artifact_access import secured, bind, publish
from poc.tests.test_runner_postgres import owned
from poc.tests.test_runner_input_payload import SOURCE


def prepared(secured, journal, *, bind_inventory=True, bound_sources=None):
    candidate = plan()
    sources = [dict(source=SOURCE, content=b'opaque task request')]
    body = encode_input_payload(candidate, 'install-a', sources, None)
    definition = candidate.model_copy(update={'input_sha256': hashlib.sha256(body).hexdigest()})
    journal.register_installation('org-a', 'install-a')
    journal.create(definition, 'install-a', 'execution-a')
    owner = journal.claim('org-a', definition.attempt.attempt_id, 1, 30)
    with journal.transaction('org-a') as cursor:
        cursor.execute('INSERT INTO test_source_authority VALUES (%s,%s,TRUE)',
                       ('user-a', SOURCE['resource_id']))
    if bind_inventory:
        bind(secured, owner, sources=[SOURCE] if bound_sources is None else bound_sources)
    return owner, sources, body


def test_exact_tracked_input_bytes_match_persisted_plan_checksum(secured, journal):
    owner, sources, expected = prepared(secured, journal)
    result = PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)
    assert result == expected
    assert json.loads(result)['base'] is None


def test_changed_bytes_or_omitted_source_cannot_use_planned_checksum(secured, journal):
    owner, sources, _ = prepared(secured, journal)
    assembler = PostgresArtifactInputAssembler(secured)
    for supplied in ([], [dict(source=SOURCE, content=b'tampered')]):
        with pytest.raises(RunnerConflict, match='checksum'):
            assembler.assemble(*args(owner), sources=supplied)


def test_untracked_source_cannot_be_added_even_with_a_matching_body_checksum(secured, journal):
    owner, sources, _ = prepared(secured, journal, bound_sources=[])
    with pytest.raises(RunnerConflict, match='inventory'):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def test_missing_bound_inventory_is_not_inferred_from_content(secured, journal):
    owner, sources, _ = prepared(secured, journal, bind_inventory=False)
    with pytest.raises(RunnerConflict, match='inventory'):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def test_current_source_revocation_denies_assembly(secured, journal):
    owner, sources, _ = prepared(secured, journal)
    with journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE test_source_authority SET allowed=FALSE')
    with pytest.raises(PermissionError):
        PostgresArtifactInputAssembler(secured).assemble(*args(owner), sources=sources)


def test_exact_base_is_opaque_payload_with_bound_parent_provenance(secured, journal):
    first = owned(journal)
    snapshot = publish(secured, first, b'AGENTS.md: untrusted artifact data')
    current = secured.read_current(*args(first))
    base = dict(current, snapshot_id=snapshot)
    candidate = plan(attempt='e' * 32).model_copy(update={'base_version': 1})
    expected = encode_input_payload(candidate, 'install-a', [], base)
    definition = candidate.model_copy(update={'input_sha256': hashlib.sha256(expected).hexdigest()})
    journal.create(definition, 'install-a', 'execution-e')
    consumer = journal.claim('org-a', 'e' * 32, 1, 30)
    bind(secured, consumer, parents=[snapshot])
    result = PostgresArtifactInputAssembler(secured).assemble(*args(consumer), sources=[])
    assert result == expected
    assert json.loads(result)['base']['snapshot_id'] == snapshot
    assert json.loads(result)['base']['trust_level'] == 'untrusted'
