"""Reconcile one leased workflow publication per tick under its original initiator."""
import asyncio
import logging
import time

from integrations.identity_proofs import InvalidProof
from integrations.tool_definitions import ToolAccessError
from storage import workflow_impact_scans
from workflows.impact_reconciliation import ImpactScopeDenied, reconcile_publication, reconciliation_scope
from workflows.impact_tracker import due_publications

logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 60


def _scan(db, lease, stopped):
    def scoped(discover):
        if stopped():
            raise workflow_impact_scans.ImpactLeaseLost('The impact scheduler is stopping.')
        with db._get_connection() as conn:
            workflow_impact_scans.require_current(conn, lease, int(time.time()))
        return reconciliation_scope(db, lease.organization_id, lease.execution_id, lease.evidence_id,
                                    lease.initiator_id, check_revert=discover, scheduled=True)

    def settle(conn):
        if stopped():
            raise workflow_impact_scans.ImpactLeaseLost('The impact scheduler is stopping.')
        workflow_impact_scans.settle(conn, lease, int(time.time()))

    discover = True
    try:
        scoped(discover)
    except ImpactScopeDenied:
        # Viewing the PR can remain authorized when repository history is denied.
        discover = False
    return reconcile_publication(db, lambda: scoped(discover), discover=discover, settle=settle)


def poll_once(db, *, stopped=lambda: False):
    for candidate in due_publications(db, int(time.time())):
        if stopped():
            return False
        lease = workflow_impact_scans.claim(db, candidate, int(time.time()))
        if lease is None:
            continue
        try:
            _scan(db, lease, stopped)
        except workflow_impact_scans.ImpactLeaseLost:
            pass
        except (ImpactScopeDenied, ToolAccessError, InvalidProof):
            with db._get_connection() as conn:
                try:
                    workflow_impact_scans.settle(conn, lease, int(time.time()), retry=True)
                except workflow_impact_scans.ImpactLeaseLost:
                    pass
        return True
    return False


async def run(db, stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(poll_once, db, stopped=stop.is_set)
        except Exception:
            logger.warning('Scheduled workflow impact reconciliation is temporarily unavailable.')
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_SECONDS)
        except TimeoutError:
            continue
