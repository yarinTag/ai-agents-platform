"""Exercise scheduled slots and resource-scoped webhooks with real RabbitMQ."""
import asyncio
import json
import os
import time
from datetime import datetime
from urllib.parse import urlsplit

import aio_pika
import pytest

from backend.queue.broker import DLQ_QUEUE_NAME, QUEUE_WORKFLOW_EXECUTION, MessageBroker
from backend.queue.publisher import TaskQueuePublisher
from backend.queue.worker import QueueWorkerDaemon
from backend.scheduler.engine import CronSchedulerEngine
from backend.dependencies import get_workflow_engine
from poc.tests.test_access_policy import access_lab, headers
from storage.workflow_resource_locks import claim_webhook, confirm_offer, lease_webhook_offers
from workflows.engine import WorkflowEngine
from workflows.sandbox import SandboxManager


def _get_publication(db, workflow_id):
    with db._get_connection() as connection:
        return connection.execute(
            """SELECT execution_id, scheduled_at, next_publish_at
               FROM workflow_schedule_deliveries WHERE workflow_id=?""", (workflow_id,),
        ).fetchone()


async def _wait_for_publication(db, workflow_id):
    while True:
        receipt = _get_publication(db, workflow_id)
        if receipt and receipt['next_publish_at'] is None:
            return receipt
        await asyncio.sleep(0.1)


async def _wait_for_worker(db, broker, worker, execution_id):
    while True:
        assert worker.is_running
        execution = db.get_workflow_execution(execution_id)
        assert execution.status not in ('FAILED', 'CANCELLED'), execution.error_message
        stats = await broker.get_queue_stats()
        if (execution.status == 'COMPLETED' and not worker.active_tasks_count
                and stats['queues'][QUEUE_WORKFLOW_EXECUTION] == 0):
            return execution
        await asyncio.sleep(0.1)


@pytest.fixture
def rabbitmq_url(monkeypatch):
    url = os.getenv('WORKFLOW_CRON_TEST_AMQP_URL')
    if not url:
        pytest.skip('Requires the disposable RabbitMQ service.')
    address = urlsplit(url)
    assert (address.scheme, address.hostname, address.path) == ('amqp', '127.0.0.1', '/cron_acceptance')
    monkeypatch.setenv('PLATFORM_QUEUE_MODE', 'rabbitmq')
    return url


