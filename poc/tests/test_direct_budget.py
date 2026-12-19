"""Direct budget reservation with real SQLite and real loopback model dispatch."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Barrier

import httpx
import pytest

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from runtime.models import AgentRun, TaskStatus
from storage.direct_budget import DirectBudgetContext, reserve_direct
from storage.hosted_budget import settle
from storage.runtime_settings import OrganizationRuntimeSettings
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, frames, listen_on_loopback,
)


def test_direct_reservation_serializes_current_tasks_and_retains_uncertain_charge(access_lab, monkeypatch):
    db, _, actors = access_lab
    dept = 'atlas_engineering'
    agent = configure_direct_provider(db, actors['atlas', 'OPERATOR'], monkeypatch).id
    version = OrganizationRuntimeSettings(db, 'atlas').credential_version('direct_anthropic')
    db.update_department(dept, monthly_budget_usd=1)
    context = DirectBudgetContext('task-a', agent, 'atlas', dept, 'model', 'direct_anthropic', str(version))
    second = replace(context, task_id='task-b')
    for entry in (context, second):
        db.save_task_run(AgentRun(entry.task_id, agent, None, 'test', TaskStatus.RUNNING,
                                  datetime.now(), organization_id='atlas'))
    barrier = Barrier(2)

    def reserve(entry):
        barrier.wait()
        try:
            return entry, reserve_direct(db, entry, 0.6, {'provider': 'direct_anthropic'})
        except ValueError:
            return entry, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, (context, second)))
    (owner, identity), = [(entry, identity) for entry, identity in results if identity]
    other = second if owner == context else context
    assert db.check_department_budget(dept)['reserved_usd'] == 0.6
    settle(db, identity)
    with pytest.raises(ValueError, match='unresolved charge'):
        reserve_direct(db, owner, 0.1, {})
    with pytest.raises(ValueError, match='cannot reserve'):
        reserve_direct(db, other, 0.5, {})
    with pytest.raises(ValueError, match='authority changed'):
        reserve_direct(db, replace(other, department_id='boreal_engineering'), 0.1, {})
    with pytest.raises(ValueError, match='credential changed'):
        reserve_direct(db, replace(other, credential_version='stale'), 0.1, {})
    with pytest.raises(ValueError, match='Configure input and output'):
        reserve_direct(db, other, None, {})
    with db._get_connection() as conn:
        conn.execute("UPDATE task_runs SET status='cancelled' WHERE run_id=?", (other.task_id,))
    with pytest.raises(ValueError, match='authority changed'):
        reserve_direct(db, other, 0.1, {})
    assert db.check_department_budget(dept)['reserved_usd'] == 0.6


@pytest.mark.parametrize('cap,usage', [(0.001, None), (10, None), (10, {'input_tokens': 1_000_000, 'output_tokens': 1})],
                         ids=['insufficient', 'missing-usage', 'provider-overrun'])
def test_real_direct_model_dispatch_requires_reservation_and_keeps_unknown_charge(access_lab, monkeypatch, cap, usage):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    db.update_department(agent.department_id, monthly_budget_usd=cap)
    conversation = db.create_agent_session(agent.id)
    observed = []

    @api.app.post('/fixture-provider/v1/messages')
    async def messages():
        with db._get_connection() as conn:
            row, = conn.execute('SELECT * FROM hosted_model_requests').fetchall()
        observed.append(row['id'])
        assert row['state'] == 'RESERVED' and row['reserved_micros'] > 0
        return {'id': 'missing-usage', 'role': 'assistant', 'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': 'Incomplete accounting'}], 'usage': usage}

    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, api.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        try:
            with httpx.Client(base_url=endpoint, timeout=15, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                response = client.post(f'/api/v1/chat/{agent.id}/messages', headers=auth,
                    json={'content': 'Check the budget.', 'conversation_id': conversation['id']})
                assert response.status_code == 200, response.text
                task_id = response.json()['task_id']
                with client.stream('GET', f'/api/v1/tasks/{task_id}/events', headers=auth,
                                   params={'conversation_id': conversation['id']}) as stream:
                    assert stream.status_code == 200
                    assert list(frames(stream))[-1][1] == 'close'
                assert db.get_task_run(task_id).status == TaskStatus.FAILED
                with db._get_connection() as conn:
                    ledger = conn.execute('SELECT * FROM hosted_model_requests WHERE task_id=?', (task_id,)).fetchall()
                if cap < 1:
                    assert not ledger and not observed
                else:
                    assert len(observed) == len(ledger) == 1
                    if usage is None:
                        assert ledger[0]['state'] == 'UNKNOWN' and ledger[0]['charged_micros'] is None
                        assert db.check_department_budget(agent.department_id)['reserved_usd'] > 0
                    else:
                        assert ledger[0]['state'] == 'SETTLED' and ledger[0]['charged_micros'] > ledger[0]['reserved_micros']
                        assert db.get_department_monthly_spend(agent.department_id) == pytest.approx(2.000003)
        finally:
            runtime.shutdown()
