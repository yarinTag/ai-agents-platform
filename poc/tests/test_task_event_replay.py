"""Task replay through signed HTTP requests and real checkpointed SQLite rows."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event

import pytest
from fastapi.testclient import TestClient

from runtime.models import AgentRun, TaskStatus
from poc.tests.test_access_policy import access_lab, headers


def save_run(db, run_id, *, state=TaskStatus.COMPLETED, events):
    run = AgentRun(
        run_id, 'atlas_engineering_agent', None, 'Isolated task', state, datetime.now(), started_at=datetime.now(),
        events=events, organization_id='atlas',
    )
    db.save_task_run(run)
    return run


def frames(response):
    return [
        (fields.get('id'), fields['event'], json.loads(fields['data']))
        for frame in response.text.strip().split('\n\n')
        if (fields := dict(line.split(': ', 1) for line in frame.splitlines()))
    ]


def test_terminal_replay_resumes_after_the_exact_occurrence(access_lab):
    db, client, actors = access_lab
    member = headers(actors['atlas', 'MEMBER'])
    repeated = {'type': 'assistant_preview', 'content': 'Repeated'}
    result = {'type': 'result', 'result': 'Complete'}
    save_run(db, 'trace-task', events=[repeated, repeated, result])
    path = '/api/v1/tasks/trace-task/events'

    original = client.get(path, headers=member)
    assert original.status_code == 200
    assert original.headers['cache-control'] == 'no-store'
    assert original.headers['content-type'].startswith('text/event-stream')
    first, second, end = [frame for frame in frames(original) if frame[0]]
    assert first[2] == second[2] and first[0] != second[0]
    assert end[1] == 'result'

    resumed = client.get(path, headers={**member, 'Last-Event-ID': first[0]}, params={'after_seq': 0})
    assert [frame for frame in frames(resumed) if frame[0]] == [second, end]
    assert [frame[1] for frame in frames(resumed)] == ['connected', 'event', 'result', 'update', 'close']
    assert [frame for frame in frames(client.get(path, headers=member, params={'after_seq': 2}))
            if frame[0]] == [end]
    assert client.get(path, headers=member, params={'after_seq': 4}).status_code == 409
    assert client.get(path, headers=member, params={'after_seq': -1}).status_code == 422
    assert client.get(path, headers={**member, 'Last-Event-ID': 'malformed'}).status_code == 422
    assert client.get(path, headers=headers(actors['boreal', 'ORG_ADMIN'])).status_code == 404

    save_run(db, 'other-task', events=[repeated, repeated, result])
    cross_task = client.get('/api/v1/tasks/other-task/events', headers={**member, 'Last-Event-ID': first[0]})
    assert cross_task.status_code == 409


@pytest.mark.parametrize('transition', ['append', 'replace', 'revoke'])
def test_open_stream_tails_checkpoints_and_revalidates_scope(access_lab, transition):
    db, client, actors = access_lab
    member = actors['atlas', 'MEMBER']
    run = save_run(db, 'live-task', state=TaskStatus.RUNNING,
                   events=[{'type': 'assistant_preview', 'content': 'First'}])
    path = '/api/v1/tasks/live-task/events'
    delivered, changed, checkpoint_delivered = Event(), Event(), Event()

    async def observe_stream(scope, receive, send):
        async def observe_send(message):
            await send(message)
            if message['type'] == 'http.response.body' and b'id: 1:' in message.get('body', b''):
                delivered.set()
                assert await asyncio.to_thread(changed.wait, 5)
            if message['type'] == 'http.response.body' and b'id: 2:' in message.get('body', b''):
                checkpoint_delivered.set()
        await client.app(scope, receive, observe_send)

    with TestClient(observe_stream) as watcher, ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(watcher.get, path, headers=headers(member), timeout=10)
        assert delivered.wait(5)
        try:
            if transition == 'replace':
                run.events = []
                db.save_task_run(run, replace_events=True)
                assert db.get_task_run(run.run_id).events == []
            else:
                if transition == 'revoke':
                    db.remove_user_from_department('atlas_engineering', member.id)
                run.events.append({'type': 'result', 'result': 'After first frame'})
                assert db.checkpoint_task_run(run)
        except BaseException:
            db.update_task_run(run.run_id, status=TaskStatus.FAILED)
            raise
        finally:
            changed.set()
        if transition == 'append':
            try:
                assert checkpoint_delivered.wait(5)
                assert not pending.done()
            finally:
                run.status = TaskStatus.COMPLETED
                db.save_task_run(run)
        response = pending.result(timeout=10)

    assert response.status_code == 200
    events = frames(response)
    assert [entry[1] for entry in events[:2]] == ['connected', 'event']
    cursor = events[1][0]
    if transition == 'append':
        assert [entry[1] for entry in events[2:]] == ['result', 'update', 'close']
        assert events[2][2]['result'] == 'After first frame'
    elif transition == 'replace':
        assert events[2:] == [('', 'reset', {'after_seq': 0, 'run_id': 'live-task'})]
        assert client.get(path, headers={**headers(member), 'Last-Event-ID': cursor}).status_code == 409
    else:
        assert events[2:] == [(None, 'access_revoked', {'status': 403})]
        assert 'After first frame' not in response.text


def test_late_checkpoint_cannot_restore_cancelled_or_replaced_task(access_lab):
    db, _, _ = access_lab
    old = save_run(db, 'reused-task', state=TaskStatus.RUNNING, events=[{'type': 'assistant_preview'}])
    assert db.checkpoint_task_run(old)
    db.update_task_run(old.run_id, status=TaskStatus.CANCELLED)
    old.events.append({'type': 'result'})
    assert not db.checkpoint_task_run(old)
    assert db.get_task_run(old.run_id).status == TaskStatus.CANCELLED
    assert len(db.get_task_run(old.run_id).events) == 1
    current = db.get_task_run(old.run_id)
    current.started_at = datetime.now()
    current.status = TaskStatus.RUNNING
    current.events = []
    db.save_task_run(current, replace_events=True)
    assert not db.checkpoint_task_run(old)
    assert db.get_task_run(old.run_id).events == []
