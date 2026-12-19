"""Resource locking and webhook coalescing with real SQLite and FastAPI."""
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest

from backend.dependencies import get_workflow_engine
from poc.tests.test_access_policy import access_lab, headers
from runtime.models import AgentRun, TaskStatus
from storage.workflow_resource_locks import (PRE_DISPATCH_SECONDS, acquire_running, begin_resource_dispatch, claim_webhook,
                                            confirm_offer, initialize, lease_webhook_offers)
from workflows.cancellation import admit_step, finish_execution
from workflows.engine import WorkflowEngine, compute_execution_hash
from workflows.parser import WorkflowParser
from workflows.resource_locks import ResourceBusy, parse_lock_policy
from workflows.run_claim import claim_run
from workflows.sandbox import SandboxManager


def test_workflow_resource_locks_validate_key_and_preserve_yaml():
    definition = {'lock_key': '{{trigger.resource}}:pr:{{trigger.number}}', 'debounce_seconds': 30}
    parsed = WorkflowParser.from_yaml(WorkflowParser.from_dict(definition).to_yaml())
    assert (parsed.lock_key, parsed.debounce_seconds) == (definition['lock_key'], 30)
    policy = parse_lock_policy(definition)
    assert policy.resource_key({'resource': 'team/project', 'number': 1}) == policy.resource_key({'resource': 'team/project', 'number': '1'})
    assert policy.resource_key({'resource': 'team/project', 'number': 1}) == parse_lock_policy(
        {'lock_key': 'team/project:pr:1'}).resource_key({})
    assert policy.resource_key({'resource': 'a', 'number': 'b:pr:c'}) != policy.resource_key({'resource': 'a:pr:b', 'number': 'c'})
    with pytest.raises(ValueError):
        policy.resource_key({'resource': 'team/project', 'number': None})
    with pytest.raises(ValueError):
        parse_lock_policy({'lock_key': '{{trigger.__dict__}}'})


def _workflow_engine(access_lab, tmp_path):
    db, client, _ = access_lab
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    client.app.dependency_overrides[get_workflow_engine] = lambda: engine
    return engine


def test_workflow_resource_locks_hold_approval_and_merge_webhook_inputs(access_lab, tmp_path):
    db, client, actors = access_lab
    engine = _workflow_engine(access_lab, tmp_path)
    actor = actors['atlas', 'ORG_ADMIN']
    definition = {'lock_key': '{{trigger.resource}}', 'debounce_seconds': 30, 'steps': []}
    queued = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    owner = db.create_workflow(id='approval-owner', name='Owner', organization_id='atlas',
        department_id=queued.department_id, definition_json=json.dumps({**definition, 'steps': [{
            'key': 'approve', 'agent_id': 'atlas_engineering_agent', 'params': {'dag_approval': {'mode': 'CONTINUATION'}}}]}))
    actor_context = {'sub': actor.id, 'org_id': 'atlas'}
    run = engine.execute_workflow(owner.id, trigger_payload={'resource': 'same'}, user_context=actor_context)
    assert run.status == 'WAITING_APPROVAL'
    busy = client.post(f'/api/v1/workflows/{queued.id}/execute?use_queue=false', headers=headers(actor), json={'resource': 'same'})
    assert busy.status_code == 409
    url = f'/api/v1/workflows/webhook/{queued.webhook_token}'
    authentication = headers(actor)
    assert client.post(url, headers=authentication, json={'missing': 1}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(client.post, url, headers=authentication,
                                json={'resource': 'same', 'version': version}) for version in (1, 2)]
        calls = [request.result(timeout=10) for request in requests]
    assert all(call.status_code == 202 for call in calls)
    execution_id = calls[0].json()['id']
    assert calls[1].json()['id'] == execution_id
    latest = client.post(url, headers=authentication, json={'resource': 'same', 'version': 3})
    assert latest.json()['id'] == execution_id
    assert latest.json()['is_deduplicated'] is True
    assert json.loads(db.get_workflow_execution(execution_id).trigger_payload)['version'] == 3
    due = time.time() + 31
    assert lease_webhook_offers(db, now=due) == []

    scope = {'department_id': queued.department_id, 'execution_id': run.id}
    approvals = '/api/v1/workflows/dag-approvals'
    pending, = client.get(approvals, headers=headers(actor), params=scope).json()['items']
    decision = client.post(f"{approvals}/{pending['id']}/decision", headers=headers(actor), params=scope, json={'approve': False})
    assert decision.status_code == 200
    offer, = lease_webhook_offers(db, now=due)
    assert offer['execution_id'] == execution_id
    assert lease_webhook_offers(db, now=due) == []
    confirm_offer(db, offer)
    assert lease_webhook_offers(db, now=due + 90) == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = [pool.submit(claim_webhook, db, queued, execution_id, now=due) for _ in range(2)]
        payloads = [claim.result(timeout=10) for claim in claims]
    assert payloads.count(None) == 1
    assert {'resource': 'same', 'version': 3} in payloads


