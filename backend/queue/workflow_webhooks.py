"""Recover and publish debounced webhook offers using the queue worker."""
import asyncio
import logging

from storage.workflow_resource_locks import confirm_offer, lease_webhook_offers
from .publisher import TaskQueuePublisher

logger = logging.getLogger(__name__)


async def _publish(db, publisher, offer):
    try:
        await asyncio.wait_for(publisher.publish_workflow_execution(workflow_id=offer['workflow_id'],
            execution_id=offer['execution_id'], trigger_type='WEBHOOK', department_id=offer['department_id'],
            org_id=offer['organization_id'], require_durable=True), timeout=10)
    except Exception:
        logger.warning('Webhook delivery %s remains pending', offer['execution_id'])
    else:
        await asyncio.to_thread(confirm_offer, db, offer)


async def publish_pending_webhooks(worker):
    publisher = TaskQueuePublisher(worker.broker)
    while worker.is_running:
        try:
            offers = await asyncio.to_thread(lease_webhook_offers, worker.db_manager)
            await asyncio.gather(*(_publish(worker.db_manager, publisher, offer) for offer in offers))
        except Exception:
            logger.exception('Workflow webhook publication poll failed')
        await asyncio.sleep(1)
