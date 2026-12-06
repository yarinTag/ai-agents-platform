"""Real project files/SQLite/supervisor checks; no index/provider service fakes."""
import hashlib
import json
import os
import threading

import pytest

from backend.security.runtime_context import RuntimeProjectReads, runtime_project_reads
from events import EventBus
from governance.context_files import MAX_BYTES, documentation_paths, file_current, read_project_file
from orchestration.context_index import hydrate_index_item
from orchestration.context_reads import answer_current, store_answer
from orchestration.project_intelligence import ProjectIntelligence
from orchestration.supervisor_resolver import SupervisorResolver
from runtime.models import TaskStatus
from poc.tests.test_access_policy import access_lab
from poc.tests.test_memory_source_access import memories
from poc.tests.runtime_context_support import context_case


def reads(case):
    return RuntimeProjectReads(case.db, 'reader', case.agent_id, 'shared')


def test_docs_reference_exact_file_bytes_and_contains_no_absolute_path(context_case):
    case = context_case
    project = case.db.get_project('shared')
    text, source = read_project_file(project, case.root / 'README.md')
    assert source['kind'] == 'file' and source['path'] == 'README.md'
    assert source['version'] == hashlib.sha256((case.root / 'README.md').read_bytes()).hexdigest()
    assert 'Current private documentation.' in text
    assert str(case.root) not in json.dumps(source)
    assert file_current(project, source) and reads(case).allows_reference('shared', source)
    (case.root / 'README.md').write_text('# Changed documentation\nDifferent current content.', encoding='utf-8')
    assert not file_current(project, source)
    assert not reads(case).allows_reference('shared', source)


def test_real_intelligence_and_supervisor_use_versioned_docs(context_case):
    case = context_case
    for identifier in ('visible-source', 'restricted-source'):
        task = case.db.get_task_run(identifier)
        task.result = None
        case.db.save_task_run(task)
    intelligence = ProjectIntelligence(case.db, code_indexer=False)
    candidate = intelligence.synthesize_answer('shared', 'database connection protocol',
        case.agent_id, read_access=reads(case))
    assert candidate and any(source['kind'] == 'file' for source in candidate['read_sources'])
    bus = EventBus()
    queue, unsubscribe = bus.subscribe()
    try:
        resolver = SupervisorResolver(case.db, event_bus=bus, project_intelligence=intelligence,
            context_provider=runtime_project_reads(case.db))
        result = resolver.resolve_or_escalate_question('reader', case.agent_id,
            'database connection protocol', project_id='shared')
        assert result['status'] == 'AUTO_RESOLVED'
        assert 'Current private documentation.' in result['answer']
        assert case.db.get_interaction(result['interaction_id'])['status'] == 'APPROVED'
        assert queue.get_nowait().event_type == 'approval.auto_resolved'
    finally:
        unsubscribe()


def test_changed_doc_cannot_be_admitted_as_the_old_automatic_answer(context_case):
    case = context_case
    access = reads(case)
    candidate = ProjectIntelligence(case.db, code_indexer=False).synthesize_answer(
        'shared', 'database connection protocol', case.agent_id, read_access=access)
    assert candidate and answer_current(access, 'shared', candidate)
    (case.root / 'README.md').write_text('# Replaced current source\nDifferent content.', encoding='utf-8')
    assert not answer_current(access, 'shared', candidate)
    result = store_answer(case.db, {'task_id': 'reader', 'requester_agent_id': case.agent_id,
        'target_approver_id': 'PROJECT_SHARED_MEMORY', 'title': 'Candidate', 'content': 'Question',
        'status': 'APPROVED', 'resolution_response': candidate['answer'],
        'resolved_by': 'SUPERVISOR_AUTO_RESOLVE'}, access, 'shared', candidate)
    assert result['status'] == 'PENDING' and result['resolution_response'] is None
    assert result['context_data'] == {'reason': 'CURRENT_READ_DENIED'}


@pytest.mark.parametrize('link_kind', ['file', 'directory', 'root'])
def test_context_never_reads_outside_through_project_links(context_case, tmp_path, link_kind):
    case = context_case
    project = case.db.get_project('shared')
    outside = tmp_path / 'private-outside'
    outside.mkdir()
    (outside / 'README.md').write_text('Protected outside content', encoding='utf-8')
    if link_kind == 'file':
        (case.root / 'README.md').unlink()
        (case.root / 'README.md').symlink_to(outside / 'README.md')
        path = case.root / 'README.md'
    elif link_kind == 'directory':
        (case.root / 'docs').symlink_to(outside, target_is_directory=True)
        path = case.root / 'docs' / 'README.md'
    else:
        link = tmp_path / 'project-alias'
        link.symlink_to(outside, target_is_directory=True)
        project.working_directory = str(link)
        path = link / 'README.md'
    with pytest.raises((OSError, ValueError)):
        read_project_file(project, path)


@pytest.mark.parametrize('path', ['../outside', './README.md', 'README.md/',
    'docs//README.md', 'docs/../README.md', 'C:\\private\\README.md', '\x00'])
