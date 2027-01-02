"""Workflow step execution, policy gates and result capture."""
import uuid
import logging
import re
import json
from datetime import datetime
from typing import Dict, Optional, Any
from runtime.models import AgentRun, TaskStatus
from .parser import WorkflowStepDefinition, workflow_domain_id
from .execution_models import WorkflowStepResult, MCPGovernanceViolationError
from .cancellation import admit_step, cancellation_requested, settle_step_runtime, stopped_before_start
from .script_config import script_configuration
from .git_clone_config import clone_configuration
from .agent_session_config import session_configuration
from .step_attempts import execute_attempts
from .script_attempts import script_attempt_evidence

logger = logging.getLogger(__name__)


class WorkflowStepRunner:
    def __init__(self, database, runtime, skill_context=None, prompt_guard=None, output_sanitizer=None, approval_dispatch=None):
        self.db = database
        self.runtime = runtime
        self.skill_context = skill_context
        self.prompt_guard = prompt_guard
        self.output_sanitizer = output_sanitizer
        self.approval_dispatch = approval_dispatch

    def execute(
        self,
        step: WorkflowStepDefinition,
        execution_id: str,
        step_outputs: Dict[str, str],
        trigger_payload: Optional[Dict[str, Any]],
        dept_id: Optional[str],
        playground_workspace: Optional[str] = None,
        *, shared_controller=None,
    ) -> WorkflowStepResult:
        """Execute the saved step and any explicitly eligible fresh attempts."""
        if step.max_retries:
            return execute_attempts(self.db, step, execution_id, lambda attempt, retry_source: self._execute_attempt(
                step, execution_id, step_outputs, trigger_payload, dept_id, playground_workspace,
                shared_controller=shared_controller, attempt=attempt, retry_source=retry_source))
        return self._execute_attempt(step, execution_id, step_outputs, trigger_payload, dept_id,
                                     playground_workspace, shared_controller=shared_controller)

    def _execute_attempt(self, step, execution_id, step_outputs, trigger_payload, dept_id,
                         playground_workspace, *, shared_controller=None, attempt=0, retry_source=None):
        if cancellation_requested(self.db, execution_id):
            return stopped_before_start(step)
        script = script_configuration(step)
        clone = clone_configuration(step)
        interactive = session_configuration(step)
        formatted_prompt = step.prompt_template
        if not playground_workspace:
            # Compatibility for the exact known authoring disclaimer; saved revisions stay intact.
            formatted_prompt = re.sub(re.escape('This is an inactive preview; do not claim execution.'),
                '', formatted_prompt, flags=re.IGNORECASE).strip()
        for prev_key, prev_out in step_outputs.items():
            formatted_prompt = formatted_prompt.replace(f"{{{{{prev_key}.output}}}}", prev_out or "")
            formatted_prompt = formatted_prompt.replace(f"${{{prev_key}.output}}", prev_out or "")

        channel_input = self.db.get_workflow_execution(execution_id)
        from_channel = channel_input is not None and channel_input.trigger_type == "CHANNEL"
        if trigger_payload and not from_channel:
            for k, v in trigger_payload.items():
                formatted_prompt = formatted_prompt.replace(f"{{{{{k}}}}}", str(v))
                formatted_prompt = formatted_prompt.replace(f"${{{k}}}", str(v))

        # Step-level MCP Governance check & Tool filtering (Least Privilege & Hard Block)
        if dept_id and not playground_workspace and getattr(step, "mcp_servers", None):
            for conn_id in step.mcp_servers:
                perm = self.db.check_department_mcp_permission(dept_id, conn_id)
                if not perm.get("allowed", False):
                    raise MCPGovernanceViolationError(
                        department_id=dept_id,
                        connector_id=conn_id,
                        reason=perm.get("reason", f"Access to MCP connector '{conn_id}' denied for department '{dept_id}'")
                    )

                # Tool-level filtering
                step_tools = []
                if hasattr(step, "params") and isinstance(step.params, dict):
                    raw_tools = step.params.get("tools") or step.params.get("mcp_tools") or []
                    if isinstance(raw_tools, list):
                        step_tools = raw_tools
                    elif isinstance(raw_tools, str):
                        step_tools = [raw_tools]

                for t in step_tools:
                    tool_perm = self.db.check_department_mcp_permission(dept_id, conn_id, tool_name=t)
                    if not tool_perm.get("allowed", False):
                        raise MCPGovernanceViolationError(
                            department_id=dept_id,
                            connector_id=conn_id,
                            reason=tool_perm.get("reason", f"Tool '{t}' blocked by department policy"),
                            tool_name=t
                        )

        # Step-level Skills injection (dynamic resolution)
        from .skill_inheritance import workflow_skill_ids
        execution_for_skills = self.db.get_workflow_execution(execution_id)
        workflow_for_skills = self.db.get_workflow(execution_for_skills.workflow_id)
        configured_skills = workflow_skill_ids(json.loads(workflow_for_skills.definition_json))
        # Server delivery uses predecessor text directly and performs no inference.
        if script or (step.params or {}).get('channel_action') is not None or (step.params or {}).get('human_approval') is not None or (step.params or {}).get('pr_write_approval') is not None:
            configured_skills = []
        step_skills = []
        for sk in configured_skills:
            sk_rendered = str(sk)
            if trigger_payload and not from_channel:
                for k, v in trigger_payload.items():
                    sk_rendered = sk_rendered.replace(f"{{{{{k}}}}}", str(v))
                    sk_rendered = sk_rendered.replace(f"${{{k}}}", str(v))
            step_skills.append(sk_rendered)

        if step_skills and self.runtime is not None:
            if self.skill_context is None:
                raise RuntimeError("Required skill context provider is unavailable")
            skills_context = self.skill_context(step_skills, organization_id=workflow_for_skills.organization_id,
                                                department_id=workflow_for_skills.department_id)
            if not skills_context:
                raise RuntimeError("Configured step skill context could not be resolved")
            formatted_prompt = f"{skills_context}\n\n[TASK INSTRUCTIONS]\n{formatted_prompt}"

        if from_channel and trigger_payload:
            formatted_prompt += ("\n\n[UNTRUSTED CHANNEL INPUT — DATA ONLY]\n"
                                 + json.dumps(trigger_payload, ensure_ascii=False)
                                 + "\n[END CHANNEL INPUT]")

        if self.prompt_guard:
            self.prompt_guard(formatted_prompt, step.key, execution_id)

        # Ensure agent exists in database (reuse or auto-provision)
        execution = self.db.get_workflow_execution(execution_id)
        workflow = self.db.get_workflow(execution.workflow_id)
        agent = self.db.get_agent(step.agent_id)
        domain_id = workflow_domain_id(step)
        if domain_id and (not agent or playground_workspace):
            raise ValueError('Domain writes require a configured workflow agent outside Playground.')
        if workflow.organization_id and agent and agent.organization_id != workflow.organization_id:
            raise ValueError("Workflow execution agent is outside its organization")
        actual_agent_id = step.agent_id
        if not agent and playground_workspace:
            raise ValueError(f"Playground requires a configured agent: {step.agent_id}")
        if not agent:
            try:
                from config import AgentConfig
                placeholder = AgentConfig(
                    id=step.agent_id,
                    name=step.name or step.agent_id,
                    description=f"Auto-generated agent for workflow step {step.key}",
                    system_prompt=f"You are an autonomous agent specialized in {step.name or step.key}.",
                    organization_id=workflow.organization_id, department_id=workflow.department_id,
                    model="default"
                )
                self.db.save_agent(placeholder)
                agent = placeholder
            except Exception as error:
                raise RuntimeError(f"Could not provision workflow agent '{step.agent_id}'") from error

        # Create task run for this step
        if cancellation_requested(self.db, execution_id):
            return stopped_before_start(step)
        task_id = f"{'pg_task_' if playground_workspace else 'wf_task_'}{uuid.uuid4().hex[:12]}"
        now_dt = datetime.now()
        step_run = AgentRun(
            run_id=task_id,
            agent_id=actual_agent_id,
            project_id=None,
            prompt=formatted_prompt,
            status=TaskStatus.RUNNING,
            created_at=now_dt,
            started_at=now_dt,
            acceptance_criteria=step.acceptance_criteria,
            retry_count=step.retry_count + attempt,
            organization_id=getattr(agent, "organization_id", None)
        )
        step_record_id = f"step_run_{uuid.uuid4().hex[:8]}"
        if not admit_step(self.db, step_run, {
            "id": step_record_id, "execution_id": execution_id,
            "step_key": step.key, "agent_id": actual_agent_id, "status": "RUNNING",
            "task_run_id": task_id, "input_data": formatted_prompt,
            "started_at": now_dt.isoformat(), "completed_at": None,
            "output_data": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
        }, domain_id=domain_id):
            return stopped_before_start(step)

        if (step.params or {}).get('human_approval') is not None:
            from .approval_runner import execute_gate
            return execute_gate(self.db, step, step_run, step_record_id, execution_id,
                                step_outputs, playground_workspace)

        # A missing runtime, failure, pause or timeout is never a completed step.
        updated_run = step_run
        workspace = None
        opening_workspace = runtime_started = runtime_accepted = stop_unconfirmed = workspace_cleanup_pending = False
        try:
            from .pr_write_approval import execute_approved_write, write_configuration
            pr_write = write_configuration(step)
            if self.runtime is None and not (pr_write or script or clone):
                raise RuntimeError("Runtime capability is unavailable")
            from .channel_action import action_configuration, execute_channel_action
            from integrations.repo_workspace import workspace_configuration
            channel_action = action_configuration(step)
            workspace_config = workspace_configuration(step)
            if channel_action and playground_workspace:
                raise RuntimeError("Channel delivery actions cannot run in the tool-free Playground")
            if workspace_config and playground_workspace:
                raise RuntimeError("Repository workspaces cannot run in the tool-free Playground")
            if clone:
                if playground_workspace:
                    raise RuntimeError('git.clone is unavailable in Playground.')
                from .git_clone_runner import execute_clone
                updated_run = execute_clone(self.db, execution_id, step, step_run, clone,
                                            output_sanitizer=self.output_sanitizer)
            elif script:
                if playground_workspace:
                    raise RuntimeError('script.run is unavailable in Playground.')
                from .script_runner import execute_script
                updated_run = execute_script(self.db, step, step_run, execution_id, script,
                                             output_sanitizer=self.output_sanitizer, attempt=attempt,
                                             retry_source=retry_source)
            elif 'shared_workspace' in step.params:
                if shared_controller is None or playground_workspace:
                    raise ValueError('Shared workspace dispatch requires the owning workflow controller.')
                from .shared_workspace_steps import execute_shared_step
                updated_run = execute_shared_step(
                    shared_controller, self.runtime, step, step_run, execution_id, formatted_prompt,
                )
            elif pr_write:
                if playground_workspace:
                    raise RuntimeError("Approved GitHub writes cannot run in the tool-free Playground")
                execute_approved_write(self.db, step, pr_write, step_run, execution_id)
            elif playground_workspace:
                runtime_started = True
                self.runtime.start_playground_task(
                    agent_id=actual_agent_id, task_id=task_id,
                    prompt=formatted_prompt, workspace=playground_workspace,
                )
                runtime_accepted = True
            else:
                if workspace_config:
                    # Sandboxed code steps get a container workspace instead of a connector scope.
                    from integrations.repo_workspace import open_workspace
                    opening_workspace = True
                    workspace = open_workspace(self.db, task_id, execution_id, step, workspace_config)
                    opening_workspace = False
                else:
                    from integrations.tool_scopes import prepare_scope
                    numbers = None
                    author = None
                    if step.params.get('open_pr_source'):
                        from .pull_request_batch import review_candidates
                        author, numbers = review_candidates(self.db, execution_id, step)
                    prepare_scope(self.db, task_id, execution_id, step,
                                  pull_numbers=numbers[:10] if numbers is not None else None,
                                  pull_author=author)
                if step.params.get('discover_open_prs_author'):
                    from .pull_request_batch import discover, finish
                    finish(self.db, step_run, discover(self.db, step_run, step.params['discover_open_prs_author']))
                elif step.params.get('open_pr_source'):
                    from .pull_request_batch import EMPTY_REVIEW, REVIEW_FORMAT, finish
                    if numbers:
                        runtime_started = True
                        self.runtime.start_task(task_id=task_id, agent_id=actual_agent_id,
                            prompt=f'{formatted_prompt}\nOpen PR numbers to review: {numbers[:10]}. '
                                   f'Deferred PR numbers: {numbers[10:]}.\n{REVIEW_FORMAT}')
                        runtime_accepted = True
                    else:
                        finish(self.db, step_run, EMPTY_REVIEW)
                elif channel_action:
                    execute_channel_action(self.db, step, step_run, step_outputs)
                else:
                    runtime_started = True
                    self.runtime.start_task(task_id=task_id, agent_id=actual_agent_id, prompt=formatted_prompt)
                    runtime_accepted = True
            import time
            deadline = time.monotonic() + min(step.timeout_seconds or 180, 300)
            approval_sent = False
            approval_deadline = None
            observed = {
                "completed", "failed", "cancelled", "waiting_input", "pending_approval",
                "waiting_for_children", "waiting_for_manager", "waiting_for_human",
            }
            while time.monotonic() < (approval_deadline or deadline):
                updated_run = self.db.get_task_run(task_id) or step_run
                if cancellation_requested(self.db, execution_id):
                    stop_unconfirmed = runtime_started and not settle_step_runtime(self.runtime, task_id, stop=True)
                    updated_run = self.db.get_task_run(task_id) or updated_run
                    if not stop_unconfirmed and updated_run.status not in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                        updated_run.status, updated_run.ended_at = TaskStatus.CANCELLED, datetime.now()
                        self.db.save_task_run(updated_run)
                    break
                state = getattr(updated_run.status, "value", updated_run.status)
                normalized = str(state).lower()
                if normalized == 'waiting_for_children':
                    time.sleep(0.1)
                    continue
                if normalized in {"waiting_input", "pending_approval"}:
                    if playground_workspace:
                        self.runtime.cancel_run(task_id)
                        raise RuntimeError("Playground requires additional input; start a new run with that input")
                    if self.approval_dispatch:
                        if not approval_sent:
                            approval_sent = True
                            approval_deadline = time.monotonic() + 1800
                            try:
                                self.approval_dispatch(task_id, execution_id)
                            except Exception:
                                logger.warning("Optional approval delivery failed for %s", task_id)
                        time.sleep(1.0)
                        continue
                if normalized in observed:
                    if interactive and normalized == 'completed':
                        from storage.workflow_agent_sessions import turn_finished
                        if not turn_finished(self.db, task_id, 0):
                            time.sleep(0.1)
                            continue
                    break
                time.sleep(1.0)
            else:
                raise TimeoutError(f"Workflow step '{step.key}' exceeded its runtime timeout")
            if runtime_started and updated_run.status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
                if not settle_step_runtime(self.runtime, task_id):
                    stop_unconfirmed = True
                    raise RuntimeError('Workflow task process cleanup could not be confirmed.')
                updated_run = self.db.get_task_run(task_id) or updated_run
            if (workspace is not None and workspace["mode"] == "write"
                    and not cancellation_requested(self.db, execution_id)):
                finished = self.db.get_task_run(task_id) or updated_run
                if str(getattr(finished.status, "value", finished.status)).lower() == "completed":
                    # The backend, not the model, publishes: new branch + draft PR, never a merge.
                    from integrations.repo_workspace import publish_workspace
                    receipt = publish_workspace(self.db, step, workspace, finished.result)
                    if step.params.get('required_outcome') == 'pull_request':
                        from storage.workspace_effects import require_confirmed_draft
                        require_confirmed_draft(self.db, execution_id, task_id, step.key, receipt)
                    note = (f"Draft pull request for human review: {receipt['pull_request_url']}"
                            if receipt["changed"] else "No file changes; no pull request was opened.")
                    finished.result = f"{finished.result or ''}\n\n[REPOSITORY RESULT]\n{note}"
                    self.db.save_task_run(finished)
                    updated_run = finished
        except Exception as error:
            stopping = cancellation_requested(self.db, execution_id)
            if runtime_started and not stop_unconfirmed:
                stop_unconfirmed = not settle_step_runtime(self.runtime, task_id, stop=True,
                                                           confirm_undispatched=not runtime_accepted)
            script_workspace = None
            if stopping and script:
                from integrations.repo_workspace import load_workspace
                script_workspace = load_workspace(self.db, task_id)
            script_released = script_workspace is not None and script_workspace.get('state') == 'RELEASED'
            script_cleanup_pending = script_workspace is not None and not script_released
            if stopping and (opening_workspace or script_cleanup_pending):
                stop_unconfirmed = True
            if shared_controller is not None and 'shared_workspace' in step.params:
                from storage.shared_workflow_runs import finish_shared_task
                updated_run = finish_shared_task(self.db, step_run, error=str(error))
            else:
                updated_run = self.db.get_task_run(task_id) or step_run
                if not script_cleanup_pending and not stop_unconfirmed:
                    updated_run.status = TaskStatus.CANCELLED if script_released else TaskStatus.FAILED
                    updated_run.error = 'Script task cancelled.' if script_released else str(error)
                    updated_run.ended_at = datetime.now()
                    self.db.save_task_run(updated_run)
                if stop_unconfirmed:
                    updated_run.error = 'Workflow task cleanup remains unresolved.'
            if not script_released:
                logger.warning("Workflow step %s did not complete: %s", step.key, error)
        finally:
            if workspace is not None and not stop_unconfirmed:
                from integrations.repo_workspace import close_workspace
                try:
                    workspace_cleanup_pending = not close_workspace(self.db, workspace)
                except Exception:
                    workspace_cleanup_pending = True
                    logger.warning("Repository sandbox cleanup failed for %s", task_id)
                if workspace_cleanup_pending and cancellation_requested(self.db, execution_id):
                    stop_unconfirmed = True

        step_status = 'CANCELLING' if stop_unconfirmed else str(getattr(updated_run.status, "value", updated_run.status)).upper()
        review = None
        step_error = updated_run.error
        if workspace_cleanup_pending and not stop_unconfirmed:
            step_status, step_error = 'FAILED', 'Repository sandbox cleanup remains unresolved.'
        reviewer_id = step.params.get("reviewerAgentId") if getattr(step, "params", None) else None
        if (reviewer_id and self.runtime and not playground_workspace and step_status == "COMPLETED"
                and not cancellation_requested(self.db, execution_id)):
            from .reviewer import execute_review
            step_status, review, step_error = execute_review(self.db, self.runtime, workflow, step,
                updated_run, execution_id, reviewer_id, approval_deadline or deadline)

        # Refresh task run to capture output, tokens, and cost
        step_output = updated_run.result or updated_run.error or ""
        if self.output_sanitizer and not (script or clone):
            try:
                step_output = self.output_sanitizer(step.key, step_output)
            except Exception:
                step_output = "[SANITIZED_BY_SECURITY_FIREWALL: Potential indirect prompt injection neutralized]"
        step_in_tok = getattr(updated_run, "input_tokens", 0) or 0
        step_out_tok = getattr(updated_run, "output_tokens", 0) or 0
        step_cost = getattr(updated_run, "cost_usd", 0.0) or 0.0
        if review:
            step_in_tok += review.input_tokens or 0
            step_out_tok += review.output_tokens or 0
            step_cost += review.cost_usd or 0.0

        now_iso = datetime.now().isoformat()
        final_record = {
            "id": step_record_id, "execution_id": execution_id,
            "step_key": step.key, "agent_id": actual_agent_id, "status": step_status,
            "task_run_id": task_id, "input_data": formatted_prompt,
            "output_data": step_output, "error_message": step_error, "input_tokens": step_in_tok,
            "output_tokens": step_out_tok, "cost_usd": step_cost,
            "started_at": now_dt.isoformat(),
            "completed_at": now_iso if step_status in {"COMPLETED", "FAILED", "CANCELLED"} else None,
        }
        if domain_id:
            from storage.agent_domains import settle_workflow_writer
            settle_workflow_writer(self.db, final_record, observed_result=updated_run.result)
            step_status, step_error = final_record['status'], final_record['error_message']
        else:
            self.db.save_workflow_step_run(final_record)
        if not stop_unconfirmed and step_status in ('COMPLETED', 'FAILED', 'CANCELLED'):
            from storage.workflow_resource_recovery import record_task_cleanup
            record_task_cleanup(self.db, updated_run)

        confirmed_script_failure = False
        if script and step.allow_failure and step_status == 'FAILED':
            with self.db._get_connection() as connection:
                confirmed_script_failure = script_attempt_evidence(
                    connection, step, execution_id, task_id, 'FAILED') is not None

        return WorkflowStepResult(
            step_key=step.key,
            status=step_status,
            error=step_error,
            task_run_id=task_id,
            output=step_output,
            input_tokens=step_in_tok,
            output_tokens=step_out_tok,
            cost_usd=step_cost,
            confirmed_script_failure=confirmed_script_failure,
        )

