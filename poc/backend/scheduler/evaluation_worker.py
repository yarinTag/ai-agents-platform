"""Poll opted-in production samples under the captured personal execution authority."""
import asyncio
import logging
import time

from integrations.tool_definitions import ToolAccessError
from integrations.tool_scopes import execution_context
from storage import workflow_evaluation_jobs as jobs
from storage import workflow_online_evaluations as journal
from workflows.evaluator import evaluate_one, evidence, judge_selection
from workflows.settings import settings_for_workflow
from ..security.identity import Actor, LEVELS
from ..security.resource_access import Resources

logger = logging.getLogger(__name__)
POLL_SECONDS = 30


def _authorized(db, job):
    user_id, organization, department = (job[key] for key in ('initiator_id', 'organization_id', 'department_id'))
    user = db.get_user(user_id)
    if not user or user.status != 'ACTIVE' or user.organization_id != organization:
        return False
    membership = next((item for item in db.get_user_departments(user_id)
        if item['organization_id'] == organization and item['department_id'] == department), {})
    rank = 4 if user.role == 'ORG_ADMIN' else min(LEVELS.get(user.role, 0), LEVELS.get(membership.get('department_role'), 0))
    if rank < 2:
        return False
    context = execution_context(db, job['execution_id']) or {}
    if (context.get('initiator_id'), context.get('organization_id'), context.get('department_id'),
            context.get('workflow_revision')) != (user_id, organization, department, job['workflow_revision']):
        return False
    workflow = db.get_workflow(job['workflow_id'])
    if not workflow or (workflow.organization_id, workflow.department_id) != (organization, department):
        return False
    rubric = settings_for_workflow(workflow).online_evaluation
    if rubric is None or rubric.digest != job['rubric_sha256'] or not rubric.samples_run(job['execution_id']):
        return False
    actor = Actor(db, organization, user_id, user.role, {department: rank}, department)
    return Resources(actor).allows('execution', job['execution_id'], 2)


def poll_once(db, runtime, *, stopped=lambda: False):
    if stopped():
        return False
    job = jobs.claim(db, int(time.time()))
    if job is None:
        return False

    def still_authorized():
        if stopped() or not jobs.current(db, job, int(time.time())):
            return False
        try:
            return _authorized(db, job)
        except (ToolAccessError, TypeError, ValueError, KeyError, AttributeError):
            return False

    def finish(outcome, defer=False):
        jobs.finish(db, job, int(time.time()), outcome, defer=defer)

    if not still_authorized():
        finish('ineligible', defer=stopped())
        return True
    try:
        prepared = evidence(db, job)
    except (TypeError, ValueError, KeyError):
        finish('ineligible')
        return True
    try:
        selected, price = judge_selection(runtime, job['organization_id'])
    except (TypeError, ValueError, KeyError, AttributeError):
        finish('judge_configuration_unavailable', defer=True)
        return True
    outcome = evaluate_one(db, runtime, job, prepared, selected, price, job['initiator_id'], still_authorized)
    finish(outcome, defer=journal.may_retry(db, job, selected) or stopped())
    return True


async def run(db, runtime, stop):
    while not stop.is_set():
        try:
            await asyncio.to_thread(poll_once, db, runtime, stopped=stop.is_set)
        except Exception:
            logger.warning('Scheduled workflow evaluation is temporarily unavailable.')
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            continue
