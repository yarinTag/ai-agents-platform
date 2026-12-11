"""Exercise a real scheduled slot using the disposable RabbitMQ CI service."""
import asyncio
import json
import os
from datetime import datetime
from urllib.parse import urlsplit

import pytest

from backend.queue.broker import DLQ_QUEUE_NAME, QUEUE_WORKFLOW_EXECUTION, MessageBroker
from backend.queue.publisher import TaskQueuePublisher
from backend.queue.worker import QueueWorkerDaemon
from backend.scheduler.engine import CronSchedulerEngine
from poc.tests.test_access_policy import access_lab, headers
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


@pytest.mark.asyncio
async def test_workflow_cron_runs_once_through_rabbitmq(access_lab, monkeypatch, tmp_path):
    url = os.getenv('WORKFLOW_CRON_TEST_AMQP_URL')
    if not url:
        pytest.skip('Requires the disposable RabbitMQ service.')
    address = urlsplit(url)
    assert (address.scheme, address.hostname, address.path) == ('amqp', '127.0.0.1', '/cron_acceptance')
    monkeypatch.setenv('PLATFORM_QUEUE_MODE', 'rabbitmq')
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
