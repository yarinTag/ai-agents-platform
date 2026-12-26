"""Subprocess execution and result-state interpretation behind the runtime facade."""

import logging
import os
import queue
import subprocess
import threading
import time
from datetime import datetime
from dataclasses import replace
from collections import deque
from typing import Optional
from config import AgentConfig, ProjectConfig
import runtime_providers as providers
from .models import AgentRun, TaskStatus
from .questions import extract_supervisor_question
from .finalization import finalize_run
from .event_bridge import publish_runtime_activity
from .tool_activity import TOOL_ACTIVITY_EVENTS, take_tool_output
from .workflow_stop import workflow_stop_requested
from storage.workflow_resource_recovery import TASK_CLEANUP_EVENT

logger = logging.getLogger(__name__)
_CHECKPOINT_EVENTS = TOOL_ACTIVITY_EVENTS | {
    'reasoning_summary', 'usage', 'completion_validation', 'conversation_transport', 'model_progress',
    'assistant_note', 'assistant_preview',
}


class TaskExecutor:
    def __init__(self, adapter):
        self.adapter = adapter

    def _handle_question(self, run: AgentRun, question):
        resolver = self.adapter.services.supervisor
        resolution = {"status": "PENDING_INPUT", "target_approver": "HUMAN_OPERATOR"}
        if resolver:
            try:
                resolution = resolver(
                    task_id=run.run_id,
                    requester_agent_id=run.agent_id,
                    question=question["question"],
                    project_id=run.project_id,
                    context=question.get("context"),
                    suggested_options=question.get("suggested_options"),
                )
            except Exception as error:
                # Optional escalation failure must retain the resumable question.
                logger.warning(
                    "Supervisor resolution unavailable for %s (%s)",
                    run.run_id, type(error).__name__,
                )
        if resolution.get("status") == "AUTO_RESOLVED":
            run.status = TaskStatus.RUNNING
        else:
            run.status = TaskStatus.WAITING_INPUT
            run.result = (
                f"Waiting for {resolution.get('target_approver', 'supervisor')} "
                f"response: {question['question']}"
            )

    def execute(self, run_id, agent_config, project_config, prompt, session_id,
                fork_session, dangerously_skip_permissions=False, playground_workspace=None, *,
                hosted_attempt=None, direct_attempt=None, personal_hosted=None):
        # A resumed attempt cannot race the previous attempt's cleanup.
        lock = self.adapter._run_locks.setdefault(run_id, threading.RLock())
        with lock:
            return self._execute_locked(run_id, agent_config, project_config, prompt,
                                        session_id, fork_session, dangerously_skip_permissions, playground_workspace,
                                        hosted_attempt=hosted_attempt, direct_attempt=direct_attempt,
                                        personal_hosted=personal_hosted)

    def _execute_locked(
        self,
        run_id: str,
        agent_config: AgentConfig,
        project_config: Optional[ProjectConfig],
        prompt: str,
        session_id: Optional[str],
        fork_session: bool,
        dangerously_skip_permissions: bool = False,
        playground_workspace: Optional[str] = None,
        *, hosted_attempt=None, direct_attempt=None, personal_hosted=None,
    ):
        """
        Execute a task in a Claude Code subprocess.

        Args:
            run_id: ID of the run
            agent_config: Agent configuration
            project_config: Project configuration
            prompt: The task prompt
            session_id: Optional session ID to resume
            fork_session: Whether to fork a new session
            dangerously_skip_permissions: Whether to bypass permission dialogs
        """
        adapter = self.adapter
        run = adapter._runs[run_id]
        stderr_tail = deque(maxlen=30)
        stderr_thread = None
        connector_guard = None
        interactive = None
        session_turn = None
        hosted_session_clean = None

        def observe_isolation(clean):
            nonlocal hosted_session_clean
            hosted_session_clean = clean

        try:
            if adapter._shutting_down or run.status == TaskStatus.CANCELLED:
                run.status = TaskStatus.CANCELLED
                return
            db = adapter.services.database()
            from .workflow_session_context import interactive_task
            from workflows.backend_policy import backend_for_task
            interactive = interactive_task(db, run_id)
            if interactive and interactive.get('revoked'):
                raise ValueError('Interactive workflow configuration changed.')
            selected_backend = backend_for_task(db, run_id) if interactive else None
            if interactive and selected_backend == 'claude_code':
                from storage.workflow_agent_sessions import hosted_launch_turn
                session_turn = hosted_launch_turn(db, run_id, interactive['execution_id'], session_id)
                hosted_session_clean = True  # The launch guard records any subsequent isolation allocation.
            if workflow_stop_requested(db, run_id):
                run.status = TaskStatus.CANCELLED
                return
            stored_agent = db.get_agent(run.agent_id)
            if not stored_agent or not stored_agent.organization_id:
                raise ValueError('The execution agent must belong to an organization.')
            if run.organization_id and run.organization_id != stored_agent.organization_id:
                raise ValueError('Task and agent organization do not match.')
            if agent_config.organization_id and agent_config.organization_id != stored_agent.organization_id:
                raise ValueError('Agent configuration organization changed.')
            if project_config and project_config.organization_id != stored_agent.organization_id:
                raise ValueError('Project and agent organization do not match.')
            agent_config = replace(agent_config, organization_id=stored_agent.organization_id)
            run.organization_id = stored_agent.organization_id
            from .execution_backends import BackendUnavailable, ExecutionBackend, require_backend
            backend = require_backend('claude_code' if personal_hosted else selected_backend or backend_for_task(db, run_id),
                                      playground=playground_workspace is not None)
            if backend.id == ExecutionBackend.SANDBOX_RUNNER:
                raise BackendUnavailable(
                    'Isolated Sandbox Runner cluster dispatch is not wired into local task execution; '
                    'host fallback is forbidden.'
                )
            if hosted_attempt is not None and backend.id.value != 'claude_code':
                raise ValueError('A hosted workspace attempt requires the persisted Claude Code backend.')
            if direct_attempt is not None and backend.id.value != 'direct_api':
                raise ValueError('A Direct API workspace attempt requires the persisted Direct API backend.')
            run.events.append({'type': 'execution_backend', 'backend': backend.id.value,
                               'transport': backend.transport, '_timestamp': time.time(), '_run_id': run_id})
            # Update status to running
            run.status = TaskStatus.RUNNING
            run.started_at = datetime.now()
            try:
                db_manager = adapter.services.database()
                db_manager.save_task_run(run)
                publish_runtime_activity(adapter.services.emit, run, run.events[-1])
            except Exception:
                pass

            # A workflow's saved model setting overrides the agent's model for its step tasks.
            from workflows.settings import model_for_task
            workflow_model = model_for_task(adapter.services.database(), run_id)
            if workflow_model:
                agent_config = replace(agent_config, model=workflow_model)

            if backend.id.value == 'claude_code':
                from .claude_hosted.execution import execute_hosted, finalize_usage
                hosted_session = None
                try:
                    if interactive:
                        from .claude_hosted.workflow_session_policy import workflow_session_context
                        hosted_session, agent_config = workflow_session_context(db, run_id, interactive['execution_id'], session_id)
                        if hosted_session.turn != session_turn:
                            raise ValueError('The hosted interactive launch reservation changed.')
                    execute_hosted(adapter, run, agent_config, prompt, session_id, fork_session,
                                   hosted_attempt=hosted_attempt, personal=personal_hosted,
                                   workflow_session=hosted_session,
                                   on_isolation=observe_isolation if hosted_session else None)
                finally:
                    finalize_usage(adapter, run)
                return

            # Determine model and cost source
            resolved_model = getattr(agent_config, "model", None)
            try:
                resolved_model = adapter.services.resolve_model(agent_config.model)
            except Exception:
                pass
            run.model = resolved_model

            # Determine provider cost source
            chosen_prov_id = adapter.resolve_runtime_provider(agent_config)
            # Pin command and environment to one selection if setup changes mid-start.
            agent_config = replace(agent_config, runtime_provider=chosen_prov_id)
            from .direct_config import DIRECT_PROVIDERS, resolve_model_for_provider
            if chosen_prov_id in DIRECT_PROVIDERS:
                try:
                    run.model = resolve_model_for_provider(
                        chosen_prov_id, agent_config.model, db=adapter._command_builder.organization_settings(agent_config)
                    )
                except Exception:
                    pass
            if chosen_prov_id in (*DIRECT_PROVIDERS, providers.PROVIDER_ANTHROPIC_API, providers.PROVIDER_CUSTOM_GATEWAY):
                run.cost_source = "API_KEY"
            elif chosen_prov_id in (providers.PROVIDER_CLAUDE_CODE_NATIVE, providers.PROVIDER_FREE_CLAUDE_CODE):
                run.cost_source = "SUBSCRIPTION_CLI"
            else:
                run.cost_source = "ESTIMATED"

            # Build command and environment
            skip_perm = dangerously_skip_permissions or getattr(run, "dangerously_skip_permissions", False)
            cmd = adapter._build_claude_command(
                agent_config, project_config, prompt, session_id, fork_session,
                dangerously_skip_permissions=skip_perm,
                playground=playground_workspace is not None
            )
            env = adapter._build_claude_env(
                run_id=run_id,
                project_id=getattr(run, "project_id", None),
                agent_config=agent_config,
            )

            from .connector_context import attach_connectors
            connector_guard = attach_connectors(adapter, run, chosen_prov_id, cmd, env,
                playground=playground_workspace is not None)
            if interactive:
                from storage.workflow_agent_sessions import SESSION_ID, authorize_worker
                if chosen_prov_id not in DIRECT_PROVIDERS or fork_session or project_config or skip_perm:
                    raise ValueError('Interactive workflow turns require isolated, tool-free Direct API execution.')
                session_turn = authorize_worker(db, run_id, interactive['execution_id'], session_id)
                run.input_tokens = run.output_tokens = run.cache_read_tokens = run.cache_write_tokens = 0
                run.cost_usd = 0.0
                cmd.extend(['--tools', '', '--restricted'])
                env['PLATFORM_API_SESSION_SCOPE'] = env.get('PLATFORM_API_SESSION_SCOPE', '') + ':workflow-task:' + run_id

            from .workspace_context import attach_workspace
            sandbox_dir = attach_workspace(adapter, run, chosen_prov_id, cmd,
                playground=playground_workspace is not None,
                shared_workspace=direct_attempt.workspace if direct_attempt is not None else None)

            if direct_attempt is not None:
                direct_attempt.authorize()

            # Determine working directory
            work_dir = playground_workspace or sandbox_dir or adapter._resolve_working_directory(project_config, agent_config)

            # Launch Claude Code process
            if workflow_stop_requested(db, run_id):
                run.status = TaskStatus.CANCELLED
                return
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=work_dir,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=(chosen_prov_id in DIRECT_PROVIDERS and os.name == "posix"),
                universal_newlines=True
            )

            process._process_group = chosen_prov_id in DIRECT_PROVIDERS and os.name == 'posix'
            adapter._processes[run_id] = process
            # Drain stderr separately so a full pipe cannot deadlock inference.
            stderr_thread = threading.Thread(target=adapter._stderr_reader, args=(process, stderr_tail), daemon=True)
            adapter._stderr_threads[run_id] = stderr_thread
            stderr_thread.start()

            # Set up output reading
            event_queue = queue.Queue()
            stop_event = threading.Event()
            adapter._event_queues[run_id] = event_queue
            adapter._stop_events[run_id] = stop_event
            if workflow_stop_requested(db, run_id):
                run.status = TaskStatus.CANCELLED
                return

            reader_thread = threading.Thread(
                target=adapter._output_reader,
                args=(run_id, process, event_queue, stop_event)
            )
            reader_thread.daemon = True
            reader_thread.start()
            adapter._reader_threads[run_id] = reader_thread

            # Process events
            last_checkpoint = time.monotonic()
            checkpoint_length = len(run.events)
            next_workspace_check = last_checkpoint + 1

            def checkpoint_events(immediate=False, tool_snapshot=None):
                nonlocal last_checkpoint, checkpoint_length
                now = time.monotonic()
                if len(run.events) != checkpoint_length and (immediate or now - last_checkpoint >= 0.5):
                    if db.checkpoint_task_run(run, tool_snapshot=tool_snapshot):
                        for event in run.events[checkpoint_length:]:
                            publish_runtime_activity(adapter.services.emit, run, event)
                    last_checkpoint, checkpoint_length = now, len(run.events)

            while True:
                if (direct_attempt is not None or interactive) and time.monotonic() >= next_workspace_check:
                    if interactive:
                        authorize_worker(db, run_id, interactive['execution_id'], session_id)
                    else:
                        direct_attempt.authorize()
                    next_workspace_check = time.monotonic() + 1
                try:
                    # Get event with timeout to allow checking for cancellation
                    event = event_queue.get(timeout=0.1)
                    if run.status == TaskStatus.CANCELLED:
                        break  # A late model result cannot overwrite cancellation.
                    if event.get('type') == TASK_CLEANUP_EVENT:
                        continue  # Only the trusted host may record cleanup evidence.

                    # Add event to run
                    tool_snapshot = take_tool_output(
                        event, backend.id.value == 'direct_api' and run_id.startswith('wf_task_'),
                    )
                    run.events.append(event)
                    if event.get('type') == 'usage' and isinstance(event.get('cost_summary'), dict):
                        summary = event['cost_summary']
                        run.input_tokens = summary['input_tokens']
                        run.output_tokens = summary['output_tokens']
                        run.cost_usd = summary['known_cost_usd']
                    checkpoint_events(event.get('type') in _CHECKPOINT_EVENTS, tool_snapshot)
                    adapter._subscriptions.publish(run_id, event)

                    # Capture Claude session ID if emitted
                    captured_sid = None
                    if event.get("session_id"):
                        captured_sid = event["session_id"]
                    elif event.get("data", {}).get("session_id"):
                        captured_sid = event["data"]["session_id"]
                    elif event.get("type") == "result" and event.get("session_id"):
                        captured_sid = event["session_id"]

                    if captured_sid and not playground_workspace:
                        if interactive and (not isinstance(captured_sid, str) or not SESSION_ID.fullmatch(captured_sid)
                                            or session_id and captured_sid != session_id):
                            raise ValueError('Interactive runtime returned a different transcript identity.')
                        run.session_id = captured_sid
                        if not interactive:
                            try:
                                adapter.services.capture_session(run, captured_sid)
                            except Exception:
                                pass

                    # Check for explicit tool call for supervisor clarification or permission
                    # External tool data cannot become an orchestration/permission command.
                    tool_q = None if connector_guard or direct_attempt is not None or interactive else extract_supervisor_question(event)
                    if tool_q and playground_workspace and event.get("type") != "result":
                        run.status = TaskStatus.FAILED
                        run.error = tool_q["question"]
                        break
                    if tool_q and not playground_workspace and event.get("type") != "result":
                        self._handle_question(run, tool_q)
                        break

                    # Handle special events
                    if event.get("type") == "result":
                        res_val = event.get("result", "")

                        # Extract token usage and cost metrics emitted by Claude Code
                        usage_dict = event.get("usage") or event.get("data", {}).get("usage") or {}
                        if isinstance(usage_dict, dict):
                            run.input_tokens = usage_dict.get("input_tokens", 0) or run.input_tokens
                            run.output_tokens = usage_dict.get("output_tokens", 0) or run.output_tokens
                            run.cache_read_tokens = usage_dict.get("cache_read_input_tokens", 0) or usage_dict.get("cache_read_tokens", 0) or run.cache_read_tokens
                            run.cache_write_tokens = usage_dict.get("cache_creation_input_tokens", 0) or usage_dict.get("cache_write_tokens", 0) or run.cache_write_tokens

                        reported_cost = event.get('total_cost_usd')
                        if reported_cost is None:
                            reported_cost = event.get('cost_usd', event.get('data', {}).get('total_cost_usd'))
                        if reported_cost is not None:
                            try:
                                run.cost_usd = float(reported_cost)
                            except Exception:
                                pass

                        model_reported = event.get("model") or event.get("data", {}).get("model")
                        if model_reported:
                            run.model = str(model_reported)

                        if connector_guard and not event.get('is_error'):
                            try:
                                connector_guard.verify_completion()
                            except ValueError as denied:
                                run.status = TaskStatus.FAILED
                                run.error = str(denied)
                                break

                        q_data = None if connector_guard or direct_attempt is not None or interactive else (
                            extract_supervisor_question(event) or extract_supervisor_question(res_val))
                        if q_data and (playground_workspace or interactive):
                            run.status = TaskStatus.FAILED
                            run.error = q_data["question"]
                            break
                        if q_data:
                            self._handle_question(run, q_data)
                            break
                        else:
                            run.result = res_val
                            if event.get("is_error"):
                                run.error = str(res_val or "Runtime reported an execution error")
                                run.status = TaskStatus.FAILED
                            else:
                                run.status = TaskStatus.COMPLETED
                            confirmed_rate_limit = (chosen_prov_id in DIRECT_PROVIDERS and event.get('is_error') is True
                                                    and event.get('retryable_failure') == 'first_request_rate_limit')
                            if direct_attempt is not None or interactive or confirmed_rate_limit:
                                run.exit_code = process.wait(timeout=5)
                                if run.exit_code != 0:
                                    run.status, run.error = TaskStatus.FAILED, 'Direct API worker failed.'
                                elif run.status == TaskStatus.COMPLETED and direct_attempt is not None:
                                    direct_attempt.authorize()
                            if interactive and run.status == TaskStatus.COMPLETED:
                                authorize_worker(db, run_id, interactive['execution_id'], session_id)
                            break
                    elif event.get("type") == "error":
                        # Task failed
                        error_info = event.get("error", {})
                        run.error = error_info.get("message", "Unknown error")
                        run.status = TaskStatus.FAILED
                        break
                    elif event.get("type") == "end_of_output":
                        # Process ended without explicit result/error
                        run.status = TaskStatus.COMPLETED if run.result else TaskStatus.FAILED
                        if not run.error and not run.result:
                            if stderr_thread:
                                stderr_thread.join(timeout=0.2)
                            diagnostic = "\n".join(stderr_tail)
                            run.error = diagnostic or f"Process ended without result (exit code {process.poll()})"
                        break

                except queue.Empty:
                    if run.status == TaskStatus.RUNNING:
                        checkpoint_events()
                    # Check if process has ended
                    if process.poll() is not None:
                        # Process ended, check if we got all output
                        # The reader owns the end marker; allow it to drain final output.
                        if reader_thread.is_alive() or not event_queue.empty():
                            continue
                        run.exit_code = process.poll()
                        if not adapter._stop_events[run_id].is_set():
                            # Process ended unexpectedly
                            run.status = TaskStatus.FAILED
                            run.error = f"Process exited with code {process.poll()}"
                        break
                    elif adapter._stop_events[run_id].is_set():
                        # We were signaled to stop
                        break
                    continue

        except Exception as e:
            # Report the real error — do not fabricate fake success results
            logger.error(f"Runtime execution failed for run {run_id}: {e}", exc_info=True)
            run.status = TaskStatus.FAILED
            run.error = f"Runtime execution failed: {str(e)}"
            run.events.append({
                "type": "error",
                "error": {"message": f"Runtime execution failed: {str(e)}"},
                "_timestamp": time.time(),
                "_run_id": run_id
            })
        finally:
            if stderr_thread:
                stderr_thread.join(timeout=0.2)
            if stderr_tail:
                run.events.append({"type": "stderr", "content": "\n".join(stderr_tail),
                    "_timestamp": time.time(), "_run_id": run_id})
                if run.status == TaskStatus.FAILED:
                    run.error = (run.error or "Runtime failed") + "\n" + "\n".join(stderr_tail)
            finalize_run(adapter, run, playground=playground_workspace is not None,
                         private_session=interactive is not None, session_turn=session_turn,
                         hosted_session_clean=hosted_session_clean,
                         personal_hosted=personal_hosted is not None)