def test_workflow_resource_locks_run_webhook_once_with_authoritative_input(access_lab, tmp_path):
    db, client, actors = access_lab
    engine = _workflow_engine(access_lab, tmp_path)
    definition = {'lock_key': '{{trigger.resource}}', 'steps': [{'key': 'guard', 'condition': 'trigger.allowed == false'}]}
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    queued = client.post(f'/api/v1/workflows/webhook/{workflow.webhook_token}',
                         headers=headers(actors['atlas', 'ORG_ADMIN']), json={'resource': 'repo', 'allowed': True})
    assert queued.status_code == 202
    execution_id = queued.json()['id']
    run = engine.execute_workflow(workflow.id, execution_id=execution_id, trigger_type='WEBHOOK',
                                  trigger_payload={'resource': 'repo', 'allowed': False})
    assert run.status == 'COMPLETED'
    assert engine.execute_workflow(workflow.id, execution_id=execution_id, trigger_type='WEBHOOK').status == 'COMPLETED'
    with db._get_connection() as connection:
        step, = connection.execute('SELECT status,task_run_id FROM workflow_step_runs WHERE execution_id=?', (execution_id,)).fetchall()
        assert (step['status'], step['task_run_id']) == ('SKIPPED', None)
        assert connection.execute('SELECT count(*) FROM workflow_resource_locks').fetchone()[0] == 0


@pytest.mark.parametrize('stop_requested', [False, True])
def test_terminal_status_and_clean_resource_release_commit_together(access_lab, stop_requested):
    db, _, actors = access_lab
    workflow = db.get_workflow('atlas_engineering_workflow')
    execution = db.create_workflow_execution('atomic-resource-release', workflow.id, 'MANUAL',
        department_id=workflow.department_id, status='RUNNING')
    assert acquire_running(db, workflow, execution.id, 'atomic-resource')
    if stop_requested:
        actor = actors['atlas', 'ORG_ADMIN']
        assert db.request_workflow_cancellation(execution.id, 'atlas', actor.id, allow_running=True).status == 'CANCELLING'
    with db._get_connection() as connection:
        connection.execute("""CREATE TRIGGER interrupt_lock_release BEFORE DELETE ON workflow_resource_locks
            BEGIN SELECT RAISE(ABORT, 'Interrupted resource settlement'); END""")

    with pytest.raises(sqlite3.IntegrityError, match='Interrupted resource settlement'):
        finish_execution(db, None, execution.id, True, status='COMPLETED')
    assert db.get_workflow_execution(execution.id).status == ('CANCELLING' if stop_requested else 'RUNNING')
    with db._get_connection() as connection:
        assert connection.execute('SELECT execution_id FROM workflow_resource_locks').fetchone()[0] == execution.id
        connection.execute('DROP TRIGGER interrupt_lock_release')
    result = finish_execution(db, None, execution.id, True, status='COMPLETED')
    assert result.status == ('CANCELLED' if stop_requested else 'COMPLETED')
    with db._get_connection() as connection:
        assert connection.execute('SELECT count(*) FROM workflow_resource_locks').fetchone()[0] == 0


