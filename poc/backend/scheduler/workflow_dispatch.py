"""Poll durable workflow schedules and transfer receipts to RabbitMQ."""
import asyncio
import logging
from datetime import datetime, timezone

from storage.workflow_schedule import lease_publications, publication_confirmed, reserve_due
from .expressions import calculate_next_run

logger = logging.getLogger(__name__)


async def poll_due_workflows(db, publisher, *, now=None):
    now = now or datetime.now(timezone.utc)
    await asyncio.to_thread(reserve_due, db, now, calculate_next_run)
    deliveries = await asyncio.to_thread(lease_publications, db, now)
    await asyncio.gather(*(_publish(db, publisher, delivery) for delivery in deliveries))


async def _publish(db, publisher, delivery):
    try:
        await asyncio.wait_for(publisher.publish_workflow_execution(
            workflow_id=delivery.workflow_id, execution_id=delivery.execution_id,
            trigger_type='CRON', department_id=delivery.department_id,
            org_id=delivery.organization_id), timeout=10)
    except Exception:
        logger.warning('Workflow schedule delivery %s remains pending', delivery.execution_id)
    else:
        await asyncio.to_thread(publication_confirmed, db, delivery)
