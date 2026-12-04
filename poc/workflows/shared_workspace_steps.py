"""Run-local edit, verify and publish adapter for the shared workspace DAG."""
import time

from runtime.claude_hosted.attempt import HostedWorkspaceAttempt
from runtime.claude_hosted.shared_policy import SharedHostedBinding
from runtime.models import TaskStatus
from storage.shared_workspace_publication import WorkspacePublication
from storage.shared_workspace_docker import WorkspaceDockerJournal
from storage.shared_workflow_runs import finish_shared_task

from integrations.shared_workspace_publish import publish_shared_workspace
from integrations.shared_workspace_verification import VerificationResult, abort_verifications, verify_workspace
from .settings import settings_for_workflow
from .backend_policy import step_backend
from .shared_workspace_command import SharedVerificationCommand


def _verify_command(controller, step, run, execution_id, argv):
    organization_id = run.organization_id
    execution = controller.db.get_workflow_execution(execution_id)
    settings = settings_for_workflow(controller.db.get_workflow(execution.workflow_id))
    command = None

    def authorize():
        current = controller.db.get_task_run(run.run_id)
        if not current or current.status != TaskStatus.RUNNING:
            raise ValueError('Shared command verification task is no longer running.')
        controller._authorized(execution_id, organization_id, verifier=step.key)

    def launch(claim):
        nonlocal command
        command = SharedVerificationCommand(
            claim, argv, settings.machine_size,
            time.monotonic() + min(max(step.timeout_seconds, 1), 1800), authorize,
            journal=WorkspaceDockerJournal(controller.db, claim),
        )
        return command.launch()

    def stopped(claim):
        return command is not None and command.stopped(claim)

    try:
        code = verify_workspace(controller, execution_id, organization_id, step.key, run.run_id,
                                launch=launch, wait=lambda handle: VerificationResult(handle.wait()),
                                stopped=stopped)
    except Exception:
        if command is not None and command.cleanup_confirmed:
            abort_verifications(controller, execution_id, organization_id, stopped=stopped)
        raise
    return finish_shared_task(controller.db, run,
                              error=f'Verification command exited with status {code}.' if code else None,
                              exit_code=code)


def execute_shared_step(controller, runtime, step, run, execution_id, prompt):
    """Use only the leased checkout or the exact reserved verifier copy."""
    organization_id = run.organization_id
    role = step.params['shared_workspace']['role']
    if role == 'publish':
        receipt = publish_shared_workspace(controller, execution_id, organization_id, step.key, run.run_id,
                                           approval_step=step.params['shared_workspace'].get('approval_step'))
        result = f'Draft pull request for human review: {receipt["pull_request_url"]}'
        return WorkspacePublication(controller.db).complete_publisher(run, execution_id, result)
    if role == 'verify' and step.params['shared_workspace'].get('command'):
        return _verify_command(controller, step, run, execution_id, step.params['shared_workspace']['command'])

    execution = controller.db.get_workflow_execution(execution_id)
    settings = settings_for_workflow(controller.db.get_workflow(execution.workflow_id))
    backend = step_backend(settings, step).value
    attempt = None
    result = None

    def launch(claim):
        nonlocal attempt, result
        if backend == 'direct_api':
            from .shared_workspace_direct import DirectWorkspaceDispatch
            attempt = DirectWorkspaceDispatch(controller, runtime, step, run, claim, prompt)
            result = attempt.execute()
            return result
        if backend != 'claude_code':
            raise ValueError('Unsupported shared workspace execution backend.')
        binding = SharedHostedBinding(role, claim.generation, getattr(claim, 'receipt_id', None))
        attempt = HostedWorkspaceAttempt(execution_id, organization_id, run.run_id, binding,
                                         WorkspaceDockerJournal(controller.db, claim))
        result = runtime.execute_shared_workspace_task(attempt, prompt)
        return result

    def stopped(claim):
        return attempt is not None and attempt.stopped(claim)

    if role == 'edit':
        controller.prepare(execution_id, organization_id)
        writer = controller.start_writer(execution_id, organization_id, run.run_id, launch=launch)
        if result.status == TaskStatus.COMPLETED:
            controller.freeze_writer(writer, stopped=stopped)
        else:
            controller.finish_writer(writer, stopped=stopped)
        return result

    if role != 'verify':
        raise ValueError('Unknown shared workspace role.')

    def wait(finished):
        exit_code = attempt.exit_code if backend == 'claude_code' else finished.exit_code
        if exit_code is None or (exit_code == 0 and finished.status != TaskStatus.COMPLETED):
            return None  # A host or policy failure cannot become a passing process receipt.
        return VerificationResult(exit_code)

    verify_workspace(controller, execution_id, organization_id, step.key, run.run_id,
                     launch=launch, wait=wait, stopped=stopped)
    return result


def close_shared_execution(controller, execution_id, organization_id, *, require_publication):
    """Keep unresolved mounts fenced and require durable PR evidence for success."""
    row = controller.store.get(execution_id, organization_id)
    if row is not None:
        # Normal dispatch cleared its lease with exact process evidence. A
        # leftover lease requires reconciliation rather than guessed stop proof.
        controller.release(execution_id, organization_id, stopped=lambda claim: False)
    if require_publication:
        intent = WorkspacePublication(controller.db).get(execution_id, organization_id)
        if not intent or intent['state'] != 'PR_CONFIRMED':
            raise ValueError('Shared workflow ended without a confirmed Draft PR receipt.')
