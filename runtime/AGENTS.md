# AGENTS.md - Runtime & Execution Service

PLATFORM_GITLAB_DRAFT_PROFILES is host-only and is stripped even when explicitly requested for worker passthrough.

isolated_inference.py accepts up to eight plan-bound workflow outputs as untrusted user data. It cannot turn output bytes into tools or system messages.

The standalone direct_worker.py --isolated-job path uses only isolated_inference.py and the standard library. Keep model credentials, tools and network outside the guest. See [AI-64](../docs/runner-pilot-admission.md).

[Closed engine and private MCP decisions](../docs/architecture/closed-engine-and-mcp-decisions.md)
cover AI-70–72 and AI-77. PLATFORM_CONNECTIVITY=air_gapped prevents external
engine admission. Private HTTPS MCP requires a pinned installation and tenant
identity. Isolated TLS checks do not establish customer network acceptance.

`execution_backends.py` registers opt-in `ExecutionBackend.SANDBOX_RUNNER`
(`sandbox_runner`). It reports `configured: false` and fails closed with
`BackendUnavailable` unless `PLATFORM_RUNNER_PROFILES_CONFIG` supplies valid
operator-pinned `Standard`, `Large`, and `X-Large` VM profiles; Playground is
always rejected and no host fallback is permitted.

`runtime/providers/` (`bedrock_adapter.py`, `azure_openai_adapter.py`) and
`direct_config.py` add `direct_bedrock` and `direct_azure_openai` with SSRF/region/host
validation, pre-dispatch `hosted_budget.reserve()`, and fail-closed `UNKNOWN` reservation
retention on ambiguous/malformed usage. Bedrock rejects reserved keys (`max_tokens`,
`max_new_tokens`, `max_gen_len`, `system`, `messages`, `prompt`, `anthropic_version`,
`inferenceConfig`) in `extra_body`, computes `reserved_usd` from the finalized
payload's effective output token limit (applying a `1.25x` input-rate margin when
`system` or cacheable blocks are present), accepts InvokeModel `total_tokens`
matching either `inp + out` or `inp + cache_create + cache_read + out`, and
prices `cache_creation_input_tokens` at `1.25x` and `cache_read_input_tokens` at
`0.10x` input rate. Azure OpenAI disables ambient env proxy trust
(`trust_env=False`) and caps streamed non-SSE response bodies at 4 MiB before JSON
parsing. `resolve_model_for_provider` checks the active provider's catalog before
calling `provider_for_model` so shared IDs (e.g. `direct_azure_openai` `gpt-4o-mini`)
are not rewritten. `runtime/coding_harnesses/` (`contract.py`, `codex_harness.py`,
`cursor_harness.py`) enforces `attempt_capabilities` verification, workspace
containment, `approval_mode` validation in `('suggest', 'auto-edit')` for both
Codex and Cursor adapters, strict per-harness `ALLOWED_EXTRA_FLAGS` allowlists
(rejecting `--`, short flags, and unallowlisted flags), dangerous loader/execution
env key blocking in `env_allowlist`/`env_overrides` (keeping `PATH` forbidden while
injecting read-only `_SAFE_SYSTEM_PATH` = `os.defpath` on POSIX) with
`strip_secrets()` executed after merging overrides, `.cmd`/`.bat` shim rejection in
`run_bounded_subprocess`, hardened stripped-env `_git()` invocations
(`core.fsmonitor=false`, `core.hooksPath=/dev/null`, `core.pager=cat`,
`diff.external=`, `--no-textconv`), process-group isolation and tree-kill on timeout
(`start_new_session`/`os.killpg` on POSIX, `CREATE_NEW_PROCESS_GROUP` +
`taskkill /T /F /PID` with `proc.kill()` fallback on Windows), preserved
`terminated` flags from custom executors, and SHA-256 patch evidence extraction.

`finalize_run` waits for the actual Direct worker exit before saving terminal
task status or invoking completion callbacks. An unsuccessful exit after a
result fails the task. Unconfirmed termination retains process ownership.
`wait_workflow_task` joins the exact local execution thread and checks the
current persisted task, process and reader ownership. The workflow step uses
that proof before publishing its final result or closing a repository workspace.
A synchronous launch failure may settle as undispatched only when the trusted
local adapter confirms no task, process, reader or execution-thread registration.
The trusted host records `workflow_task_cleanup_confirmed` only after its
cleanup boundary, including completed callbacks. Worker-originated events
cannot create this receipt. Prior-attempt identity cannot satisfy recovery.
Prelaunch checks reject terminal or ambiguous workflow lineage, including
delegated tasks; an interactive turn uses its own persisted session binding.

`direct_budget.DirectBudget` receives host-owned `PLATFORM_PROVIDER_TASK_ID`,
`PLATFORM_PROVIDER_AGENT_ID` and the existing provider organization/department
binding. The command builder strips inherited provider context, and shell
tools strip these variables too. For each actual Direct HTTP attempt, after
connector/credential checks, it reserves the full transcript's UTF-8 byte
bound plus 4096 framing bytes and the selected output limit at configured
rates. Anthropic uses twice the input rate for the reservation and charges
cache creation conservatively at that rate. Exact recognized thread recovery
and HTTP 429 settle the rejected attempt at zero before a new reservation.
Incomplete stream, malformed usage or ambiguous transport failure retains
the hold. A confirmed charge above its reservation is recorded and stops
continuation. Model-only authoring/judging remains on its existing separate
host reservation path, with the worker's explicit `--max-budget-usd` checked
against the same request-size calculation. Department-less tasks retain
existing cost reporting. Resuming a verified interactive session uses its
durable active turn receipt, with full private source checks remaining in the
trusted host dispatcher.
The bound relies on configured rates and the provider honoring token limits.

`has_saved_tool_output` matches the exact retained tool-finished availability
marker. `page_tool_output` re-redacts an already-authorized snapshot, caps it
at 256 KiB, and returns up to 8192 characters for pages 0–31 with `next_page`
and `truncated`. The live SQLite API and v5 archive reader reuse this projection.

The optional `PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE` is host-only. The trusted
Direct worker receives it for its own database authority checks. Secret
environment filtering removes it from model-directed shell environments and
overrides the deployment passthrough list. Keep the configuration and its DSN
file outside tool-accessible paths.

Successful Direct API workflow tool calls can retain redacted diagnostic output beyond the inline preview. Read, Glob and Bash supply text before model-side clipping. Worker snapshots are capped at 256 KiB after redaction, stripped from the private worker event before publication, and checkpointed separately. Connector output and paths excluded by preview policy are ineligible. Model tool result limits and content-free activity replay are preserved.

Direct session resume acquires the saved transcript's cross-process lease
before reading it. Windows uses `msvcrt.locking` and POSIX uses `fcntl.flock`.
Session capture and assistant output follow the run's task-linked conversation
across tab changes. Runtime finalization skips chat publication when multiple
matching conversations would make the destination ambiguous.

Direct API workers mark a first provider request rejected with HTTP 429
as `retryable_failure=first_request_rate_limit`. The executor waits for
the original process to exit, and workflow retry requires exit code zero.
Stream interruption, unknown usage, non-429 errors and later model turns
provide no retry marker. A failed task can satisfy cancellation cleanup
once its process and thread have fully stopped.

TaskExecutor persists designated tool, reasoning, usage and preview events
immediately. Other pending subprocess events are checkpointed at roughly
half-second intervals, including during an idle read. The HTTP task stream
tails these checkpoints across workers. Runtime callback subscriptions still
deliver transient events for existing internal consumers.

