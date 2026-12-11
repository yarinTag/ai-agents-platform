"""Real signed HTTP, SQLite and EventBus contracts for global runtime activity."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.dependencies import get_event_bus, get_event_service
from events import EventBus, EventService, PlatformEvent
from runtime.event_bridge import publish_runtime_activity
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_task_event_replay import save_run


@pytest.fixture
def activity_lab(access_lab):
    db, client, actors = access_lab
    bus = EventBus(default_queue_size=1)
    service = EventService(db, bus)
    client.app.dependency_overrides[get_event_bus] = lambda: bus
    client.app.dependency_overrides[get_event_service] = lambda: service
    return db, client, actors, service


def parse_events(response):
    return [data for line in response.text.splitlines() if line.startswith('data: ')
            if 'event_type' in (data := json.loads(line.removeprefix('data: ')))]


def test_bridge_delivers_only_scoped_metadata_and_replays_named_frames(activity_lab):
    db, client, actors, service = activity_lab
    run = save_run(db, 'runtime-public', events=[])
    facts = [
        ({'type': 'execution_backend', 'backend': 'direct_api'}, False),
        ({'type': 'model_progress', 'phase': 'generating', 'turn': 1}, False),
        ({'type': 'reasoning_summary', 'status': 'available', 'content': 'private-thought'}, False),
        ({'type': 'tool_started', 'name': 'Read', 'tool_call_id': 'a' * 32, 'turn': 1}, False),
        ({'type': 'tool_finished', 'name': 'Read', 'tool_call_id': 'a' * 32, 'turn': 1,
          'outcome': 'returned', 'duration_ms': 1, 'diff': 'private-diff'}, False),
        ({'type': 'tool_result', 'tool_use_id': 'provider-id', 'content': 'private-tool-body'}, True),
        ({'type': 'assistant_note', 'text': 'private-assistant-note'}, False),
    ]
    for event, hosted in facts:
        publish_runtime_activity(service.emit, run, event, hosted=hosted)
    service.emit('execution.output', {'marker': 'wrong-owner'}, agent_id='atlas_finance_agent', task_id=run.run_id)
    path = '/api/v1/events/stream?live=false&after_sequence=0'
    member = headers(actors['atlas', 'MEMBER'])
    response = client.get(path, headers=member)
    observed = parse_events(response)
    assert response.status_code == 200
    assert [event['event_type'] for event in observed] == [
        'execution.started', 'agent.thinking', 'execution.thought', 'execution.tool.start',
        'execution.tool.end', 'execution.tool.end', 'execution.output',
    ]
    assert 'private-' not in response.text and 'provider-id' not in response.text and 'wrong-owner' not in response.text
    assert observed[4]['payload'] == {'name': 'Read', 'tool_call_id': 'a' * 32, 'turn': 1,
                                     'outcome': 'returned', 'duration_ms': 1}
    last_seen = observed[2]['sequence_number']
    assert f'id: {last_seen}\nevent: execution.thought' in response.text
    replay = client.get(path, headers={**member, 'Last-Event-ID': str(last_seen)})
    assert parse_events(replay) == observed[3:]
    assert not parse_events(client.get(path, headers=headers(actors['boreal', 'ORG_ADMIN'])))


def test_live_stream_recovers_queue_overflow_and_persistence_without_a_local_signal(activity_lab):
    db, client, actors, service = activity_lab
    run = save_run(db, 'runtime-live', events=[])
    connected, released = Event(), Event()

    async def observe_stream(scope, receive, send):
        async def observe_send(message):
            await send(message)
            if message['type'] == 'http.response.body' and b'event: connected' in message.get('body', b''):
                connected.set()
                assert await asyncio.to_thread(released.wait, 5)
        await asyncio.wait_for(client.app(scope, receive, observe_send), timeout=8)

    with TestClient(observe_stream) as watcher, ThreadPoolExecutor(max_workers=4) as pool:
        pending = pool.submit(watcher.get, '/api/v1/events/stream?limit=4',
                              headers=headers(actors['atlas', 'MEMBER']), timeout=10)
        try:
            assert connected.wait(5)
            writes = [pool.submit(service.emit, 'execution.output', {'index': index},
                                  agent_id=run.agent_id, task_id=run.run_id) for index in range(3)]
            live = [write.result(timeout=5) for write in writes]
            other_process = db.save_event(PlatformEvent(
                'execution.output', {'index': 3}, agent_id=run.agent_id, task_id=run.run_id,
            ))
        finally:
            released.set()
        response = pending.result(timeout=10)
    assert response.status_code == 200
    observed = parse_events(response)
    expected = sorted([event.sequence_number for event in live] + [other_process.sequence_number])
    assert [event['sequence_number'] for event in observed] == expected
    assert {event['payload']['index'] for event in observed} == {0, 1, 2, 3}
    with pytest.raises(ValueError, match='advance the persisted log'):
        db.save_event(PlatformEvent('execution.output', {}, sequence_number=expected[-1]))


def test_history_pages_across_unauthorized_events_before_applying_limit(activity_lab):
    db, client, actors, service = activity_lab
    other = save_run(db, 'runtime-restricted', events=[])
    other.agent_id = 'atlas_finance_agent'
    db.save_task_run(other)
    allowed = save_run(db, 'runtime-visible', events=[])
    for _ in range(102):
        publish_runtime_activity(service.emit, other, {'type': 'assistant_note'})
    publish_runtime_activity(service.emit, allowed, {'type': 'assistant_note'})
    response = client.get('/api/v1/events/stream?after_sequence=0&live=false&limit=1',
                          headers=headers(actors['atlas', 'MEMBER']))
    assert [event['task_id'] for event in parse_events(response)] == [allowed.run_id]
