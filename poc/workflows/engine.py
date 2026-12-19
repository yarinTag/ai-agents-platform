"""
Workflow Execution Engine:
Compiles declarative workflows into DAG task runs, enforces department budgets
(HARD_STOP with additional budget request on API keys), manages execution state,
coordinates sandboxes, supports parallel multi-agent stages, step-level skills,
maker-checker reviews, and captures run evaluations.
"""

import uuid
import json
import hashlib
import logging
import concurrent.futures
from datetime import datetime
from typing import Dict, List, Optional, Any

from storage.records import WorkflowExecution
from storage.workflow_schedule import read_dispatch as read_scheduled_dispatch
from .ports import WorkflowStore, WorkflowNotifications
from runtime.protocol import RuntimeAdapter
from .parser import WorkflowParser, WorkflowDefinition, WorkflowStepDefinition
from .sandbox import SandboxManager
from .execution_models import BudgetExceededError, MCPGovernanceViolationError, UnauthorizedUserDepartmentError, WorkflowStepResult
from .conditions import evaluate_condition_rule, evaluate_trigger_conditions
from .branch_routing import BranchRouting
from .step_runner import WorkflowStepRunner
from .stages import group_steps_into_stages
from .agent_scope import require_agent_scope, require_workflow_actor
from .cancellation import cancellation_requested, finish_execution
from .run_claim import activate_resource_dispatch, claim_run
from .shared_run_admission import declares_shared_workspace, lock_shared_execution, require_run_lock, require_shared_admission
logger = logging.getLogger(__name__)


def compute_execution_hash(workflow_id: str, payload: Any, revision: Optional[int] = None) -> str:
    """Stable namespace includes the saved revision and playground identity."""
    payload_text = json.dumps(payload, sort_keys=True) if payload else ""
    namespace = f"{workflow_id}:v{revision}" if revision is not None else workflow_id
    return hashlib.sha256(f"{namespace}:{payload_text}".encode("utf-8")).hexdigest()[:16]