@pytest.mark.asyncio
async def test_workflow_cron_runs_once_through_rabbitmq(access_lab, rabbitmq_url, tmp_path):
    url = rabbitmq_url
    db, client, actors = access_lab
    manager_headers = headers(actors['atlas', 'MANAGER'])
    workflow = db.update_workflow(
        'atlas_engineering_workflow', is_active=True, cron_expression='* * * * *',
        definition_json=json.dumps({'steps': [{
            'key': 'conditional', 'name': 'Conditional step', 'agent_id': 'atlas_engineering_agent',
            'prompt_template': 'This branch requires an explicit input.',
            'condition': 'trigger.run_agent == true',
        }]}),
    )
    schedule_path = f'/api/v1/workflows/{workflow.id}/schedule'
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    broker, worker_broker = MessageBroker(url), MessageBroker(url)
    publisher = TaskQueuePublisher(broker)
    scheduler = CronSchedulerEngine(db, None, poll_interval_seconds=0.2,
                                    resolve_workflow_publisher=lambda: publisher)
    worker = QueueWorkerDaemon(broker=worker_broker, db_manager=db, workflow_engine=engine)

    try:
        await broker.connect()
        assert not broker.is_fallback
        enabled = client.put(schedule_path, headers=manager_headers,
                             json={'enabled': True, 'expected_revision': workflow.revision})
        assert enabled.status_code == 200, enabled.text
        slot = enabled.json()['next_run_at']
        scheduler.start()
        receipt = await asyncio.wait_for(_wait_for_publication(db, workflow.id), timeout=75)
        await scheduler.stop()
        assert receipt['scheduled_at'] == slot
        execution_id = receipt['execution_id']
        assert db.get_workflow_execution(execution_id).status == 'QUEUED'
        assert (await broker.get_queue_stats())['queues'][QUEUE_WORKFLOW_EXECUTION] == 1

        # A consumer connection can disappear after receiving the message but
        # before claiming the execution. The broker must redeliver its bytes.
        async with await aio_pika.connect(url) as interrupted:
            channel = await interrupted.channel()
            queue = await channel.declare_queue(QUEUE_WORKFLOW_EXECUTION, passive=True)
            delivery = await queue.get(fail=True, no_ack=False)
            assert json.loads(delivery.body)['execution_id'] == execution_id
            assert not delivery.processed
            assert db.get_workflow_execution(execution_id).status == 'QUEUED'
            assert not list(sandbox.base_dir.iterdir())
        async with asyncio.timeout(5):
            while (await broker.get_queue_stats())['queues'][QUEUE_WORKFLOW_EXECUTION] != 1:
                await asyncio.sleep(0.05)

        # A confirmed delivery can be repeated after interruption before recording its confirmation.
        await publisher.publish_workflow_execution(
            workflow.id, execution_id, trigger_type='CRON',
            department_id=workflow.department_id, org_id=workflow.organization_id,
        )
        assert (await broker.get_queue_stats())['queues'][QUEUE_WORKFLOW_EXECUTION] == 2
        await worker.start()
        execution = await asyncio.wait_for(_wait_for_worker(db, broker, worker, execution_id), timeout=12)
    finally:
        await scheduler.stop()
        await worker.stop()
        await worker_broker.disconnect()
        try:
            if broker.is_connected:
                final_queues = (await broker.get_queue_stats())['queues']
        finally:
            await broker.disconnect()

    assert final_queues[QUEUE_WORKFLOW_EXECUTION] == final_queues[DLQ_QUEUE_NAME] == 0
    assert execution.trigger_type == 'CRON'
    assert json.loads(execution.trigger_payload) == {'scheduled_at': slot}
    assert [row.id for row in db.list_workflow_executions(workflow_id=workflow.id)] == [execution_id]
    schedule = client.get(schedule_path, headers=manager_headers).json()
    assert schedule['last_slot'] == slot and schedule['last_status'] == 'QUEUED'
    assert datetime.fromisoformat(schedule['next_run_at']) > datetime.fromisoformat(slot)
    detail = client.get(f'/api/v1/workflows/executions/{execution_id}', headers=manager_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()['status'] == 'COMPLETED'
    step, = detail.json()['step_runs']
    assert (step['step_key'], step['status'], step['task_run_id']) == ('conditional', 'SKIPPED', None)


@pytest.mark.asyncio
async def test_webhook_worker_coalesces_input_while_resource_waits_for_approval(access_lab, rabbitmq_url, tmp_path):
    db, client, actors = access_lab
    actor = actors['atlas', 'ORG_ADMIN']
    auth = headers(actor)
    department = 'atlas_engineering'
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    sandbox._docker_available = False
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    client.app.dependency_overrides[get_workflow_engine] = lambda: engine

    lock = {'lock_key': '{{trigger.resource}}', 'debounce_seconds': 1}
    owner = db.create_workflow(id='lock-owner', name='Approval owner', organization_id='atlas',
        department_id=department, definition_json=json.dumps({**lock, 'steps': [{
            'key': 'hold', 'agent_id': 'atlas_engineering_agent',
            'params': {'dag_approval': {'mode': 'CONTINUATION'}},
        }]}))
    held = engine.execute_workflow(owner.id, trigger_payload={'resource': 'shared'},
                                   user_context={'sub': actor.id, 'org_id': actor.organization_id})
    assert held.status == 'WAITING_APPROVAL'
    definition = {**lock, 'steps': [{
        'key': 'stale', 'agent_id': 'atlas_engineering_agent', 'condition': 'trigger.version == 1',
    }]}
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True, definition_json=json.dumps(definition))
    path = f'/api/v1/workflows/webhook/{workflow.webhook_token}'
    first = client.post(path, headers=auth, json={'resource': 'shared', 'version': 1})
    latest = client.post(path, headers=auth, json={'resource': 'shared', 'version': 2})
    independent = client.post(path, headers=auth, json={'resource': 'independent', 'version': 2})
    assert first.status_code == latest.status_code == independent.status_code == 202
    execution_id = first.json()['id']
    assert latest.json()['id'] == execution_id and latest.json()['is_deduplicated']
    assert independent.json()['id'] != execution_id

    broker = MessageBroker(rabbitmq_url)
    worker = QueueWorkerDaemon(broker=broker, db_manager=db, workflow_engine=engine)
    try:
        await broker.connect()
        await TaskQueuePublisher(broker).publish_workflow_execution(
            owner.id, held.id, trigger_type='MANUAL', department_id=department, org_id='atlas',
        )
        await worker.start()
        assert not broker.is_fallback
        await asyncio.wait_for(_wait_for_worker(db, broker, worker, independent.json()['id']), timeout=12)
        assert db.get_workflow_execution(execution_id).status == 'QUEUED'
        assert db.get_workflow_execution(held.id).status == 'WAITING_APPROVAL'

        approvals = '/api/v1/workflows/dag-approvals'
        scope = {'department_id': department, 'execution_id': held.id}
        pending, = client.get(approvals, headers=auth, params=scope).json()['items']
        rejected = client.post(f"{approvals}/{pending['id']}/decision", headers=auth, params=scope,
                               json={'approve': False})
        assert rejected.status_code == 200, rejected.text
        completed = await asyncio.wait_for(_wait_for_worker(db, broker, worker, execution_id), timeout=12)
        assert json.loads(completed.trigger_payload) == {'resource': 'shared', 'version': 2}
        assert (await broker.get_queue_stats())['queues'][DLQ_QUEUE_NAME] == 0
    finally:
        await worker.stop()
        await broker.disconnect()

    with db._get_connection() as connection:
        owner_steps = connection.execute('SELECT status,task_run_id FROM workflow_step_runs WHERE execution_id=?',
                                         (held.id,)).fetchall()
        assert len(owner_steps) == 1
        step, = connection.execute('SELECT status,task_run_id FROM workflow_step_runs WHERE execution_id=?',
                                   (execution_id,)).fetchall()
        assert (step['status'], step['task_run_id']) == ('SKIPPED', None)
        assert not connection.execute('SELECT 1 FROM workflow_resource_locks').fetchone()
    assert {run.id for run in db.list_workflow_executions(workflow_id=workflow.id)} == {
        execution_id, independent.json()['id'],
    }


