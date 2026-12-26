"""Opt-in bounded polling of independent recovery evidence."""
import asyncio
import logging
import os
import sqlite3

from storage.workflow_interruption import (
    interruption_candidates, prepare_automatic_recovery, settle_automatic_recovery,
)
from workflows.interruption_monitor import load_monitor
from cryptography.exceptions import InvalidSignature

logger = logging.getLogger(__name__)
POLL_SECONDS = 60
CONFIG_ENV = 'PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG'


def configured():
    return bool(os.environ.get(CONFIG_ENV))


def poll_once(db, client, after='', *, stopped=lambda: False):
    candidates = interruption_candidates(db, after)
    for execution in candidates:
        if stopped():
            return after
        after = execution
        try:
            proposal = prepare_automatic_recovery(db, execution, client.installation)
            receipt = client.observe(proposal)
            settle_automatic_recovery(db, proposal, client.public_key, receipt, stopped=stopped)
        except sqlite3.DatabaseError:
            logger.warning('Workflow interruption settlement storage is temporarily unavailable.')
        except (InvalidSignature, ValueError, OSError):
            # No proof, changed state or unavailable evidence leaves the lock intact.
            continue
    return '' if len(candidates) < 4 else after


async def run(db, stop):
    after = ''
    while not stop.is_set():
        try:
            config = os.environ.get(CONFIG_ENV)
            if not config:
                return
            client = await asyncio.to_thread(load_monitor, config)
            after = await asyncio.to_thread(poll_once, db, client, after, stopped=stop.is_set)
        except Exception:
            logger.warning('Workflow interruption recovery is temporarily unavailable.')
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            continue