class WorkflowEngine:
    """
    Core engine managing the lifecycle and execution of multi-agent workflows.
    Reuses existing DatabaseManager, OrchestrationEngine, and RuntimeAdapter.
    Supports parallel multi-agent stage execution, step-level skills, and maker-checker loops.
    """

    def __init__(
        self,
        db_manager: WorkflowStore,
        runtime_adapter: Optional[RuntimeAdapter] = None,
        orchestration_engine: Any = None,
        sandbox_manager: Optional[SandboxManager] = None,
        notifier: Optional[WorkflowNotifications] = None,
        skill_context=None,
        prompt_guard=None,
        output_sanitizer=None,
        approval_dispatch=None,
        shared_workspace_controller=None,
    ):
        self.db = db_manager
        self.notifier = notifier
        self.runtime = runtime_adapter
        self.shared_workspace_controller = shared_workspace_controller
        self._step_runner = WorkflowStepRunner(db_manager, runtime_adapter, skill_context, prompt_guard, output_sanitizer, approval_dispatch)
        self.orchestration = orchestration_engine
        self.sandbox_manager = sandbox_manager or SandboxManager()

    @lock_shared_execution
    def execute_workflow(
        self,
        workflow_id: str,
        trigger_type: str = "MANUAL",
        trigger_payload: Optional[Dict[str, Any]] = None,
        source_workspace: Optional[str] = None,
        runtime_provider: Optional[str] = None,
        user_context: Optional[Dict[str, Any]] = None,
        execution_id: Optional[str] = None,
        payload_hash: Optional[str] = None,
        playground: bool = False,
        channel_lease: str | None = None,
        dag_approval_id: str | None = None,
        agent_session_id: str | None = None,
    ) -> WorkflowExecution:
        """Execute a workflow instance or restore an authorized durable checkpoint."""
        workflow = self.db.get_workflow(workflow_id)
        if not workflow:
            raise ValueError(f"Workflow '{workflow_id}' not found")
        if declares_shared_workspace(workflow) and not playground:
            controller = self.shared_workspace_controller
            if controller is None or (not controller.admit_new and not dag_approval_id):
                raise ValueError("SHARED_WORKSPACE_UNAVAILABLE: shared workspace admission is disabled.")
            require_run_lock(controller, execution_id, workflow.organization_id)

        if playground:
            if not self.runtime or not getattr(self.runtime.get_capabilities(), "supports_playground", False):
                raise ValueError("The configured runtime does not support tool-free playground execution")
            trigger_type = "PLAYGROUND"

        checkpoint = None
        from storage.workflow_resource_locks import claim_webhook, managed_webhook, release_clean
        managed = not dag_approval_id and bool(execution_id and managed_webhook(self.db, execution_id))
        if agent_session_id:
            from storage.workflow_agent_sessions import claim_checkpoint
            checkpoint = claim_checkpoint(self.db, agent_session_id, workflow, self._step_runner.output_sanitizer)
            if checkpoint is None:
                raise ValueError('Interactive workflow checkpoint is no longer eligible.')
            execution_id, user_context = checkpoint['execution_id'], checkpoint['user_context']
            trigger_payload = checkpoint['trigger_payload']
            trigger_type = self.db.get_workflow_execution(execution_id).trigger_type
        elif dag_approval_id:
            from storage.dag_approvals import claim_resume
            from .shared_workspace_approval import require_resume_host
            require_resume_host(self.db, self.shared_workspace_controller, dag_approval_id)
            checkpoint = claim_resume(self.db, dag_approval_id, workflow.id, workflow.revision)
            if checkpoint is None:
                raise ValueError("DAG continuation is no longer eligible or already claimed.")
            execution_id = checkpoint["execution_id"]
            user_context = checkpoint["user_context"]
            trigger_payload = checkpoint["trigger_payload"]
            trigger_type = self.db.get_workflow_execution(execution_id).trigger_type
        elif managed:
            if trigger_type != 'WEBHOOK' or playground:
                raise ValueError('Queued webhook requires its verified trigger admission.')
            trigger_payload = None
            user_context = None
        elif trigger_type == "CHANNEL":
            from .channel_trigger_dispatch import prepare_channel_admission
            admitted = prepare_channel_admission(self.db, execution_id, workflow, channel_lease)
            if admitted is None:
                raise ValueError("Channel execution is no longer eligible or already claimed.")
            trigger_payload, user_context = admitted
        elif trigger_type == "CRON":
            admitted = read_scheduled_dispatch(self.db, workflow, execution_id)
            if admitted is None:
                raise ValueError("Cron execution requires current schedule authority.")
            trigger_payload, user_context = admitted
        elif execution_id:
            queued = self.db.get_workflow_execution(execution_id)
            if queued and queued.workflow_id != workflow_id:
                raise ValueError("Execution belongs to another workflow.")
            if queued and queued.trigger_type in {"CHANNEL", "CRON"}:
                raise ValueError("Automated execution requires verified trigger admission.")
            if queued and queued.status in ("CANCELLED", "CANCELLING"):
                require_workflow_actor(workflow, user_context, self.db)
                return queued
            if queued and queued.status in ('WAITING_APPROVAL', 'WAITING_INPUT'):
                raise ValueError("Waiting execution requires an approved continuation.")
            if queued:
                with self.db._get_connection() as conn:
                    had_barrier = conn.execute(
                        "SELECT 1 FROM workflow_dag_approvals WHERE execution_id=? LIMIT 1", (execution_id,),
                    ).fetchone()
                if had_barrier:
                    raise ValueError("DAG checkpoint requires an approved continuation.")

        if not agent_session_id:
            require_workflow_actor(workflow, user_context, self.db)
        dept_id = workflow.department_id
        if dept_id and not agent_session_id:
            budget_status = self.db.check_department_budget(dept_id)
            if not budget_status.get("allowed", False):
                raise BudgetExceededError(
                    department_id=dept_id,
                    message=budget_status.get("message", "Department budget limit exceeded. Additional budget required."),
                    current_spend=budget_status.get("current_spend_usd", 0.0),
                    budget=budget_status.get("monthly_budget_usd", 0.0)
                )

        if not execution_id:
            execution_id = f"{'pg_exec_' if playground else 'wf_exec_'}{uuid.uuid4().hex[:12]}"
        computed_hash = compute_execution_hash(f"playground:{workflow_id}" if playground else workflow_id,
                                               trigger_payload, revision=workflow.revision)
        if not checkpoint and not playground and declares_shared_workspace(workflow) and payload_hash not in (None, computed_hash):
            raise ValueError("Shared workflow dispatch refers to a different saved revision or input.")
        require_shared_admission(self.shared_workspace_controller, workflow, execution_id,
                                 resume=checkpoint is not None, playground=playground,
                                 channel_claimed=trigger_type == "CHANNEL" and checkpoint is None,
                                 payload_hash=computed_hash)
        if not payload_hash:
            payload_hash = computed_hash

        if managed:
            trigger_payload = claim_webhook(self.db, workflow, execution_id)
            if trigger_payload is None:
                return self.db.get_workflow_execution(execution_id)
            existing_exec = self.db.get_workflow_execution(execution_id)
        else:
            existing_exec, claimed = claim_run(self.db, workflow, execution_id, trigger_type, trigger_payload,
                payload_hash, computed_hash, checkpoint=checkpoint, playground=playground,
                channel_lease=channel_lease, user_context=user_context)
            if not claimed:
                return self.db.get_workflow_execution(execution_id)
        if not activate_resource_dispatch(self.db, workflow, execution_id, trigger_payload, checkpoint=checkpoint, playground=playground):
            return self.db.get_workflow_execution(execution_id)
        try:
            sandbox = self.sandbox_manager.create_sandbox(
                execution_id=execution_id, source_workspace=None if playground else source_workspace,
                force_type="EPHEMERAL_DIR" if playground or source_workspace is None else None,
            )
        except Exception:
            if existing_exec:
                self.db.update_workflow_execution(execution_id, expected_statuses=("RUNNING",), status="FAILED",
                    completed_at=datetime.now().isoformat(), error_message="Workflow sandbox startup failed.")
            raise

        payload_str = json.dumps(trigger_payload) if trigger_payload is not None else None
        if existing_exec:
            wf_exec = self.db.update_workflow_execution(
                execution_id=execution_id, sandbox_path=sandbox.path,
            )
        else:
            wf_exec = self.db.create_workflow_execution(
                execution_id=execution_id,
                workflow_id=workflow_id,
                trigger_type=trigger_type,
                trigger_payload=payload_str,
                department_id=dept_id,
                sandbox_path=sandbox.path,
                payload_hash=payload_hash,
                status="RUNNING"
            )

        wf_def: WorkflowDefinition
        try:
            wf_def = WorkflowParser.from_json(workflow.definition_json)
        except Exception:
            try:
                wf_def = WorkflowParser.from_yaml(workflow.definition_json)
            except Exception as e:
                return finish_execution(
                    self.db, self.runtime, execution_id, sandbox.cleanup(),
                    status="FAILED",
                    error_message=f"Invalid workflow definition format: {e}",
                    completed_at=datetime.now().isoformat()
                )

        shared_controller = self.shared_workspace_controller if wf_def.shared_workspace is not None else None
        try:
            from .backend_policy import preflight_backends
            shared_enabled = shared_controller is not None and (shared_controller.admit_new or checkpoint is not None)
            preflight_backends(wf_def, playground=playground, db=self.db, workflow=workflow,
                               shared_enabled=shared_enabled)
            from .dag_approval_config import dag_approval_policy
            from .agent_session_config import session_configuration
            if shared_controller is not None and (
                    shared_controller.db is not self.db or source_workspace
                    or not callable(getattr(self.runtime, "execute_shared_workspace_task", None))
                    or (checkpoint is not None and not checkpoint.get("approved_shared_workspace"))):
                raise ValueError("Shared workspaces require an owning host, supported runtime and fresh execution.")
            if any(dag_approval_policy(step) for step in wf_def.steps) and (
                not dept_id or not (user_context or {}).get("sub") or source_workspace
            ):
                raise ValueError("DAG approvals require a personal initiator, department and independent step workspaces.")
            for step in wf_def.steps:
                if session := session_configuration(step):
                    from storage.workflow_agent_sessions import validate_thread
                    validate_thread(self.db, workflow, session, (user_context or {}).get('sub'))
                require_agent_scope(self.db.get_agent(step.agent_id), workflow, user_context, db=self.db)
                reviewer_id = (getattr(step, "params", None) or {}).get("reviewerAgentId")
                if reviewer_id and not playground:
                    require_agent_scope(self.db.get_agent(reviewer_id), workflow, user_context, db=self.db)
        except Exception as error:
            if checkpoint and shared_controller is not None:
                try:
                    from .shared_workspace_steps import close_shared_execution
                    close_shared_execution(shared_controller, execution_id, workflow.organization_id,
                                           require_publication=False)
                except Exception:
                    logger.warning("Shared workspace resume cleanup was not confirmed for %s", execution_id)
            finish_execution(self.db, self.runtime, execution_id, sandbox.cleanup(),
                status="FAILED", error_message=str(error), completed_at=datetime.now().isoformat())
            raise

        if not playground and checkpoint is None:
            from integrations.tool_scopes import prepare_execution_context
            try:
                prepare_execution_context(self.db, wf_exec, workflow, wf_def, user_context)
            except ValueError as error:
                finish_execution(self.db, self.runtime, execution_id, sandbox.cleanup(),
                    status="FAILED", error_message=str(error), completed_at=datetime.now().isoformat())
                self._notify_lifecycle(workflow_id, execution_id, trigger_type, 'FAILED', {},
                                       error=str(error), event='complete')
                raise MCPGovernanceViolationError(department_id=dept_id, connector_id="workflow_scope", reason=str(error)) from error

        if dept_id and not playground:
            all_mcp_servers = set(getattr(wf_def, "mcp_servers", []) or [])
            for s in wf_def.steps:
                for sm in (getattr(s, "mcp_servers", []) or []):
                    all_mcp_servers.add(sm)

            for conn_id in sorted(all_mcp_servers):
                perm = self.db.check_department_mcp_permission(dept_id, conn_id)
                if not perm.get("allowed", False):
                    err_msg = f"MCP Governance Violation: {perm.get('reason')}"
                    finish_execution(
                        self.db, self.runtime, execution_id, sandbox.cleanup(),
                        status="FAILED",
                        error_message=err_msg,
                        completed_at=datetime.now().isoformat()
                    )
                    self._notify_lifecycle(workflow_id, execution_id, trigger_type, 'FAILED', {},
                                           error=err_msg, event='complete')
                    raise MCPGovernanceViolationError(
                        department_id=dept_id,
                        connector_id=conn_id,
                        reason=err_msg
                    )

        step_outputs: Dict[str, str] = checkpoint["outputs"] if checkpoint else {}
        routing = BranchRouting(wf_def.branch_plan, trigger_payload, checkpoint)
        total_input_tokens = checkpoint["input_tokens"] if checkpoint else 0
        total_output_tokens = checkpoint["output_tokens"] if checkpoint else 0
        total_cost_usd = checkpoint["cost_usd"] if checkpoint else 0.0
        final_status = "COMPLETED"
        suspended = False
        failure_error: Optional[str] = None

        if not playground and checkpoint is None:
            self._notify_lifecycle(workflow_id, execution_id, trigger_type, 'RUNNING', {}, event='start')

        try:
            from .stages import isolate_approval_barriers
            stages = isolate_approval_barriers(self._group_steps_into_stages(wf_def.steps))
            if shared_controller is not None:
                stages = [[step] for stage in stages for step in stage]
            for stage in stages:
                if cancellation_requested(self.db, execution_id):
                    break
                stage = routing.eligible(stage, step_outputs, self.db, execution_id)
                if not stage:
                    continue
                if dept_id:
                    from storage.hosted_budget import execution_settled
                    incremental = max(0.0, total_cost_usd - execution_settled(self.db, execution_id))
                    check = self.db.check_department_budget(dept_id, requested_cost=incremental)
                    if not check.get("allowed", False):
                        final_status = "FAILED"
                        failure_error = f"Mid-run budget exceeded for department {dept_id}. Additional budget required."
                        break

                approval = dag_approval_policy(stage[0]) if len(stage) == 1 else None
                if approval:
                    from storage.dag_approvals import suspend
                    from .pr_write_approval import approval_manifest
                    shared_manifest = None
                    if shared_controller is not None:
                        from .shared_workspace_approval import checkpoint_manifest
                        shared_manifest = checkpoint_manifest(shared_controller, wf_def, execution_id,
                                                              workflow.organization_id)
                    suspend(self.db, execution_id=execution_id, step_key=stage[0].key,
                            revision=workflow.revision, initiator_id=user_context["sub"],
                            policy=approval.model_dump(), checkpoint={
                                "outputs": step_outputs, "input_tokens": total_input_tokens,
                                "skipped_steps": sorted(routing.skipped),
                                "output_tokens": total_output_tokens, "cost_usd": total_cost_usd,
                                "trigger_payload": trigger_payload,
                                "approved_pr_write": approval_manifest(wf_def, stage[0].key),
                                **({"approved_shared_workspace": shared_manifest} if shared_manifest else {}),
                            })
                    suspended = True
                    return self.db.get_workflow_execution(execution_id)
                if len(stage) == 1:
                    context = {"shared_controller": shared_controller} if shared_controller is not None else {}
                    res = self._execute_single_step(
                        step=stage[0],
                        execution_id=execution_id,
                        step_outputs=step_outputs,
                        trigger_payload=trigger_payload,
                        dept_id=dept_id,
                        playground_workspace=sandbox.path if playground else None,
                        **context,
                    )
                    if res.status == 'COMPLETED' and (session := session_configuration(stage[0])):
                        from storage.workflow_agent_sessions import open_wait
                        task = self.db.get_task_run(res.task_run_id)
                        open_wait(self.db, workflow, execution_id, stage[0].key, task.run_id, task.session_id,
                            user_context['sub'], session, checkpoint={'outputs': step_outputs, 'trigger_payload': trigger_payload,
                            'skipped_steps': sorted(routing.skipped), 'input_tokens': total_input_tokens,
                            'output_tokens': total_output_tokens, 'cost_usd': total_cost_usd})
                        suspended = True
                        return self.db.get_workflow_execution(execution_id)
                    can_continue = routing.record_result(stage[0], res, step_outputs)
                    total_input_tokens += res.input_tokens
                    total_output_tokens += res.output_tokens
                    total_cost_usd += res.cost_usd
                    if not playground:
                        self._notify_lifecycle(workflow_id, execution_id, trigger_type, res.status,
                                               step_outputs, error=res.error, event=f'step:{res.step_key}')
                    if not can_continue:
                        final_status = res.status
                        failure_error = res.error
                        break
                else:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(stage), 4)) as executor:
                        future_map = {
                            executor.submit(
                                self._execute_single_step,
                                s,
                                execution_id,
                                dict(step_outputs),
                                trigger_payload,
                                dept_id,
                                sandbox.path if playground else None
                            ): s for s in stage
                        }
                        for fut in concurrent.futures.as_completed(future_map):
                            res = fut.result()
                            can_continue = routing.record_result(future_map[fut], res, step_outputs)
                            total_input_tokens += res.input_tokens
                            total_output_tokens += res.output_tokens
                            total_cost_usd += res.cost_usd
                            if not playground:
                                self._notify_lifecycle(workflow_id, execution_id, trigger_type, res.status,
                                                       step_outputs, error=res.error, event=f'step:{res.step_key}')
                            if not can_continue and final_status == "COMPLETED":
                                final_status = res.status
                                failure_error = res.error

                    if final_status != "COMPLETED":
                        break

        except MCPGovernanceViolationError as e:
            final_status = "FAILED"
            failure_error = str(e)
            finish_execution(
                self.db, self.runtime, execution_id, sandbox.cleanup(),
                status=final_status,
                total_input_tokens=total_input_tokens,
                total_output_tokens=total_output_tokens,
                total_cost_usd=total_cost_usd,
                completed_at=datetime.now().isoformat(),
                error_message=failure_error
            )
            raise
        except Exception as e:
            final_status = "FAILED"
            failure_error = str(e)
            logger.error(f"Workflow execution {execution_id} failed: {e}", exc_info=True)
        finally:
            if shared_controller is not None and not suspended:
                try:
                    from .shared_workspace_steps import close_shared_execution
                    close_shared_execution(shared_controller, execution_id, workflow.organization_id,
                                           require_publication=final_status == "COMPLETED")
                except Exception as error:
                    if final_status != "CANCELLED":
                        final_status = "FAILED"
                    failure_error = failure_error or str(error)
            cleanup_confirmed = sandbox.cleanup()
            if suspended and cleanup_confirmed:
                release_clean(self.db, execution_id)
                from storage.workflow_agent_sessions import mark_pause_clean
                mark_pause_clean(self.db, execution_id)
        finished = finish_execution(
            self.db, self.runtime, execution_id, cleanup_confirmed,
            cancellation_step_keys=(step.key for step in wf_def.steps),
            status=final_status,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            total_cost_usd=total_cost_usd,
            completed_at=datetime.now().isoformat() if final_status in {"COMPLETED", "FAILED", "CANCELLED"} else None,
            error_message=failure_error
        )
        final_status = finished.status if finished else final_status

        if self.notifier and not playground and final_status in {"COMPLETED", "FAILED", "CANCELLED"}:
            try:
                self.notifier.notify(
                    workflow_id, execution_id, trigger_type, final_status, step_outputs,
                    total_input_tokens, total_output_tokens, total_cost_usd, failure_error,
                )
            except Exception:
                logger.warning("Workflow notification adapter failed for %s", execution_id)
        return finished

    def _notify_lifecycle(self, workflow_id, execution_id, trigger_type, status, outputs, error=None, *, event):
        if not self.notifier or not hasattr(self.notifier, 'notify_event') or cancellation_requested(self.db, execution_id):
            return
        try:
            self.notifier.notify_event(workflow_id, execution_id, trigger_type, status, outputs, error=error, event=event)
        except Exception:
            logger.warning('Workflow lifecycle notification failed for %s', execution_id)

    def _execute_single_step(self, step, execution_id, step_outputs, trigger_payload, dept_id, playground_workspace=None,
                             *, shared_controller=None):
        self._step_runner.runtime = self.runtime
        context = {"shared_controller": shared_controller} if shared_controller is not None else {}
        return self._step_runner.execute(step, execution_id, step_outputs, trigger_payload, dept_id,
                                         playground_workspace, **context)
    def _group_steps_into_stages(self, steps):
        return group_steps_into_stages(steps)

    def _topological_sort_steps(self, steps: List[Any]) -> List[Any]:
        stages = self._group_steps_into_stages(steps)
        res = []
        for stage in stages:
            res.extend(stage)
        return res
