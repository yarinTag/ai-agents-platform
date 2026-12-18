"""Optional step failure and fresh attempts after confirmed retryable exits."""
import time
from dataclasses import replace

from integrations.tool_definitions import ToolAccessError
from integrations.tool_scopes import execution_context, require_initiator
from .cancellation import cancellation_requested, stopped_before_start
from .script_attempts import image_digest, script_attempt_evidence, source_digest
from .script_config import checkout_input, script_configuration

_ACTIONS = {'workspace', 'shared_workspace', 'channel_action', 'human_approval', 'dag_approval', 'pr_write_approval',
            'open_pr_source', 'discover_open_prs_author', 'required_outcome', 'reviewerAgentId'}


def attempt_options(raw):
    retries = raw.get('max_retries', 0)
    backoff = raw.get('retry_backoff_seconds', 0)
    optional = raw.get('allow_failure', False)
    if (type(retries) is not int or not 0 <= retries <= 3 or type(backoff) is not int or not 0 <= backoff <= 60
            or type(optional) is not bool or backoff and not retries):
        raise ValueError('Invalid workflow step retry or allow_failure configuration.')
    return {'max_retries': retries, 'retry_backoff_seconds': backoff, 'allow_failure': optional}


def validate_attempt_scope(step, settings, shared, workflow_connectors):
    if not (step.max_retries or step.allow_failure):
        return
    if step.type == 'script.run' and not shared:
        script_configuration(step)
        return
    backend = step.params.get('execution_backend', (settings or {}).get('execution_backend', 'direct_api'))
    if (shared or workflow_connectors or step.mcp_servers or step.type is not None
            or backend != 'direct_api' or _ACTIONS.intersection(step.params)):
        raise ValueError('Step retries and allow_failure require an ordinary Direct API step without external effects.')


def confirmed_initial_rate_limit(exit_code, events):
    return exit_code == 0 and any(
        event.get('type') == 'result' and event.get('retryable_failure') == 'first_request_rate_limit'
        and event.get('is_error') is True for event in events if isinstance(event, dict)
    )


def _retry_evidence(db, step, execution_id, task_id):
    if step.type == 'script.run':
        with db._get_connection() as conn:
            evidence = script_attempt_evidence(conn, step, execution_id, task_id, 'FAILED')
        if evidence is None:
            return None
    else:
        task = db.get_task_run(task_id)
        if not task or not confirmed_initial_rate_limit(task.exit_code, task.events):
            return None
        evidence = {}
    execution = db.get_workflow_execution(execution_id)
    if not execution or execution.status != 'RUNNING':
        return None
    workflow = db.get_workflow(execution.workflow_id)
    context = execution_context(db, execution_id)
    if (not context or not workflow or context.get('workflow_revision') != workflow.revision
            or context.get('organization_id') != workflow.organization_id or workflow.department_id != execution.department_id):
        return None
    try:
        require_initiator(db, context.get('initiator_id'), workflow.organization_id, execution.department_id)
        if step.type == 'script.run':
            from .repo_sandbox import sandbox_image
            if image_digest(sandbox_image()) != evidence['image_sha256']:
                return None
            source = checkout_input(step)
            if source:
                from integrations.git_clone_step import authorize_sources
                from .git_clone_runner import read_checkout
                producer, repositories, commits = read_checkout(db, execution_id, source.step)
                authorize_sources(db, execution_id, producer, repositories)
                authorize_sources(db, execution_id, step, repositories)
                if source_digest(commits) != evidence['source_sha256']:
                    return None
            else:
                from integrations.repo_workspace import authorize_workspace, workspace_configuration
                authorize_workspace(db, execution_id, step, workspace_configuration(step))
    except ToolAccessError:
        return None
    if execution.department_id and not db.check_department_budget(execution.department_id).get('allowed', False):
        return None
    return evidence


def execute_attempts(db, step, execution_id, run):
    totals = [0, 0, 0.0]
    retry_source = None
    for attempt in range(step.max_retries + 1):
        result = run(attempt, retry_source)
        for index, value in enumerate((result.input_tokens, result.output_tokens, result.cost_usd)):
            totals[index] += value
        if result.status != 'FAILED' or attempt == step.max_retries:
            break
        evidence = _retry_evidence(db, step, execution_id, result.task_run_id)
        if evidence is None:
            break
        deadline = time.monotonic() + step.retry_backoff_seconds
        while time.monotonic() < deadline and not cancellation_requested(db, execution_id):
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        if cancellation_requested(db, execution_id):
            result = stopped_before_start(step)
            break
        if _retry_evidence(db, step, execution_id, result.task_run_id) != evidence:
            break
        retry_source = evidence
    return replace(result, input_tokens=totals[0], output_tokens=totals[1], cost_usd=totals[2])