@pytest.mark.parametrize('queued', [False, True])
def test_manual_admission_and_resource_claim_commit_together(access_lab, tmp_path, queued):
    db, _, actors = access_lab
    engine = _workflow_engine(access_lab, tmp_path)
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True,
        definition_json=json.dumps({'lock_key': 'resource-a', 'steps': []}))
    execution_id = 'atomic-manual-admission'
    if queued:
        db.create_workflow_execution(execution_id, workflow.id, 'MANUAL',
                                     department_id=workflow.department_id, status='QUEUED')
    actor_context = {'sub': actors['atlas', 'ORG_ADMIN'].id, 'org_id': 'atlas'}
    with db._get_connection() as con:
        con.execute("""CREATE TRIGGER interrupt_acquisition BEFORE INSERT ON workflow_resource_locks
            BEGIN SELECT RAISE(ABORT, 'Interrupted resource acquisition'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='Interrupted resource acquisition'):
        engine.execute_workflow(workflow.id, execution_id=execution_id, user_context=actor_context)
    run = db.get_workflow_execution(execution_id)
    assert (run.status if run else None) == ('QUEUED' if queued else None)
    assert list(engine.sandbox_manager.base_dir.iterdir()) == []
    with db._get_connection() as con:
        assert con.execute('SELECT count(*) FROM workflow_resource_locks').fetchone()[0] == 0
        con.execute('DROP TRIGGER interrupt_acquisition')
    assert engine.execute_workflow(workflow.id, execution_id=execution_id, user_context=actor_context).status == 'COMPLETED'


@pytest.mark.parametrize('same_execution', [False, True])
def test_concurrent_admission_has_one_resource_owner(access_lab, same_execution):
    db, _, _ = access_lab
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True,
        definition_json=json.dumps({'lock_key': 'shared-resource', 'steps': []}))
    digest = compute_execution_hash(workflow.id, None, revision=workflow.revision)
    identities = ('claim-a', 'claim-a' if same_execution else 'claim-b')
    barrier = Barrier(2)

    def claim(identity):
        barrier.wait(timeout=10)
        try:
            _, acquired = claim_run(db, workflow, identity, 'MANUAL', None, digest, digest,
                                    checkpoint=None, playground=False)
            return 'CLAIMED' if acquired else 'DUPLICATE'
        except ResourceBusy:
            return 'BUSY'

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = [workers.submit(claim, identity) for identity in identities]
        assert sorted(item.result(timeout=10) for item in outcomes) == (
            ['CLAIMED', 'DUPLICATE'] if same_execution else ['BUSY', 'CLAIMED'])
    with db._get_connection() as con:
        owner, = con.execute('SELECT execution_id FROM workflow_resource_locks').fetchall()
        states = {row['id']: row['status'] for row in con.execute('SELECT id,status FROM workflow_executions')}
    assert states[owner['execution_id']] == 'RUNNING'
    assert sorted(states.values()) == (['RUNNING'] if same_execution else ['FAILED', 'RUNNING'])


def _claim_recoverable(db, identity):
    workflow = db.get_workflow('atlas_engineering_workflow')
    digest = compute_execution_hash(workflow.id, None, revision=workflow.revision)
    assert claim_run(db, workflow, identity, 'MANUAL', None, digest, digest,
                     checkpoint=None, playground=False)[1]
    return workflow, parse_lock_policy(json.loads(workflow.definition_json)).resource_key(None)


@pytest.mark.parametrize('activated,recorded_effect', [(False, False), (True, False), (False, True)])
def test_only_provably_undispatched_resource_claim_expires(access_lab, activated, recorded_effect):
    db, _, _ = access_lab
    db.update_workflow('atlas_engineering_workflow', definition_json='{"lock_key":"recovery-resource","steps":[]}')
    workflow, key = _claim_recoverable(db, 'interrupted-owner')
    if activated:
        assert begin_resource_dispatch(db, workflow, 'interrupted-owner', key)
    if recorded_effect:
        db.update_workflow_execution('interrupted-owner', sandbox_path='unsettled-workspace')
    future = time.time() + PRE_DISPATCH_SECONDS + 1
    lease_webhook_offers(db, now=future)
    if activated or recorded_effect:
        assert db.get_workflow_execution('interrupted-owner').status == 'RUNNING'
        with pytest.raises(ResourceBusy):
            _claim_recoverable(db, 'competing-owner')
    else:
        assert db.get_workflow_execution('interrupted-owner').status == 'FAILED'
        assert not begin_resource_dispatch(db, workflow, 'interrupted-owner', key)
        _claim_recoverable(db, 'competing-owner')
        with db._get_connection() as con:
            owner, = con.execute('SELECT execution_id FROM workflow_resource_locks').fetchall()
            assert owner['execution_id'] == 'competing-owner'


def test_pre_dispatch_cancel_releases_exact_owner_without_starting_work(access_lab):
    db, _, actors = access_lab
    db.update_workflow('atlas_engineering_workflow', definition_json='{"lock_key":"recovery-resource","steps":[]}')
    workflow, key = _claim_recoverable(db, 'cancel-before-effect')
    actor = actors['atlas', 'ORG_ADMIN']
    assert db.request_workflow_cancellation('cancel-before-effect', 'atlas', actor.id,
                                            allow_running=True).status == 'CANCELLING'
    assert not begin_resource_dispatch(db, workflow, 'cancel-before-effect', key)
    assert db.get_workflow_execution('cancel-before-effect').status == 'CANCELLED'
    _claim_recoverable(db, 'next-owner')


def test_resource_worker_cannot_admit_steps_until_authority_is_consumed(access_lab):
    db, _, _ = access_lab
    db.update_workflow('atlas_engineering_workflow', definition_json='{"lock_key":"recovery-resource","steps":[]}')
    workflow, key = _claim_recoverable(db, 'pending-owner')
    task = AgentRun('wf_task_pending_owner', 'atlas_engineering_agent', None, 'Scoped step',
                    TaskStatus.RUNNING, datetime.now(), organization_id='atlas')
    record = {'id': 'pending-step', 'execution_id': 'pending-owner', 'step_key': 'test',
              'agent_id': task.agent_id, 'status': 'RUNNING', 'task_run_id': task.run_id,
              'input_data': None, 'output_data': None, 'input_tokens': 0, 'output_tokens': 0,
              'cost_usd': 0.0, 'started_at': None, 'completed_at': None}
    assert not admit_step(db, task, record)
    assert db.get_task_run(task.run_id) is None
    assert begin_resource_dispatch(db, workflow, 'pending-owner', key)
    assert admit_step(db, task, record)
    assert db.get_task_run(task.run_id) is not None


def test_pre_dispatch_activation_and_expiration_are_mutually_exclusive(access_lab):
    db, _, _ = access_lab
    db.update_workflow('atlas_engineering_workflow', definition_json='{"lock_key":"recovery-resource","steps":[]}')
    workflow, key = _claim_recoverable(db, 'racing-owner')
    with db._get_connection() as con:
        deadline = con.execute('SELECT pre_dispatch_until FROM workflow_resource_locks').fetchone()[0]
    barrier = Barrier(2)

    def activate():
        barrier.wait(timeout=10)
        return begin_resource_dispatch(db, workflow, 'racing-owner', key, now=deadline - 1)

    def reap():
        barrier.wait(timeout=10)
        lease_webhook_offers(db, now=deadline + 1)

    with ThreadPoolExecutor(max_workers=2) as workers:
        activated, reaped = workers.submit(activate), workers.submit(reap)
        won = activated.result(timeout=10)
        reaped.result(timeout=10)
    run = db.get_workflow_execution('racing-owner')
    with db._get_connection() as con:
        lock = con.execute('SELECT pre_dispatch_until FROM workflow_resource_locks').fetchone()
    if won:
        assert run.status == 'RUNNING' and lock is not None and lock['pre_dispatch_until'] is None
    else:
        assert run.status == 'FAILED' and lock is None


def test_existing_resource_lock_schema_cannot_gain_pre_dispatch_authority(tmp_path):
    with sqlite3.connect(tmp_path / 'legacy-lock.sqlite') as con:
        con.execute("""CREATE TABLE workflow_resource_locks (
            organization_id TEXT NOT NULL, department_id TEXT NOT NULL, resource_key TEXT NOT NULL,
            execution_id TEXT NOT NULL UNIQUE, paused_clean INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(organization_id,department_id,resource_key))""")
        con.execute("INSERT INTO workflow_resource_locks VALUES ('org','dept','resource','legacy-owner',0)")
        initialize(con)
        assert con.execute('SELECT pre_dispatch_until FROM workflow_resource_locks').fetchone() == (None,)