`event_bridge.publish_runtime_activity` projects committed Direct and hosted
checkpoints into `execution.started`, `execution.thought`,
`execution.tool.start`, `execution.tool.end`, `execution.output` and
`agent.thinking`. It sends task/agent/project attribution and bounded activity
metadata. Text, reasoning content, tool parameters, results and diffs stay in
the task trace. Hosted tool call references are hashed before publication.

Direct tool start and finish events share a generated call ID. The start
event can carry a bounded diagnostic input preview. Write and Edit bodies
stay out of parameter previews. The finish event can carry up to 30,000
UTF-8 bytes of redacted local tool output, its truncation flag, and the
existing diff. Read previews omit paths rejected by the workspace preview
policy. Local file tools use UTF-8 on every host. Connector use/result
events keep their provider call IDs and add the same observation ID.
Global activity, paged history and same-task resume retain metadata only.

Explicit `claude_code_native` personal tasks dispatch through the existing
isolated Claude Hosted broker. A same-task lease covers launch through
finalization. Hosted chat responses are recorded only against a uniquely
linked conversation. See [native checkpoint contracts](claude_hosted/AGENTS.md#personal-native-checkpoints).

Deterministic clone tasks require their server-owned checkout path and
multi-source script containers reject model attachment. The script mount
contains only materialized files under the declared repository aliases.

Interactive workflow turns admit only the persisted workflow-step task and its
private Direct API or Claude Hosted session. The runtime checks a one-time mailbox claim before
resuming, rechecks current authority while the process runs and requires clean
process exit and exact session identity. Model calls run without tools, fork or
escalated permissions. Private turns use task-scoped transcripts and bypass
ordinary chat session capture, supervisor handling and completion callbacks.
Turn settlement follows process termination. Claude Hosted also requires
confirmed container/network removal, or proof it stayed undispatched.
GitHub webhook signing secrets and App private profiles remain on the host
even when they appear in the agent environment passthrough list.
GitLab checkout profiles are also excluded from inherited worker environments.
The repository dependency cache key is host-only, including when it appears
in the agent environment passthrough list.

The common connector bridge also projects `mcp.read_resource` for deployment
profiles. Worker input is an exact resource ID and the connector scope binds the
profile digest. Local shell environments omit the profile pointer.

`MCPBridge` shares run-scoped connector inventory and dispatch between Direct API
and hosted Claude. Direct retains its existing model tool and audit names, bounds
awaiting a call to 45 seconds and redacts connector credentials from returned JSON.
The executor retains ownership of its durable receipt when awaiting a result times
out. CLI-style command and URL configuration cannot authorize a worker connector.
Direct stdio acceptance follows a signed workflow run through the actual worker
and SDK subprocess. It exercises a successful audited read, redaction before
model delivery, provider credential isolation and rejection before transport.

Workflow task launch checks the durable cancellation state before dispatch.
`stop_workflow_task` targets owned tasks and waits for thread and process
cleanup. A cancelled task flag alone does not prove exit. A live process
handle is retained if finalization cannot confirm process exit.
Cancellation sets the task status before signalling or terminating its worker.
Finalization preserves an explicit stop signal across concurrent EOF and
provider errors before persisting task and chat state.

`PLATFORM_STREAM_CHAT_COMPLETIONS=true` enables the OpenAI-compatible chat
transport for Direct OpenAI Chat Completions, OpenRouter and NVIDIA NIM.
The SSE assembler requires one choice, a supported finish reason, final token
usage and `[DONE]`. It assembles tool arguments and preserves private reasoning
before the worker can use the response. Stream failure stops the run with
incomplete usage. Direct OpenAI Responses model routes retain their transport.

Direct API records `tool_started` and `tool_finished` around dispatch to an
inventory-authorized tool. Both events carry a worker-generated `tool_call_id`,
tool `name` and model `turn`. Finish also carries monotonic `duration_ms` and
`outcome` (`returned`, `failed`, `permission_required`, or `interrupted`).
`returned` means the adapter returned a result. A killed process can leave a
start without a finish. The executor checkpoints these observations before
publishing them to subscribers. Local tool inputs and outputs stay out of
the activity events. Governed connector result evidence keeps its existing path.
The opt-in Claude Hosted route forwards provisional SSE through its private
broker and relay, holding the terminal event until accounting and authorization
are confirmed. See [the Hosted contract](claude_hosted/AGENTS.md).
The runtime preserves valid projected tool observations when restarting the
same task ID, so existing one-based tool replay positions stay stable. Other
diagnostics retain their existing reset behavior on that entry point.

The built-in Direct Anthropic default is `claude-sonnet-5-5`. The curated catalog
also offers `claude-opus-5-5` and `claude-haiku-5-5`. These models request adaptive
thinking with provider-summarized display. Saved defaults and explicit IDs keep
their existing resolution rules, including explicit historical IDs. Price and
budget enforcement still use configured model or provider rates.

Direct streaming can project `reasoning_summary` with `status: streaming` and a
`preview_id`. It uses bounded complete-line snapshots with the same workspace
and credential redaction as assistant previews. Anthropic thinking text and
Chat Completions visible reasoning fields feed the preview. Signatures and
opaque reasoning details remain in the provider transcript. A validated final
summary reuses the preview ID. Connector-scoped turns keep final summaries only.
Final visible streamed reasoning can carry `duration_ms` and `duration_source`.
`observed_blocks` sums monotonic intervals between paired Anthropic thinking
block boundaries. `observed_deltas` measures the span between first and last
visible Chat Completions reasoning deltas. A single delta, JSON response,
missing summary or unknown block boundary supplies no elapsed-time claim.
The platform event bus carries only the existing final reasoning metadata.
Hosted Claude also uses the bounded summary preview for explicitly summarized
thinking and redacts its provider credential and broker capability.

Unthreaded Direct Anthropic Messages uses SSE by default. Set
`PLATFORM_STREAM_ANTHROPIC=false` to select the JSON transport. The decoder
assembles the private message, including signed
thinking and tool arguments, and requires a complete stop and consistent usage
before the tool loop can consume it. Provider bodies stay out of progress.
The worker publishes `model_progress` with `turn` and phase `responding` or
`generating`. Interrupted transport stops the run, flags usage as incomplete
and does not retry. The existing Message Threads path keeps its transport.
For repository sandbox turns with tool calls, `assistant_note` preserves
completed assistant text before dispatch, after sandbox secret redaction and a
6,000-character limit. The diagnostic uses `text` and is separate from task
answers and supervisor instructions.
For Direct streams without a connector scope, `assistant_preview` carries `preview_id`,
`turn`, `text`, `complete` and `truncated`. The worker publishes at most eight
partial updates, each after a completed line and local redaction, and one
complete update after a valid response. Preview text is limited to 6,000
characters. Known multiline secrets suppress partial updates. Thinking,
signatures and tool-input deltas stay outside this preview.

Subprocess stdout and stderr are decoded as UTF-8 to match the worker's
encoding. The worker import path uses the host path separator when it
preserves an existing `PYTHONPATH`.

Successful local or repository sandbox `Write` and `Edit` can attach
`diff: {path, patch, added_lines, removed_lines, truncated}` to
`tool_finished`. Snapshots are bounded to 128 KiB and 2,000 lines, and the
redacted unified patch is limited to 32 KiB. Binary or oversized snapshots,
recognized sensitive paths, unsafe sandbox paths and private key content omit
the preview. The tool's output to the model stays unchanged. The replay
projection continues to return content-free tool observations.

Legacy supervisor composition now injects the same runtime_project_reads provider
as backend runtime wiring. Runtime-owned task/agent/project IDs select the persisted
initiator; model question text cannot select or replace it. Unknown personal
identity remains legacy/source-free, not access to task results or filesystem docs.
No provider transport or runtime tool inventory is expanded.

Hosted AI-59 usage evidence rejects malformed or contradictory terminal accounting.
Unknown dispatched usage retains budget reservations; see claude_hosted/AGENTS.md.

## 1. Service Identity & Mission
The **Runtime & Execution Service** (`runtime/`, `runtime_adapter.py`, and `runtime_providers.py`) manages the lifecycle of autonomous agent execution behind a clean, provider-agnostic abstraction. It decouples high-level orchestration from concrete LLM execution runtimes, resolves logical model capability tiers, bridges prompts into sandboxed subprocesses, parses streaming JSON events, intercepts clarification questions, and manages stateful session resumption.

---

## 2. Core Capabilities & Architecture

* **Provider-Agnostic Runtime Abstraction (`protocol.py` & `registry.py`)**:
  * Formal `@runtime_checkable` `RuntimeAdapter` protocol standardizing task execution lifecycle (`start_task`, `get_run_status`, `resume_task`, `cancel_run`, `list_runs`).
  * `RuntimeRegistry` manages registered engines (`claude_code` default), allowing alternative future runtimes (e.g. OpenAI, local LLM engines) without modifying orchestration or hierarchy logic.
* **Curated Enterprise Model Catalog (`runtime/models.py`)**:
  * Exposes `MODEL_CATALOG` covering top-tier models across multiple providers:
    * **Anthropic**: Claude 4.5 Sonnet, Claude 4 Sonnet, Claude 4 Haiku.
    * **OpenAI**: GPT-4o, o3-mini.
    * **Google Gemini**: Gemini 2.5 Pro, Gemini 2.5 Flash.
    * **Local Ollama**: Llama 3.3 70B (Local), DeepSeek R1 (Local).
* **Model Policy & Intelligence Tiers (`model_policy.py`)**:
  * Decouples agent definitions from vendor-specific model identifiers.
  * Exposes canonical `ModelTier` categories (`tier:architect`, `tier:worker`, `tier:developer`, `tier:executive`, `tier:fast`).
  * `ModelPolicyResolver` dynamically translates logical tiers to the appropriate provider model at execution time.
* **Process Sandboxing & Provider Routing (`runtime_providers.py` & `claude_adapter.py`)**:
  * Configures provider environments (`native`, `free_claude_code`, `anthropic_api`, `custom_gateway` such as LiteLLM).
  * Injects `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN` transparently.
  * Enforces directory boundary restrictions via `--add-dir` pointing to the designated project workspace.
* **Stream-JSON Event Pipeline**:
  * Spawns dedicated daemon reader threads per process to consume stdout in real-time.
  * Emits typed events (`thought`, `tool_use`, `result`, `error`) to in-memory queues and persistent event streams.
* **Question Interception & Multi-Turn Resumption**:
  * Tracks `runtime_session_id` (and backward-compatible `claude_session_id`) across executions.
  * Intercepts `ask_supervisor` tool calls or unresolved questions in the model's output.
  * Rather than closing the task with exit code 0 as a false `COMPLETED`, it suspends execution into `WAITING_INPUT`.
  * Re-activates suspended tasks using `resume_task` with full conversational memory and file edit history.
* **Execution defaults (command_builder.py, workspace_policy.py)**:
  * `PLATFORM_DANGEROUSLY_SKIP_PERMISSIONS` defaults to `false`; the bypass is opt-in per environment or per agent. Without it, CLI runs auto-approve only the mapped `allowed_tools`.
  * Managers/orchestrators (`allowed_child_ids` or role `ROOT_ORCHESTRATOR`/`MANAGER`) always receive Bash for delegation; with an empty list they get `SAFE_WORKSPACE_TOOLS` (Read, Write, Edit, Glob, Grep, AskUserQuestion) plus Bash.
  * A legacy `"*"` entry maps to `SAFE_WORKSPACE_TOOLS`, never to every tool. New workflow runners are created with that explicit set and no Bash.
  * The direct worker's Bash runs when `Bash` is in `--allowedTools` or the bypass is set, matching CLI approval semantics.
  * Working directories resolve through `workspace_policy.resolve_workspace`: absolute paths inside `PLATFORM_WORKSPACE_ROOTS` (os.pathsep-separated) or the always-allowed `workspaces`; `/` and the home folder itself are refused as roots. Out-of-root paths raise `WorkspacePolicyError` and fail the run; directories are created only inside a root. Runs without a path use `workspaces/default`, never the server's cwd.

---

## 3. Interfaces & Contracts

### Composed subprocess runtime

`runtime_adapter.py` retains the compatibility exports `ClaudeCodeRuntimeAdapter`, `runtime_adapter`, `AgentRun`, `TaskStatus`, provider setting keys, `extract_supervisor_question`, `summarize_runtime_event` and `build_task_progress_payload`. The stateful adapter owns active run/process/queue/thread maps and retains start/resume/cancel/status/subscription entry points. It composes focused collaborators rather than inheriting implementation fragments:

| Module | Responsibility |
|---|---|
| command_builder.py | Runtime provider precedence, gateway settings, sanitized environment, workspace selection and CLI/system-prompt construction |
| questions.py | Structured permission/tool/text clarification recognition; direct and nested tool events share one input/question/options interpreter |
| progress.py | Runtime event summaries and task progress payloads |
| output_stream.py | Stream-JSON parsing, raw-output events, reader queue metadata and end-of-output signaling |
| execution.py | Subprocess launch, result/token/cost handling, session capture and one shared supervisor/waiting-state handler |
| finalization.py | Final timestamps, run/chat persistence, completion notification and resource-map cleanup |
| processes.py | Shared terminate/wait/kill policy used by execution cleanup and cancellation |
| subscriptions.py | Per-subscriber bounded queues, callback threads, real unsubscribe and run-close signaling; subscriber queues never consume executor input |
| services.py | RuntimePersistence/RuntimeConfiguration protocols and RuntimeServices integration ports |
| legacy_services.py | Lazy compatibility adapters for persistence/config/model policy/skills, supervisor resolution and optional backend event/completion integration |

`ClaudeCodeRuntimeAdapter(services: Optional[RuntimeServices] = None)` accepts explicit integration ports. `configure_services(services)` replaces them before runs start and updates command construction wiring. Application startup may use `dataclasses.replace(adapter.services, ...)` to retain default model/skills/session adapters while replacing event, supervisor and persistence integration.

Required RuntimeServices providers are `database()`, `configuration()`, `resolve_model(model)`, `skills_prompt(skills)` and `capture_session(run, session_id)`. Optional callbacks are `emit(**EventService.emit_kwargs)`, `publish_chat(run, persisted_message)`, `supervisor(**resolve_or_escalate_question_kwargs)` and `complete(run)`. The legacy `on_task_completed` callback takes precedence over `complete`. Missing event/chat/completion callbacks skip only their delivery; missing or failing supervisor resolution leaves the run in WAITING_INPUT addressed to HUMAN_OPERATOR, retaining its question/session for resumption. An AUTO_RESOLVED question preserves RUNNING; other resolver results preserve WAITING_INPUT and the explanatory result. No unavailable dependency creates a fabricated COMPLETED result.

Default services are lazy: importing or constructing the runtime facade does not import backend dependencies, initialize persistence or create a supervisor resolver. Concrete optional backend coupling is confined to legacy_services; explicitly composed runtime execution/command/reader modules do not import backend services. Legacy defaults retain the historical dynamic integration for standalone callers until the composition root supplies replacements.

The command builder continues to put the PoC root (the parent of `runtime/`) in subprocess PYTHONPATH, and its Windows fallback still resolves `lms`, preserving path semantics after relocation. Output draining accepts either text lines from Popen(text=True) or bytes, avoiding an unconditional bytes decode on remaining text output. Event callbacks receive a fan-out after the executor appends each event to the canonical run. They no longer race the executor for its result/session events. Each subscriber has a 1000-event queue; overflow stops that optional subscriber and logs a warning rather than blocking execution. Unsubscribe removes its listener and stops its thread; finalization/cancellation close run listeners. The callback API does not replay historical events. Existing terminal states, session fields, CLI permission flags, provider precedence and persistence ordering are retained. Source extraction does not establish runtime resilience or behavioral verification; no tests, build, lint, import execution, type checking or application startup were run under the user's restriction.

### Key Usage Pattern
```python
from backend.dependencies import get_runtime_adapter, get_model_policy_resolver
from runtime.model_policy import ModelTier
from runtime.models import MODEL_CATALOG

# 1. Obtain runtime adapter via DI bridge (returns RuntimeAdapter protocol)
adapter = get_runtime_adapter()

# 2. Resolve capability tier or pass directly
model_resolver = get_model_policy_resolver()
resolved_model = model_resolver.resolve(ModelTier.ARCHITECT, runtime_id="claude_code")

# 3. Start task (returns immediately with run_id)
run_id = adapter.start_task(
    agent_id="qa-specialist",
    project_id="shop-app",
    prompt="Run test suite and report failures"
)

# 4. Resume paused task after supervisor or human provides answer
resumed_id = adapter.resume_task(
    run_id=run_id,
    answer="Use the test database at localhost:5433"
)

# 5. Query status
run = adapter.get_run_status(run_id)
# run.status in (QUEUED, RUNNING, WAITING_INPUT, PENDING_APPROVAL, COMPLETED, FAILED)
```

---

## 4. Invariant Rules & Guardrails
1. **Provider-Agnostic Abstraction**: Orchestration and API layers must depend on `RuntimeAdapter` and `ModelPolicyResolver`, never directly coupling to subprocess flags or vendor-specific model strings.
2. **Never Fake Completion**: If a model asks a question or encounters an ambiguous requirement, the runtime MUST NOT mark the task as `COMPLETED`.
3. **Deterministic Cleanup**: Subprocesses must be terminated cleanly on stop events or process failure (`terminate` followed by `kill` after 5s timeout).
4. **Session Preservation**: Every execution must record its `runtime_session_id` to guarantee zero-loss restart capability.
5. **Non-Blocking Execution**: `start_task` and `resume_task` must return immediately with a `run_id` and execute actual inference inside background threads.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any runtime adapter logic, model catalog entry, capability tier mapping, or subprocess lifecycle code in `runtime/` is modified, the developer or agent **MUST** update this `AGENTS.md` file within the **SAME commit**.

## Final parent review corrections
Provider selection precedence is owned by runtime_providers.resolve_provider_selection and reused by setup reporting and command building; setup reporting does not import the concrete execution singleton. Runtime shutdown stops admission, cancels known runs, closes subscribers and joins tracked execution threads with bounded waits. Same-run execution attempts serialize across prior finalization so automatic session resumption cannot race old process-map cleanup. stderr is drained without retaining unbounded/secret content; termination waits are bounded. Subscriber queues remain independent of execution input; terminal subscriptions close and already-terminal runs do not create idle listeners. Explicit result is_error produces FAILED. Reader completion owns the output-end marker, avoiding premature failure before final output drains.

Unavailable supervisor callbacks leave WAITING_INPUT rather than failing or completing a clarification. Composed backend fallback stores a HUMAN_OPERATOR interaction. These corrections were reviewed in source only, not exercised.

Required declared agent skills no longer silently disappear on enrichment failure: missing/unresolved context raises an explicit runtime failure before subprocess launch. Optional backend wiring supplies the skill-context callback. This change is source-reviewed only.


## Integration of current master capabilities

## Optional Playground runtime capability
`RuntimeCapabilities.supports_playground` defaults to false. `PlaygroundRuntimeAdapter` extends the base protocol with `start_playground_task(agent_id, task_id, prompt, workspace)`; existing adapters retain the base contract. ClaudeCodeAdapter advertises support and delegates to ClaudeCodeRuntimeAdapter. The command uses fresh print-mode inference, `--safe-mode`, an empty `--tools` inventory, `--strict-mcp-config` with empty servers, disabled hooks/skills discovery/Chrome, empty setting sources, `dontAsk`, and no session persistence. Agent system prompts and explicit skill text are retained; inherited hierarchy delegation instructions are omitted. The subprocess cwd is the ephemeral workspace. Permission bypass settings cannot override this command. Playground tasks cannot use ordinary start/resume paths. Model errors and missing-input requests fail locally without supervisor routing. Playground does not modify normal agent conversations or invoke orchestration completion callbacks. This requires a CLI supporting these flags; unsupported CLIs fail rather than retrying with broader permissions. These controls disable agent tools; they do not claim OS-level network isolation of the model provider client.

### Runtime diagnostics and buffered output
The stdout reader accepts text or byte streams for buffered output remaining after process exit, without calling decode on text. A dedicated daemon drains stderr into a bounded tail (30 lines, up to 2000 characters each), avoiding stderr pipe deadlocks; terminal task records include a stderr event and diagnostic failure text. The event consumer waits for reader completion/queued events before treating process exit as missing output. Playground uses the same checkpoint cadence as other subprocess runs. Real subprocess regression tests exercise buffered text and large stderr streams without model calls.

Cancellation errors use neutral wording (Task cancelled) because cancellation can be initiated by timeout handling as well as an operator. Playground timeout errors name the timeout duration and direct the user to runtime events and the provider connection.

## Workflow Assistant model-only generation
AuthoringModelSelection (frozen model_id/provider_id) is separate from execution agents. Optional AuthoringRuntimeAdapter exposes get_authoring_models and infer_authoring(selection,prompt,system_prompt,response_schema,timeout_seconds,max_budget_usd,is_cancelled,authoring_context). Base RuntimeAdapter compatibility is unchanged. The configured provider and curated catalog/aliases determine available routing choices; runtime checks the pair before spawning. Unsupported upstream deployments fail visibly, with no model fallback. An ephemeral internal AgentConfig only adapts the existing CLI builder; it is never loaded from/saved to agent persistence.

Without authoring_context the inference remains tool-free. With a trusted parent-created context it creates a private mode-0600 context file and a strict MCP configuration for backend.workflow_assistant.mcp_server, launched by the current Python interpreter. safe-mode is removed because it suppresses MCP customizations; restricted mode, empty built-in tools, empty setting sources, disabled hooks/skills/Chrome and exact allowedTools limit access to workflow_catalog/workflow_schema/validate_workflow_yaml. Only that internal server is configured. The model never receives file/shell tools or external connector tools. Provider networking remains necessary; this is not OS-level network isolation.

AuthoringInferenceResult contains output,tokens,nullable cost_usd,cost_source,model,error_code/error_message. A new POSIX process group covers CLI and MCP descendants; termination/kill and temporary-directory cleanup occur on result, error, timeout or cancellation. No AgentRun, Office event, agent conversation or normal completion callback is created. The MCP server verifies current user rights/job RUNNING/deadline per call. The parent independently checks required tool calls and the selected validation_id and stored candidate hash against the current generation. Actual SDK stdio tests and live-provider smoke calls are separate checks.

### Integrated component ownership and verification limits

Model-only inference is implemented in `authoring.py`, exposed through facade methods `get_authoring_models`, `infer_authoring(selection, prompt, system_prompt, response_schema, timeout_seconds=120, max_budget_usd=None, is_cancelled=None, authoring_context=None)` and `_read_authoring_process`. It uses the existing injected command/model services and shared process maps/authoring lock, never ordinary AgentRun dispatch. Runtime shutdown also cancels authoring admission/reads and terminates tracked authoring process groups.

`playground.py` owns `start_playground_task(agent_id, task_id, prompt, workspace)`. Its threads are tracked by the existing runtime shutdown owner and serialized with existing per-run locks. `TaskExecutor` accepts `playground_workspace` and suppresses supervisor routing/session capture; finalization persists playground run state without normal conversation, chat notification or completion callbacks. The command builder has an explicit playground flag before normal permissions/customization injection. The bounded stderr reader now retains the upstream diagnostic tail; this supersedes the earlier note that diagnostics were drained without retained content. Buffered-output, process lifetime, subscription fan-out and source path fixes from the refactor are retained.

The upstream regression tests mentioned above were merged as source only. No tests, import execution, build, lint, startup or model inference were performed during conflict resolution; live behavior remains unverified.

## Direct HTTP providers (2026-10-31)
`runtime_providers` additionally registers `direct_anthropic`, `direct_openai`, `direct_nvidia`. They require server `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `NVIDIA_API_KEY` respectively, plus finite non-negative `<PROVIDER_ID_UPPERCASE>_INPUT_USD_PER_MILLION` and `_OUTPUT_USD_PER_MILLION`. Detection checks configuration, not live model access. Keys are not saved to settings or returned to the browser. Provider URLs are fixed HTTPS vendor endpoints. Existing `anthropic_api` remains the legacy CLI-with-API-key provider.
Agent environment hygiene (`env_hygiene.strip_secrets`): CLI and direct-worker subprocess environments drop every variable whose name looks like a credential (SECRET, TOKEN, PASSWORD, API_KEY, PRIVATE_KEY, CREDENTIAL, SIGNING, *_DSN, DATABASE_URL), keeping only the selected provider's credential (`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_API_KEY` as set by `build_provider_env`, the direct provider key var, and `CLAUDE_CODE_OAUTH_TOKEN` for native). The direct worker's Bash tool receives no credentials at all and no `PLATFORM_API_SESSION_*`/`PLATFORM_CONNECTOR_*` variables. Operators may pass specific names through with `PLATFORM_AGENT_ENV_PASSTHROUGH` (comma-separated); doing so exposes them to model-directed tools.

`direct_config` owns metadata/model validation/pricing; `direct_http` owns Messages and chat-completions wire formats; `direct_worker` owns a bounded 40-turn real tool-call loop; `direct_tools` owns local workspace tools; `direct_sessions` owns private persisted transcripts. Command construction selects `sys.executable -m runtime.direct_worker` for direct IDs. Default/CLI aliases/logical tiers use the saved `runtime_model_<provider_id>`; explicit model IDs are preserved (NVIDIA strips only the legacy `nvidia_nim/` prefix). No model deployment or tool-call support is fabricated.
Local inventory: Read/Write/Edit/Glob/Grep/Bash/AskUserQuestion filtered by the existing mapped allowedTools. File operations reject workspace traversal and symlink escape; Bash uses the assigned working directory but is not an OS filesystem/network sandbox. Shell execution without the existing skip-permission flag pauses for supervisor input. HTTP client keys are removed from the shell environment. No inherited CLI MCP servers/hooks/extensions are loaded. Unknown requested tools fail; tool errors return real errors. Playground has no tools or persisted session.
Worker events reuse the shared JSON session/tool/result contract, lifecycle persistence, cancellation and subscriber delivery. POSIX workers and descendants use a process group. Requests have bounded connection/read timeouts and no paid automatic retries; token deltas are not streamed, but tool/result events are emitted per response. API sessions use `api_<uuid>` IDs, private 0600 transcript files beneath database-adjacent runtime_sessions/hashed-tenant-agent-scope, bind provider/model/scope, and reject cross-method/model resumption. Fork copies context into a new ID. Start a new session after changing execution method.
Costs are calculated from configured token prices and returned usage, not an upstream invoice; ensure rates match each assigned model. Missing/invalid rates prevent direct inference. Result clarification is interpreted after token/cost extraction. No runtime verification was performed.

## Direct HTTP API providers & provider-scoped models (2026-10-31)
`DIRECT_PROVIDERS` in `runtime/direct_config.py` defines `direct_nvidia` (`NVIDIA NIM`), `direct_anthropic` (`Anthropic`), `direct_openai` (`OpenAI`), and `direct_openrouter` (`OpenRouter`), along with `PROVIDER_MODELS` (including verified NVIDIA NIM endpoints `nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3-ultra-550b-a55b`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `nvidia/nemotron-3.5-bolt-e4b`, `mistralai/mistral-large-4-1t-a52b`, and `poolside/laguna-xs-2.1`) and `DEFAULT_PROVIDER_MODEL`. `resolve_api_key(provider, db)` resolves API keys from server environment variables (`NVIDIA_API_KEY` / `NVIDIA_NIM_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`), platform settings (`runtime_api_key_<provider>`), or `~/.fcc/.env`. `rates(provider, model)` now uses explicit pricing policy (see Session and model-call pricing below), and `resolve_provider_selection` maps legacy CLI provider selections to Direct HTTP API providers so runs execute via `runtime.direct_worker` rather than spawning the `claude` CLI binary. `resolve_model_for_provider` maps aliases (`default`, `sonnet`, `opus`, `haiku`, `fable`), logical tiers (`tier:*`), retired NVIDIA model IDs, and cross-provider model IDs to the active provider's configured model. `direct_http.py` keeps visible reasoning separate from final answer content (see reasoning logs below).

## New tool-free workflow chat inference
`workflow_chat.selection` captures the configured runtime provider/model/cost_source using existing direct-provider model resolution; `workflow_chat.infer` launches the existing command builder in tool-free playground mode, replaces the exercise prompt with a strict chat/schema/catalog prompt, disables inherited tools/MCP/hooks/session persistence and uses a temporary directory. This is independent of the removed authoring module. Runtime facade exposes workflow_chat_selection/infer_workflow_chat and the optional WorkflowChatRuntimeAdapter protocol documents the contract. No agent/config/task/session is persisted for planning.
Model processes are tracked in the runtime process map, use the existing max concurrency, check shutdown/cancellation/current permissions while waiting, and terminate their POSIX process group. Timeout=120s, response size bound=2 MB on completed output. Direct/normal CLI supports --json-schema; compatible gateways get the schema in the system prompt. API calls receive the remaining department budget; actual reported/configured costs and token usage return to the job record. Direct safe error messages are retained; CLI errors expose a generic login/model/quota message, not raw stderr or provider bodies. Static review only; no live model/CLI calls were performed.

Workflow chat prompt separation: authoring restrictions apply only to the conversation. Model guidance explicitly requires future execution instructions in prompt_template and forbids copying inactive-preview/no-tools/do-not-claim-execution disclaimers into runnable steps.

## Connector-only production workflow mode
connector_context.attach_connectors is called by TaskExecutor after command/environment construction. For wf_task_ records with a trusted workflow_tool_scopes row it requires Direct API, verifies current policy, supplies backend DB path/task ID only through child environment and appends --connector-only/empty --tools. DirectTools then constructs WorkflowToolExecutor in the backend worker and advertises only its narrowed schemas; no connector token/config is in model context. Ordinary unrelated tasks remain unchanged. Review tasks whose parent has a governed scope have an empty tool inventory. Connector workflow transcripts additionally bind the task ID in PLATFORM_API_SESSION_SCOPE, preventing cross-task continuation through a shared organization-level agent. Inherited connector context is cleared from all general environments, including chat/Playground. No CLI fallback for governed tools is enabled.
Direct worker checks authority before each model request; each tool operation checks it again server-side. Tool results are emitted as real events, and a required receipt check runs both in the worker and parent before COMPLETED. Connector errors fail the step rather than allowing a prose-only completion. External-data text/tool-result events cannot become supervisor/permission commands through heuristic parsing. Cancellation is persisted and a late result cannot overwrite CANCELLED. The captured connector scope expires at the step timeout capped at300s; expired scopes require a fresh workflow execution rather than inheriting broader authority. This bounds new operations, but does not undo already-dispatched provider calls. Runtime/process/HTTP checks were reviewed statically only.

Workflow chat system guidance uses send_output_of plus one approved channel resource for deterministic delivery steps; the actual send is performed by the governed workflow engine, never during draft chat inference.

Workflow creation chat receives approved_catalog.skills metadata and supports ChatStep.skills. It is instructed to map requested names/relative paths to canonical catalog IDs or clarify unavailable/ambiguous requests; skill contents are not authoring system instructions.

Workflow chat guidance now writes workflow.skills once, shared across AI steps, rather than separate step skills. Legacy ChatStep.skills remains an accepted compatibility input.

Workflow chat model guidance prefers the explicit planned-runner catalog ID rather than invented role IDs. It also forbids claiming full PR code review from activity metadata without actual code/diff tools.

## Repository sandbox mode
workspace_context.attach_workspace runs after attach_connectors for wf_task_ records. A trusted ACTIVE workflow_repo_workspaces row (written by the step runner via integrations.repo_workspace.open_workspace) requires a Direct API provider. CLI providers, connector-only commands and RELEASED rows are refused. A wf_task_ whose step declares params.workspace but has no row is refused before inference. The command gets --add-dir <host worktree> and --sandbox-container repo_sbx_<24 hex>; the system prompt's host path becomes /workspace/repo and a sandbox contract is appended. The worker's cwd is an empty per-workspace directory, never the checkout, because `python -m` imports from cwd. DirectTools builds sandbox_tools.SandboxTools; every local tool (Bash/Read/Write/Edit/Glob/Grep) then runs through `docker exec` with credential-stripped client env. Bash still requires dangerously_skip_permissions. Grep is POSIX ERE (grep -rnIE, <=100 lines), Read is <=1 MB, timeouts kill the exec client only (the container is removed at step end). Static review only.

## Workflow model override and secret redaction
TaskExecutor calls workflows.settings.model_for_task before model resolution. For wf_task_ runs whose workflow sets a non-default model, agent_config.model is replaced, and the existing tier/provider resolution then applies. Invalid settings fail the run. attach_workspace adds --sandbox-redactions <host 0600 file> when the workspace has secrets, and appends allowlisted hosts plus secret variable names (never values) to the system prompt. SandboxTools loads the redaction map (longest values first) and replaces values of 4+ chars with [REDACTED:NAME] in every tool result.

## Provider-visible reasoning logs (2026-11-01)
`direct_reasoning.py` owns model-family thinking configuration, OpenAI Responses history conversion and visible-summary extraction. Known adaptive Claude families request summarized thinking; explicit legacy Claude 3.7 Sonnet and older Claude 4 IDs use <=2048 thinking tokens strictly below max_tokens, and omit thinking when max_tokens <=1024. Unknown models retain defaults. OpenAI o3 (excluding o3-mini), o4 and GPT-5+ families use /responses with reasoning.summary=auto, store=false and encrypted continuation inclusion; other models retain chat/completions. Legacy chat tool histories convert to Responses function-call/output items. New output items (including phase and encrypted continuation) remain in private session transcripts and replay unchanged. OpenRouter requests enabled/non-excluded reasoning. Compatible responses expose reasoning_content/reasoning or visible reasoning_details only, excluding encrypted details/signatures.
After each completed response, direct_worker emits {type: reasoning_summary, provider, model, turn: 1..40, status: available|not_returned, content: string}, before truncation handling/tools. Sandbox redaction applies to content. TaskExecutor appends it to AgentRun.events and checkpoints via save_task_run even outside Playground. Existing scoped execution reads/export expose it; no schema/endpoint changes. progress.py summarizes it. Reasoning-only output is no longer promoted to a final answer. No paid automatic retry/model fallback. Summaries arrive per completed model call, not live token deltas; availability depends on provider/model/account. Pre-response errors retain existing failure behavior.
Source cases in test_direct_reasoning.py cover history/tool conversion, opaque continuation isolation, missing summaries and model configuration. No tests/build/typecheck/startup/inference executed.


## Session and model-call pricing (2026-11-01)
`direct_pricing.py` resolves PLATFORM_MODEL_PRICING_JSON[provider][exact_model] first (input/output USD per million), provider INPUT/OUTPUT_USD_PER_MILLION env next, then the fixed direct_nvidia hosted prototyping API's documented free-endpoint rates [0,0] (https://docs.api.nvidia.com/nim/docs/product). Missing prices for other providers return None, never implicit zero. Partial/negative/nonfinite rates fail. Optional reference_input/reference_output per model are a separate comparison estimate, never budget spend. OpenRouter usage.cost, including explicit zero, overrides the configured estimate for that call. Cache/service-tier differences can make configured flat-rate estimates differ from billing. No live price discovery or guessed commercial value.
Each completed response emits usage {provider,model,turn,input_tokens,output_tokens,cost_usd:null|number,source:PROVIDER_REPORTED|CONFIGURED_ESTIMATE|FREE_ENDPOINT|UNAVAILABLE,source_url,rates_per_million,reference_rates_per_million,reference_cost_usd,cost_summary,session_cost_summary}. Summaries include cost_usd (null if incomplete), known_cost_usd, complete, calls, input/output tokens, optional reference_cost_usd, and status unavailable|free|estimated|reported|no_usage. Result events retain these two summaries plus pricing_status and numeric total_cost_usd only for known run costs. TaskExecutor checkpoints usage immediately and updates run token/cost counters; cost_source remains API_KEY for department budget accounting. Zero-valued result costs are preserved rather than lost by truthiness fallback.
DirectSession privately persists usage_calls and prior_usage_unknown beside messages. Resume adds new charges without charging historical calls again; replayed history token usage is included in each new provider response. Fork copies context but starts a new spend ledger. Legacy transcripts lacking a ledger retain prior_usage_unknown; no historical cost is fabricated. No new SQLite columns. Ephemeral inference keeps run accounting but no transcript. Unpriced budget-limited calls fail before inference; unbudgeted calls can log unavailable costs. Provider detection permits configured credentials with a pricing warning; malformed pricing remains unavailable. No tests/build/typecheck/startup/provider calls executed.


## Truthful governed completion (2026-11-01)
workflow_chat model guidance selects typed repository workspace mode for file/code work and required_outcome=pull_request for PR creation, using only catalog-granted workspace operations; missing grants require clarification rather than a misleading ready workflow. direct_outcomes.py defines a final JSON contract for connector-only runs: {status:completed|blocked,output:string,blocker:null|string}. The worker unwraps completed output only after this contract passes and actual connector receipt checks succeed; blocked, missing/invalid status, empty output or any blocker returns is_error=true so the task fails and dependents do not run. This is a model-declared outcome check, not proof of arbitrary natural-language objectives; declared PR outcomes additionally require backend workspace receipts. Plain non-JSON finals in connector runs now fail closed rather than being treated as success. Tools/inference remain unchanged; no auto-retry or new authority. No runtime verification performed.


Workflow chat model instructions explain workspace_readiness errors and that configuration-only diagnostics do not establish Docker/provider connectivity. No model invocation or tests performed.


Workflow authoring is generic and follows the current user request: changes, deliverables, acceptance criteria, dependencies and requested notifications. No version-bump defaults, release policies or fixed notification sequence are imposed. Execution inspects real files and repository instructions, preserves unrelated work and clarifies material missing requirements. Changes sharing a checkout remain in one workspace step because separate steps use independent clones; dependencies do not transfer uncommitted files. Requested PRs use write workspaces with required PR receipts and remain drafts. Notifications report actual exposed milestones and returned URLs. Workspace repository references stay separate from connector resources. This supersedes the earlier version-bump-specific guidance. No saved workflow/grants were modified and no tests/build/typecheck/startup/model calls were performed.


Workflow chat generation now uses destination.notify_mode to configure lifecycle updates (EACH_STEP for start/middle/done, START_AND_COMPLETE, COMPLETION_ONLY, NONE). It must not emit synthetic progress-only message stages. Explicit channel-action steps remain for independent business deliveries. Actual engine events and receipts drive reports, without model calls for progress. No generation/model/test calls performed.

## Organization credentials supersede global runtime configuration (2026-11-03)
`command_builder.organization_settings` uses storage.runtime_settings.OrganizationRuntimeSettings. Selection is explicit agent provider, inferred model provider, then organization default; organization runs require Direct API and a stored organization key. Server defaults/environment/FCC/legacy CLI selection are not fallbacks. TaskExecutor binds the current stored agent organization and rejects conflicting run/config/project organizations. Model defaults use the organization settings port. Workflow chat selection now requires organization_id, propagated from verified user/stored job to the temporary AgentConfig. `direct_config.resolve_api_key` accepts only a scoped credential port; no implicit database/environment lookup. The trusted parent decrypts the selected key and passes it with PLATFORM_PROVIDER_DB/ORGANIZATION/VERSION to the worker. `configuration` checks current row/version before every HTTP request; revoke/replace blocks the next request, not an already in-flight call. Encryption master key/other provider keys are stripped from worker env; all credentials and PLATFORM_PROVIDER_* are stripped from model-directed shell/container env, overriding passthrough. See docs/organization-provider-credentials.md. Existing global-credential tests are not a compatibility guarantee and require scoped fixtures. No tests/build/import/typecheck/startup/model calls performed.

## Execution engine inventory and admission
execution_backends.py defines immutable ExecutionBackend IDs direct_api/claude_code/codex_cli/antigravity_cli, frozen BackendDescriptor and BackendUnavailable. backend_catalog is source-only metadata, not installation/live verification. Direct API is the only implemented engine. Claude Code transport is planned claude_agent_sdk (SDK supervises a Claude CLI subprocess), Codex codex_exec, Antigravity agy_headless. Pending engines fail require_backend without fallback. TaskExecutor resolves persisted workflow/Playground/review lineage through workflows.backend_policy and gates before launching; accepted tasks record execution_backend {backend,transport}. Existing RuntimeAdapter registry, credentials and model selection stay separate. No SDK imports/installations or host-CLI path added. Full next-stage isolation/proxy requirements: docs/execution-backends.md. No runtime checks.

## Hosted Claude read-only backend
execution_backends marks claude_code implemented in source. Its descriptor
reports static Linux/flag/image readiness. TaskExecutor routes the engine to
claude_hosted.execution without building a Direct API environment. The broker
owns the real provider key. Tool-free personal and interactive workflow
profiles use native checkpoints. See [hosted runtime contracts](claude_hosted/AGENTS.md).

## Strict connector completion and diagnostic recovery
direct_outcomes.WorkflowOutcome requires exactly status (completed/blocked), output (nonempty <=60000) and blocker (required null|string <=8000), strict types/no extras. Text JSON rejects duplicate keys and prose wrappers; one whole JSON fence is allowed. Any non-null completed blocker fails. final_outcome tuple contract is preserved. completion_validation.ConnectorFinalizer advertises server-only platform_workflow_finish; it never enters MCP/connector dispatch or creates receipts. One invalid final may trigger one formatting-only pass with only that tool, bounded by existing usage/budget/deadline/40-turn limits and fresh receipt/policy checks. Mixed internal/external calls fail without execution; external calls during formatting fail; blocked outcomes do not retry. direct_worker closes internal tool turns in private history. completion_validation events preserve a <=4000-character best-effort-redacted candidate preview, validation code/attempt/recovery action, length/hash, never the full provider response. execution.py checkpoints these events immediately. See docs/connector-completion.md. No provider/test/runtime verification executed.

Chat-compatible and Responses wire parsing preserve raw platform_workflow_finish argument JSON for the strict outcome decoder (including duplicate-key checks), while all ordinary tool inputs retain their existing json.loads contract. No provider call executed.

## Direct API session lease

`direct_sessions.session_lease` holds an exclusive nonblocking lease before loading resume or fork history and while updating an active persistent session. The private lock path binds the existing session scope to the session ID. `file_lock.file_lease` uses a one-byte Windows CRT lock or a POSIX advisory file lock. Concurrent access returns the existing busy error, and closing the descriptor releases the lease. The lease is local to the host filesystem.

Direct transcripts are written as UTF-8 through a short, private temporary file in the same directory, then atomically replaced at the existing scoped path. Reads fall back to the host default encoding for legacy transcripts that fail UTF-8 decoding. Short temp names avoid exceeding the Windows path limit when the permanent session path already fits.

## Opt-in Anthropic Message Threads
`anthropic_threads.py` reads organization `runtime_message_threads_enabled` (default false) for direct_anthropic only. The existing httpx transport adds message-threads-2026-08-12; create sends full history, continue sends only the suffix and omits system/tools. Private DirectSession JSON adds thread_state (response cursor, acknowledged message count/prefix digest, configuration fingerprint, organization/credential-version binding, timestamp, pending marker); old records remain readable and forks discard cursors. Pending state is saved before network I/O; completed response/history/usage are committed together by the worker. Configuration changes, expiration, edited prefixes and interrupted attempts create anew; changed configuration removes thinking/redacted_thinking from the wire copy only.
Only recognized pre-inference thread_not_found/thread_already_continued/thread_continue_in_flight permits one replay. thread_unsupported_request permits one full unthreaded request and disables threads for the worker lifetime. Generic 404/timeout/auth/rate-limit errors do not retry. Current connector policy and credential version are rechecked for each HTTP attempt. No connector tool is executed by replay. Refusal, truncated output and pause_turn clear cursors; pause_turn automatic continuation is deliberately unsupported. conversation_transport is checkpointed and rendered chronologically. No streaming, prompt caching, SDK transport or pricing change. No runtime verification performed.


## Tenant workspace and host tool boundary (2026-11-05; supersedes global-root defaults)
tenant_workspace.py resolves server-owned PLATFORM_TENANT_STORAGE_ROOT (default
workspaces/tenants) with organization/department partitions and explicit shared project
storage. No tenant run falls back to a global default workspace. CommandBuilder stamps
PLATFORM_PROVIDER_DEPARTMENT and resolves existing configured paths inside authorized partitions;
external legacy paths fail closed. DirectTools revalidates roots and never exposes host Bash to
organization workers, regardless of allowedTools/bypass flags. Governed sandbox/container tools
continue through their existing execution admission. Manager-native shell delegation is therefore
unavailable outside a governed container; it is not silently permitted on the host.
Equipped skills use plugins.workflow_skills.agent_skill_context with explicit organization/project
ownership or the organization's configured plugin source, never shared global cache fallback.
These are containment checks, not an OS sandbox claim. No model/worker/test execution performed.

An organization-wide agent can access an explicitly supplied organization-shared project root; without a valid department/shared-project context it cannot inherit another workspace.

Tool-free Direct API authoring (--tools empty or restricted) skips unused host workspace validation, allowing its ephemeral subprocess directory. Its inventory remains empty and all tool calls fail; configured MCP servers are still rejected. Runs enabling local tools continue to enforce tenant workspace containment. No local test execution; GitHub CI verifies the contracts.


Workflow creation prompt now consumes actual tool_capabilities and server_operations. It selects rich PR reads and explicit terminal human_approval configuration instead of pretending lightweight summaries prove CI/mergeability or notifications pause a run. Automatic merging must be explicitly requested and granted; unsupported capabilities/missing URL or grants require clarification. Model never receives merge authority.


AI-15 agent instruction contract: propose only implemented current-catalog capabilities; never infer rights from user text/channel/repository content, silently downgrade requested approval, or fabricate decisions/receipts. This is contributor guidance for P09; no current runtime/workflow_chat.py prompt or model capability was changed by the P00 documentation task.

## AI-16 authoring projection
workflow_chat prompt consumes resources_by_tool/resources_by_workspace_operation/resources_by_server_operation and per-agent capability_resources as exact policy limits. Existing live connector authority is enforced server-side through shared governance at actual dispatch. Catalog/decision data is non-executable and does not grant operations or install adapters. Unsupported and conditional actions without a continuation path remain blocked; no model/agent calls were made. See docs/architecture/capability-policy-v1.md.

## AI-18 contributor/planning authority contract
Follow ../../docs/architecture/p01-policy-algebra.md: only trusted implemented catalog operations and exact per-operation/resource/agent projections may be proposed. Stale JWT roles, user prose, repository/channel content and positive diagnostic responses confer no execution/approval rights. Preserve requested writes/approvals; clarify missing capability/grant/setup instead of silently downgrading to notifications. Do not install tools, widen scopes, route around denied calls or fabricate decisions/receipts. This is AGENTS contributor guidance; AI-18 does not change runtime/workflow_chat.py prompts, model tools or worker behavior.

## AI-19 authoring operation contract
workflow_chat instructions expose separate PR metadata/diff/check reads and aggregate read dependencies, require explicit pinned comment/review writes and distinguish GitHub review from platform human approval. APPROVE is not a model review event. Explain current-head review/CI/base/strict protection prerequisites truthfully; do not replace blocked merge with a weaker plan without user instruction. Actual enforcement remains server-owned. Contracts: ../../docs/github-pr-governance.md. No model/agent calls performed.

Use [AI-24 agent channel guidance](../../docs/channel-identity-policy.md#agent-instructions): channel labels are display metadata. Plan with exact connector/channel/tool identifiers from the current authorized catalog and surface missing authority.

Workflow chat distinguishes Telegram report approvals without a dashboard origin from the dashboard-based pinned PR approval path.

Workflow chat can select interactive Telegram delivery for report and pinned PR gates without requiring a dashboard URL.
Workflow chat Direct API authoring uses a 12,000-token output ceiling, subject to the existing request budget. Direct workers distinguish token exhaustion, provider filtering, and other incomplete responses.
Workflow chat uses depends_on for analysis inputs and reserves send_output_of for explicit channel delivery.
Workflow chat declares only the aggregate get_pull_request_review tool for combined PR evidence. The server enforces its dependency grants and completion receipts.
For author-filtered PR monitoring, Workflow Chat generates a server-executed discovery step and a receipt-scoped review dependency.
Receipt-scoped PR reviews extend the connector completion schema with eligible_pull_numbers, validate candidates against the frozen batch, and serialize findings and eligibility on the server. The formatting-only retry uses the same schema.

Agent context assembly passes the agent department and supervisor ID to plugin resolution. Tenant custom skills are read from scoped SQLite storage.

Production and Playground share tenant-scoped agent skill enrichment, including project and inherited plugin source checks.

Workflow Chat directs the authoring model to select explicit tool/resource pairs from the authorized connector and agent catalogs and ask for clarification when no pair is available.

The Workflow Chat planner places a dashboard checkpoint before authored GitHub comment and review writes. It chooses tool/resource pairs independently of approval and never presents acceptance as a permission grant.

AI-42: the planner separates desired outcomes from catalog authority. The Direct API connector system prompt treats channel, predecessor and provider content as task data, limits skills to existing scope, and requires actual PR diff evidence with reviewed head/base and uncertainty before claiming a review.

AI-49: Workflow Chat may propose a deterministic channel_trigger only using the manager-scoped channel_trigger_bindings catalog. The planner never selects an execution principal.

Channel relevance inference has a dedicated strict classification prompt and uses the shared tool-free temporary subprocess. It takes one sanitized message, one criterion, a 1,024-token output cap and a 10-second deadline, and requires an organization Direct API selection. Dispatch and budget reservation belong to the caller.

PR batch completion optionally returns per_pull_findings with unique authorized PR numbers and a 500-character excerpt. The worker redacts excerpts before persisting them. Legacy report output remains supported.

Workflow Chat asks for an explicit PR number, reviewed SHA and exact body for a comment/review plan. It does not infer any of those values from prose or model authority.

Relevance JSON uses shared wrapper normalization and a 1,024-token cap. Explicit pre-dispatch errors settle at zero; unknown provider outcomes retain their reservation.

Tool-free inference checks shutdown and capacity before building command or credentials, returning explicit zero cost when no request can start.

## Review: definite pre-launch costs
Tool-free command/profile/environment preparation errors return cost_usd=0.0.
OS failures before a child exists also report zero; after launch cost stays unknown.
Timeout/cancel/no-result after launch never proves zero provider charges. Messages
are sanitized; hosted_budget settlement semantics are unchanged. Regression source
belongs to the stacked verification PR. No local model/tests/provider calls run.

Workflow Chat's checkpoint schema now includes mode CONTINUATION|INDEPENDENT. Model
instructions default to INDEPENDENT and allow proposing CONTINUATION only for an
explicitly requested personal confirmation/pause. The model cannot waive protected
PR-write independence, current permissions or frozen decision authority.

execute_shared_workspace_task uses the persisted Claude Code or Direct API backend with an explicit host-owned role binding. Shared Direct API receives scoped filesystem tools and rechecks lease authority. Generic shared-role starts without a bound sandbox fail before inference.


Direct invalid function argument JSON fails after recording confirmed usage and before dispatch. Deterministic 4xx provider rejections (400/401/403/404/422/429) settle reservations at zero charge instead of retaining UNKNOWN holds. Empty Anthropic tool delta preserves the original object. Hosted reader teardown is independent of external task cancellation; per-line size is bounded by the existing activity log limit.