@pytest.mark.asyncio
async def test_webhook_recovers_disconnected_consumer_before_resource_dispatch(access_lab, rabbitmq_url, tmp_path):
    db, client, actors = access_lab
    auth = headers(actors['atlas', 'ORG_ADMIN'])
    workflow = db.update_workflow('atlas_engineering_workflow', is_active=True,
        definition_json=json.dumps({'lock_key': '{{trigger.resource}}', 'steps': []}))
    path = f'/api/v1/workflows/webhook/{workflow.webhook_token}'
    sandbox = SandboxManager(str(tmp_path / 'sandbox'))
    engine = WorkflowEngine(db, sandbox_manager=sandbox)
    client.app.dependency_overrides[get_workflow_engine] = lambda: engine
    first = client.post(path, headers=auth, json={'resource': 'shared'})
    assert first.status_code == 202, first.text
    interrupted_id = first.json()['id']
    broker = MessageBroker(rabbitmq_url)
    worker = QueueWorkerDaemon(broker=broker, db_manager=db, workflow_engine=engine)
    try:
        await broker.connect()
        offer, = lease_webhook_offers(db)
        await TaskQueuePublisher(broker).publish_workflow_execution(workflow.id, interrupted_id,
            trigger_type='WEBHOOK', department_id=workflow.department_id, org_id=workflow.organization_id,
            require_durable=True)
        confirm_offer(db, offer)
        async with await aio_pika.connect(rabbitmq_url) as interrupted:
            channel = await interrupted.channel()
            queue = await channel.declare_queue(QUEUE_WORKFLOW_EXECUTION, passive=True)
            delivery = await queue.get(fail=True, no_ack=False)
            assert json.loads(delivery.body)['execution_id'] == interrupted_id
            assert claim_webhook(db, workflow, interrupted_id) == {'resource': 'shared'}
            assert db.get_workflow_execution(interrupted_id).status == 'RUNNING'
            assert not delivery.processed and not list(sandbox.base_dir.iterdir())
        # Advance only the unused claim deadline in this isolated database.
        with db._get_connection() as con:
            con.execute('UPDATE workflow_resource_locks SET pre_dispatch_until=? WHERE execution_id=?',
                        (time.time() - 1, interrupted_id))
        second = client.post(path, headers=auth, json={'resource': 'shared'})
        assert second.status_code == 202 and second.json()['id'] != interrupted_id
        successor = second.json()['id']
        await worker.start()
        await asyncio.wait_for(_wait_for_worker(db, broker, worker, successor), timeout=12)
        retired = db.get_workflow_execution(interrupted_id)
        assert retired.status == 'FAILED' and retired.sandbox_path is None
        assert retired.error_message == 'Workflow resource admission expired before dispatch.'
        with db._get_connection() as con:
            assert not con.execute('SELECT 1 FROM workflow_step_runs WHERE execution_id=?', (interrupted_id,)).fetchone()
            assert not con.execute('SELECT 1 FROM workflow_resource_locks').fetchone()
        assert (await broker.get_queue_stats())['queues'][DLQ_QUEUE_NAME] == 0
    finally:
        await worker.stop()
        await broker.disconnect()
