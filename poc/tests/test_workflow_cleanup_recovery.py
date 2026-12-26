"""Durable resource cleanup and actual subprocess settlement in isolated workflows."""
import json
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Barrier, Event

import httpx
import pytest
from fastapi import Request

from backend.dependencies import get_config_manager, get_runtime_adapter
from backend.runtime_wiring import configure_runtime
from events import EventBus, EventService
from persistence import DatabaseManager
from runtime.models import AgentRun, TaskStatus
from storage.workflow_resource_locks import acquire_running, begin_resource_dispatch, lease_webhook_offers
from storage.workflow_resource_recovery import TASK_CLEANUP_EVENT, record_task_cleanup
from workflows.cancellation import admit_step, finish_execution
from poc.tests.test_access_policy import access_lab, headers
from poc.tests.test_direct_trace_acceptance import (
    LoopbackDirectRuntime, configure_direct_provider, configure_workflow_engine, frames, listen_on_loopback, through,
)


@pytest.mark.parametrize('outer_cleanup', [True, False])
def test_terminal_resource_recovery_requires_outer_and_exact_task_cleanup(access_lab, outer_cleanup):
    db, _, _ = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    execution = db.create_workflow_execution('confirmed-owner', workflow.id, 'MANUAL',
        department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, execution.id, 'resource')
    assert begin_resource_dispatch(db, workflow, execution.id, 'resource')
    now = datetime.now()
    parent = AgentRun('root-task', 'atlas_engineering_agent', None, 'Fixture', TaskStatus.RUNNING,
                      now, started_at=now, organization_id='atlas')
    assert admit_step(db, parent, {'id': 'root-step', 'execution_id': execution.id, 'step_key': 'root',
        'agent_id': parent.agent_id, 'status': 'RUNNING', 'task_run_id': parent.run_id,
        'input_data': parent.prompt, 'output_data': None, 'input_tokens': 0, 'output_tokens': 0,
        'cost_usd': 0.0, 'started_at': now.isoformat(), 'completed_at': None})
    child = AgentRun('child-task', parent.agent_id, None, 'Fixture', TaskStatus.RUNNING,
                     now, started_at=now, parent_task_id=parent.run_id, root_task_id=parent.run_id,
                     organization_id='atlas')
    db.save_task_run(child)
    parent.status, parent.ended_at = TaskStatus.COMPLETED, datetime.now()
    db.save_task_run(parent)
    assert record_task_cleanup(db, parent)
    with db._get_connection() as conn:
        conn.execute("UPDATE workflow_step_runs SET status='COMPLETED' WHERE id='root-step'")
    assert finish_execution(db, None, execution.id, outer_cleanup, status='COMPLETED').status == 'COMPLETED'

    def owner_is_held(database):
        with database._get_connection() as conn:
            return conn.execute('SELECT 1 FROM workflow_resource_locks WHERE execution_id=?', (execution.id,)).fetchone() is not None

    assert owner_is_held(db)
    child.status, child.ended_at = TaskStatus.COMPLETED, datetime.now()
    db.save_task_run(child)
    assert not record_task_cleanup(db, replace(child, started_at=now - timedelta(seconds=1)))
    restarted = DatabaseManager(str(db.db_path))
    lease_webhook_offers(restarted)
    assert owner_is_held(restarted)
    assert record_task_cleanup(restarted, child)
    assert not record_task_cleanup(restarted, child)
    with restarted._get_connection() as conn:
        conn.execute('INSERT INTO workflow_repo_workspaces (task_id,execution_id,workspace_json) VALUES (?,?,?)',
                     (parent.run_id, execution.id, json.dumps({'state': 'CLEANUP_UNCONFIRMED'})))
    lease_webhook_offers(restarted)
    assert owner_is_held(restarted)
    with restarted._get_connection() as conn:
        conn.execute("UPDATE workflow_repo_workspaces SET workspace_json='invalid-json' WHERE task_id=?", (parent.run_id,))
    lease_webhook_offers(restarted)
    assert owner_is_held(restarted)
    with restarted._get_connection() as conn:
        conn.execute('UPDATE workflow_repo_workspaces SET workspace_json=? WHERE task_id=?',
                     (json.dumps({'state': 'RELEASED'}), parent.run_id))
    lease_webhook_offers(restarted)
    assert owner_is_held(restarted) is not outer_cleanup
    assert not restarted.claim_waiting_parent(parent.run_id)
    with pytest.raises(ValueError, match='no longer authorizes'):
        restarted.save_task_run(replace(child, run_id='late-child', status=TaskStatus.QUEUED))
    successor = restarted.create_workflow_execution('successor', workflow.id, 'MANUAL',
        department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(restarted, workflow, successor.id, 'resource') is outer_cleanup


def test_concurrent_workflow_delegation_and_parent_claim_use_one_writer(access_lab):
    db, _, _ = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    execution = db.create_workflow_execution('delegation-owner', workflow.id, 'MANUAL',
        department_id=workflow.department_id, status='RUNNING')
    now = datetime.now()
    parent = AgentRun('delegation-root', 'atlas_engineering_agent', None, 'Fixture', TaskStatus.RUNNING,
                      now, started_at=now, organization_id='atlas')
    assert admit_step(db, parent, {'id': 'delegation-step', 'execution_id': execution.id, 'step_key': 'root',
        'agent_id': parent.agent_id, 'status': 'RUNNING', 'task_run_id': parent.run_id,
        'input_data': parent.prompt, 'output_data': None, 'input_tokens': 0, 'output_tokens': 0,
        'cost_usd': 0.0, 'started_at': now.isoformat(), 'completed_at': None})
    barrier = Barrier(2)

    def delegate(index):
        child = AgentRun(f'child-{index}', parent.agent_id, None, 'Fixture', TaskStatus.RUNNING,
            now, started_at=now, parent_task_id=parent.run_id, root_task_id=parent.run_id,
            assigned_by=parent.agent_id, organization_id='atlas')
        barrier.wait(timeout=5)
        return db.save_delegation(parent, child, max_children=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(delegate, (1, 2))) == [False, True]
    child, = db.get_subtasks(parent.run_id)
    assert db.get_task_run(parent.run_id).status == TaskStatus.WAITING_FOR_CHILDREN
    assert not db.claim_waiting_parent(parent.run_id)
    child.status, child.ended_at = TaskStatus.COMPLETED, datetime.now()
    db.save_task_run(child)
    assert db.claim_waiting_parent(parent.run_id)
    assert not db.claim_waiting_parent(parent.run_id)
    db.update_workflow_execution(execution.id, status='FAILED')
    with pytest.raises(ValueError, match='no longer authorizes'):
        db.save_delegation(parent, replace(child, run_id='late-delegation'), max_children=1)


def test_actual_reviewer_settles_before_downstream_and_counts_both_model_calls(access_lab, monkeypatch):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    reviewer = replace(agent, id='review-agent', name='Reviewer')
    db.save_agent(reviewer)
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    workflow = db.create_workflow(id='review-acceptance', name='Review acceptance', organization_id='atlas',
        department_id=agent.department_id, is_active=True, definition_json=json.dumps({'lock_key': 'review-resource',
        'steps': [{'key': 'produce', 'agent_id': agent.id, 'prompt_template': 'Produce the report.',
                   'params': {'reviewerAgentId': reviewer.id}},
                  {'key': 'downstream', 'agent_id': agent.id, 'depends_on': ['produce'],
                   'prompt_template': 'Use {{produce.output}}'}]}))
    entered, release = Event(), Event()
    calls = []

    @api.app.post('/fixture-provider/v1/messages')
    async def messages(request: Request):
        body = await request.json()
        prompt = body['messages'][-1]['content']
        calls.append(prompt)
        if len(calls) == 2:
            assert 'Review deliverable' in prompt and 'Report content' in prompt
            entered.set()
            assert await asyncio.to_thread(release.wait, 12)
        if len(calls) == 3:
            assert prompt == 'Use Report content'
        output = ['Report content', 'Reviewed', 'Downstream complete'][len(calls) - 1]
        return {'id': 'fixture-result', 'role': 'assistant', 'stop_reason': 'end_turn',
            'content': [{'type': 'text', 'text': output}],
            'usage': {'input_tokens': 4 if len(calls) == 2 else 2, 'output_tokens': 2 if len(calls) == 2 else 1}}

    with listen_on_loopback(api.app) as endpoint:
        runtime = LoopbackDirectRuntime(endpoint + '/fixture-provider/v1')
        bus = EventBus()
        configure_runtime(runtime, db, api.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
        configure_workflow_engine(db, runtime, api.app)
        try:
            with httpx.Client(base_url=endpoint, timeout=20, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                started = client.post(f'/api/v1/workflows/{workflow.id}/execute?use_queue=false&background=true',
                                      headers=auth, json={})
                assert started.status_code == 200, started.text
                path = f"/api/v1/workflows/executions/{started.json()['id']}"
                assert entered.wait(15)
                detail = client.get(path, headers=auth).json()
                step, = detail['step_runs']
                child, = db.get_subtasks(step['task_run_id'])
                assert detail['status'] == step['status'] == 'RUNNING' and child.status == TaskStatus.RUNNING
                release.set()
                with client.stream('GET', path + '/stream', headers=auth) as activity:
                    through(frames(activity), lambda frame: frame[2].get('active') is False)
                final = client.get(path, headers=auth).json()
                assert final['status'] == 'COMPLETED'
                steps = {row['step_key']: row for row in final['step_runs']}
                step, downstream = steps['produce'], steps['downstream']
                assert step['output_data'] == 'Report content' and db.get_task_run(child.run_id).result == 'Reviewed'
                assert downstream['output_data'] == 'Downstream complete' and len(calls) == 3
                assert (step['input_tokens'], step['output_tokens']) == (6, 3)
                assert db.get_department_monthly_spend(agent.department_id) == pytest.approx(0.000028)
                with db._get_connection() as conn:
                    charges = conn.execute('SELECT task_id,execution_id,state FROM hosted_model_requests').fetchall()
                    assert {tuple(row) for row in charges} == {
                        (step['task_run_id'], final['id'], 'SETTLED'), (child.run_id, final['id'], 'SETTLED'),
                        (downstream['task_run_id'], final['id'], 'SETTLED')}
                    assert not conn.execute('SELECT 1 FROM workflow_resource_locks').fetchone()
        finally:
            release.set()
            runtime.shutdown()


class ExitingDirectRuntime(LoopbackDirectRuntime):
    def __init__(self, endpoint, exit_code):
        super().__init__(endpoint)
        self.exit_code = exit_code

    def _build_claude_command(self, *args, **kwargs):
        command = super()._build_claude_command(*args, **kwargs)
        forged = json.dumps({'type': TASK_CLEANUP_EVENT, 'task_id': 'not-host-evidence'})
        command[2] = command[2].replace('main()\n', f'print({forged!r}, flush=True)\nmain()\n')
        command[2] += f'\nraise SystemExit({self.exit_code})\n'
        return command


@pytest.mark.parametrize('exit_code', [0, 7])
def test_workflow_waits_for_reaped_worker_and_callback_before_resource_release(access_lab, monkeypatch, exit_code):
    db, api, actors = access_lab
    operator = actors['atlas', 'OPERATOR']
    agent = configure_direct_provider(db, operator, monkeypatch)
    monkeypatch.setenv('PLATFORM_STREAM_ANTHROPIC', 'false')
    workflow = db.create_workflow(id='cleanup-acceptance', name='Cleanup acceptance', organization_id='atlas',
        department_id=agent.department_id, is_active=True, definition_json=json.dumps({'lock_key': 'resource',
        'steps': [{'key': 'produce', 'agent_id': agent.id, 'prompt_template': 'Produce the result.'}]}))
    entered, release = Event(), Event()

    @api.app.post('/fixture-provider/v1/messages')
    async def messages():
        return {'id': 'fixture-result', 'role': 'assistant', 'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': 'Result'}], 'usage': {'input_tokens': 2, 'output_tokens': 1}}

    def completion(run):
        entered.set()
        assert release.wait(15)

    with listen_on_loopback(api.app) as endpoint:
        runtime = ExitingDirectRuntime(endpoint + '/fixture-provider/v1', exit_code)
        bus = EventBus()
        configure_runtime(runtime, db, api.app.dependency_overrides[get_config_manager](), EventService(db, bus), bus)
        runtime.on_task_completed = completion
        api.app.dependency_overrides[get_runtime_adapter] = lambda: runtime
        configure_workflow_engine(db, runtime, api.app)
        try:
            with httpx.Client(base_url=endpoint, timeout=20, trust_env=False) as client:
                auth = headers(operator, department=agent.department_id)
                request = f'/api/v1/workflows/{workflow.id}/execute?use_queue=false'
                started = client.post(request + '&background=true', headers=auth, json={})
                assert started.status_code == 200, started.text
                path = f"/api/v1/workflows/executions/{started.json()['id']}"
                assert entered.wait(12)
                detail = client.get(path, headers=auth).json()
                step, = detail['step_runs']
                task = db.get_task_run(step['task_run_id'])
                assert task.exit_code == exit_code and task.status == (TaskStatus.COMPLETED if not exit_code else TaskStatus.FAILED)
                assert not any(event.get('type') == TASK_CLEANUP_EVENT for event in task.events)
                assert runtime._processes[task.run_id].poll() == exit_code
                assert not runtime.wait_workflow_task(task.run_id, confirm_undispatched=True)
                assert detail['status'] == step['status'] == 'RUNNING'
                assert client.post(request, headers=auth, json={'distinct': True}).status_code == 409
                release.set()
                with client.stream('GET', path + '/stream', headers=auth) as activity:
                    through(frames(activity), lambda frame: frame[2].get('active') is False)
                final = client.get(path, headers=auth).json()
                assert final['status'] == ('COMPLETED' if not exit_code else 'FAILED')
                task = db.get_task_run(task.run_id)
                assert task.exit_code == exit_code and any(event['type'] == TASK_CLEANUP_EVENT for event in task.events)
                with db._get_connection() as conn:
                    assert not conn.execute('SELECT 1 FROM workflow_resource_locks').fetchone()
        finally:
            release.set()
            runtime.shutdown()