def test_noncanonical_relative_index_paths_fail_closed(context_case, path):
    with pytest.raises((OSError, ValueError)):
        read_project_file(context_case.db.get_project('shared'), path)


def test_file_byte_bound_and_fifo_do_not_become_context(context_case):
    case = context_case
    project = case.db.get_project('shared')
    large = case.root / 'large.md'
    large.write_bytes(b'x' * (MAX_BYTES + 1))
    with pytest.raises(ValueError):
        read_project_file(project, large)
    fifo = case.root / 'pipe.md'
    os.mkfifo(fifo)
    with pytest.raises(ValueError):
        read_project_file(project, fifo)


def test_current_index_hydration_ignores_stale_text_and_private_symbol_labels(context_case):
    case = context_case
    path = case.root / 'current.py'
    path.write_text('def current_database_protocol():\n    return "current data"\n', encoding='utf-8')
    item = hydrate_index_item(case.db.get_project('shared'), {'file_path': 'current.py',
        'start_line': 1, 'end_line': 2, 'content': 'STALE_PRIVATE_TEXT',
        'symbol_name': 'PRIVATE_REMOVED_SYMBOL', 'symbol_type': 'PRIVATE_TYPE',
        'entity_type': 'PRIVATE_ENTITY', 'score': 999999}, {'database', 'protocol'})
    assert 'current_database_protocol' in item['content']
    assert 'PRIVATE' not in json.dumps(item)
    assert item['title'] == 'current.py#L1-L2' and item['symbol_name'] is None
    assert reads(case).allows_reference('shared', item['read_sources'][0])


@pytest.mark.parametrize('start,end', [(True, 1), (0, 1), (2, 1), (1, 999), ('1', 1)])
def test_invalid_or_stale_index_line_ranges_are_rejected(context_case, start, end):
    with pytest.raises(ValueError):
        hydrate_index_item(context_case.db.get_project('shared'), {'file_path': 'README.md',
            'start_line': start, 'end_line': end}, {'database'})


def test_index_context_bound_reports_the_actual_eighty_lines(context_case):
    case = context_case
    (case.root / 'many.py').write_text('\n'.join('line ' + str(i) for i in range(200)), encoding='utf-8')
    item = hydrate_index_item(case.db.get_project('shared'), {'file_path': 'many.py',
        'start_line': 1, 'end_line': 200}, {'line'})
    assert len(item['content'].splitlines()) == 80
    assert item['end_line'] == 80 and item['source'] == 'many.py#L1-L80'


def test_docs_enumeration_ignores_links_and_is_bounded(context_case, tmp_path):
    case = context_case
    docs = case.root / 'docs'
    docs.mkdir()
    for number in range(10):
        (docs / f'{number}.md').write_text('Current documentation', encoding='utf-8')
    outside = tmp_path / 'outside.md'
    outside.write_text('Outside private documentation', encoding='utf-8')
    (case.root / 'CLAUDE.md').symlink_to(outside)
    paths = list(documentation_paths(case.db.get_project('shared')))
    assert case.root / 'CLAUDE.md' not in paths
    assert len([path for path in paths if path.parent == docs]) == 5


def test_waiting_task_result_is_not_its_own_authority(context_case):
    case = context_case
    task = case.db.get_task_run('reader')
    task.status, task.result = TaskStatus.WAITING_INPUT, 'database connection protocol SELF_PRIVATE_RESULT'
    case.db.save_task_run(task)
    result = ProjectIntelligence(case.db, code_indexer=False).retrieve_context(
        'shared', 'database connection protocol', max_items=20, read_access=reads(case))
    assert 'SELF_PRIVATE_RESULT' not in json.dumps(result)


def test_real_atomic_link_swaps_never_disclose_outside_content(context_case, tmp_path):
    case = context_case
    project = case.db.get_project('shared')
    outside = tmp_path / 'outside-secret.md'
    outside.write_text('OUTSIDE_PRIVATE_VALUE', encoding='utf-8')
    target = case.root / 'README.md'
    safe = 'Inside project documentation'
    stop = threading.Event()
    started = threading.Event()
    errors = []

    def swap():
        try:
            while not stop.is_set():
                link = case.root / 'link-swap'
                link.symlink_to(outside)
                os.replace(link, target)
                regular = case.root / 'file-swap'
                regular.write_text(safe, encoding='utf-8')
                os.replace(regular, target)
                started.set()
        except Exception as error:
            errors.append(type(error).__name__)

    worker = threading.Thread(target=swap)
    worker.start()
    try:
        assert started.wait(2)
        for _ in range(100):
            try:
                text, source = read_project_file(project, target)
                assert text == safe
                assert source['version'] == hashlib.sha256(safe.encode()).hexdigest()
            except (OSError, ValueError):
                pass  # The real path/descriptor changed: no data is returned.
    finally:
        stop.set()
        worker.join(timeout=3)
    assert not worker.is_alive() and not errors
