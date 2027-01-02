# AGENTS.md - Workflows Engine & Playbooks Service

A required pull request must match the confirmed publication journal for the same execution, task and step. The host verifies the draft URL, revision pair and retained patch before accepting the result.

runner_pilot.py validates publish_artifact and artifact_inputs against DAG ancestry. Operator retention is mandatory for transfer. Ordering alone shares no data.

Pilot policy requires inference_sha256 over the validated route including token ceilings and prices.

[AI-64 pilot admission](../docs/runner-pilot-admission.md)
Barrier accepts params.dag_approval only at complete stage boundaries. Playground and channel approvals are excluded. No model or tool runs at a barrier.

The pilot
uses an opt-in PostgreSQL queue for private tool-free task and workflow plans.
Controller deployment and internal inference qualification remain separate gates.

Ordinary agent steps can set `params.agent_domain_id` to an existing
department-local, project-free domain belonging to that agent. Preflight
checks domain eligibility before dispatch. Admission claims one writer for
up to an hour in the task and step transaction. A competing writer fails
admission. Playground, interactive sessions and deterministic actions cannot
write domain versions. Successful settlement records an output digest only.
No domain contents are injected into prompts or restored to worker files.

`runner_admission.py` resolves workflow `machine_size` (`small`/`medium`/`large`
or `Standard`/`Large`/`X-Large`) to operator-pinned `RunnerMachineProfiles` from
`PLATFORM_RUNNER_PROFILES_CONFIG` and is invoked by `backend_policy.preflight_backends`
for `sandbox_runner` steps, failing closed when unconfigured or combined with
legacy `shared_workspace`.

`retrospective_engine.py` performs redacted, tool-free retrospective analysis (redacting all strings
under sensitive keys plus PEM/Bearer/Basic/JWT/AWS/Linear/GitHub/Slack/URL-credential/hex secrets,
storing payload details under `evidence_details`, stripping untrusted `project_id` from `proposed_diff`)
with SHA-256 fingerprinting (short-circuiting existing `PROPOSED`/`APPROVED`/`REJECTED` matches without
inserting a duplicate `retrospective_runs` row) and `FORBIDDEN_TARGET_PATTERNS` guards, producing
`PROPOSED` records only. `orchestration_coordinator.py` re-exports `storage.orchestrations.VALID_TRANSITIONS`
and drives cross-workflow SDLC pipelines (`REPORTED` → `COMPLETED`/`ESCALATED`) with stage-0 approval
initialization (resuming stage `0` with `run_status=None` to `REPORTED`), strict transition validation,
`workflow_executions` scope and `status == 'COMPLETED'` verification, separation-of-duties approval
checks, artifact manifest verification, and server-receipt-backed ticket sync.

`script_runner` establishes exact current task/execution/revision and operation
metadata at admission. Each periodic script, cache-restore/export or subsequent
result check uses its own read-only SQLite authorization transaction, with the
existing single- or multi-repository checks and deadline. Cache publication also
revalidates current scope after task settlement. The view ends before external
I/O; the periodic recheck interval is retained.

Direct runtime step settlement waits for task finalization, including callbacks,
before delivering the result to downstream stages or closing its repository
workspace. An unconfirmed stop keeps nonterminal evidence and workspace ownership.
A synchronous startup rejection with confirmed absence of runtime ownership
records a failed step without leaving a spurious cancellation fence.
`waiting_for_children` stays inside the step's runtime deadline. Optional
`reviewerAgentId` creates a scoped child task, waits for the reviewer's terminal
result and runtime cleanup within the remaining step deadline, and includes its
usage in the owning step. A failed review fails the step; successful review
preserves the producer output for subsequent DAG steps.

Confirmed terminal sandbox cleanup survives a delayed child or repo cleanup.
The resource lock owner may be retired by a competing acquisition or the
webhook recovery poll once every current task cleanup receipt, step status and
workspace boundary agrees. Activated owners with unresolved effects remain
fenced and require further recovery evidence. See [storage](../storage/AGENTS.md).

Online evaluation and channel relevance use the same configured-rate
reservation bound as trusted Direct task workers. Anthropic input allowance
includes the conservative cache-creation multiplier. Their tool-free model
requests retain their existing separate reservation identities, while normal
Direct workflow steps are charged against their exact execution and task.
The workflow aggregate and shared budget ledger reconcile those task costs.

Before its first sandbox allocation a resource-enabled initial run must
consume its 60-second pre-dispatch authority. Cancellation, expiry, competing
recovery and activation serialize on SQLite's writer transaction. A worker
whose unused claim was retired cannot allocate a sandbox or admit a step.
Existing and already activated runs require normal cleanup evidence.

Resource-enabled manual, scheduled and verified channel executions enter
RUNNING only in the transaction that acquires the department-scoped resource.
For channel resources, admission first reads the server-owned parameters and
principal, then revalidates the exact pair, lease, revision and current policy
when claiming after the normal actor and budget checks. A changed claim fails;
contention records a failed execution and preserves the current resource owner.
Unowned or interrupted resource owners still require their own recovery proof.

`finish_execution` passes confirmed cleanup into the terminal persistence
transaction. The execution state and eligible resource-lock release commit
together, including cancellation acknowledgment after owned tasks settle.
Unconfirmed cleanup leaves the resource lock fenced.

Executions without an explicit legacy source workspace allocate a tracking
directory without probing Docker or starting an idle workflow container.
Playground still uses its own temporary directory. Governed repository script,
Direct workspace and Hosted steps retain their dedicated runtime isolation and
release receipts. Explicit legacy source-workspace callers retain existing
sandbox selection. The engine still records the execution path and confirms
tracking-directory cleanup before releasing the resource lock.

Ordinary Direct API and read-only `script.run` steps may set `max_retries` (0–3),
`retry_backoff_seconds` (0–60) and `allow_failure` in YAML or JSON.
Defaults are zero and false. Model-step options require the ordinary Direct
scope without connectors or external actions. Script retries require a
validated unsuccessful exit, the exact released workspace receipt and the
same source commits and sandbox image. A single repository retry fetches its
original recorded commit; a checkout consumer reuses its exact source receipt.
An ordinary Direct retry requires a first-request HTTP 429 and a clean worker
exit. Each new task has its own trace
and the execution sums usage across attempts. Cancellation interrupts the
backoff. Retry rechecks the captured revision, current initiator and budget;
script retries also recheck current source grants and pinned image.
An allowed failure stays FAILED. Its output is excluded and required
dependents are skipped. Independent branches may continue. Script optional
failure requires the same confirmed exit and release evidence, so invalid
outputs and infrastructure/cleanup failures stop the execution.
The script receives `PLATFORM_STEP_ATTEMPT` (one-based, 1–4). The cache key
retains the original first-attempt options; later attempts include the ordinal.
Final `script_exit` events contain the attempt, exit code, status, source
digest and image digest after validated output, release and current policy.

`git.clone` is a model-free step. `params.repos` declares 1–8 authorized
sources and their depth, branch and sparse options. The step stores JSON
commit receipts, scoped to the same run and saved workflow revision.
`script.run` can use `checkout_sources.step` and `checkout_sources.repository`
to consume a declared direct predecessor and its alias. The consumer must
have the current script and repository grants for each mounted source.
`git.clone` is unavailable in Playground or shared workspace workflows.
Opted-in GitLab sources identify the numeric project, full namespace and
explicit ref. The policy binds both the producing and consuming steps to
the same project, and receipts bind the provider origin and CA.
`submodule_paths` maps paths to separate repository aliases. An enabled parent
supplies each child commit from its saved Git link. The graph rejects cycles
and multiple parents. Scripts address a top-level alias.
`script.run` accepts opt-in `params.script.dependency_cache` with
`kind: npm|python` and optional relative `lockfile`. The host hashes an ordinary
file in the owned checkout without following links. The container verifies the
expected hash on its read-only mount before archive restore and before running
repository code. One `docker exec` transfers the authenticated archive over stdin,
extracts it into private tmpfs as bytes arrive and runs the script with stdin closed. The
wrapper reports `hit` or `miss` before the bounded JSON result. This status is
internal. New entries use gzip-compressed tar with limits of 128 MiB in transit,
256 MiB expanded including archive headers and padding, and 25,000 members.
The read-only, networkless `script.run` container has an owner-private,
executable 512 MiB dependency tmpfs at `/tmp/platform-dependencies` with
nosuid/nodev. General `/tmp` stays noexec. This permits native package loading
and copied Python venv interpreters within the same container resource limits.
The dedicated mount is rejected for write, network-enabled or secret-bearing
sandboxes.
Restore accepts existing uncompressed tar entries. Gzip transfers use full input
blocks, and forward seeks consume archive padding through the decompressor.
The restore wrapper prefetches the bounded input in a separate reader with a
queue of four 256 KiB blocks plus its current input block. The reader must
settle before repository code can start. Restore verifies the gzip trailer,
wire EOF and path and link constraints before releasing the private directory.
If validation fails, it drains the remaining bounded wire input so the host
transfer can settle before the script runs with a cache miss.
The extractor records staged directories as it creates them, reuses them for
siblings and rejects file or link entries that conflict with directory paths.
Regular member payloads are read directly from the bounded archive stream at
the parsed data offset. Files are created exclusively with owner-only mode;
only the owner's execute bit is carried over from the archive.
An invalid archive leaves the destination absent and the script runs
with `PLATFORM_DEPENDENCY_CACHE_HIT=0`. A successful, settled miss can publish an
archive. A hit skips export, keeping its data and expiry tied to publication.
The bounded Docker pipe transfer checks current authority before launch,
between intervals of at most 100 milliseconds of I/O, and before returning
completed output.
The host writes archive views in bounded blocks through the default stdin pipe.
It can report the time when stdin closes to a benchmark observer.

Repository checkout, publication and human-approved PR merge accept a
host-managed GitHub App profile. The scoped token is acquired by the host
after current authorization. The existing approval and dispatch receipts
still own the transition around each remote write.

The `agent.session` authoring contract accepts `params.session` with Slack
`binding_id` and root `thread_ts`, or `provider: github` with `connector_id`,
numeric `repository_id` and numeric `pull_number`. Both accept
`timeout_seconds` (60–3600) and `max_turns` (1–32).
Set `PLATFORM_WORKFLOW_AGENT_SESSIONS=1` on the API and any separate workflow
workers. Preflight requires Direct API or Claude Hosted and an independent
text-only step. Native hosted turns also require the Linux image, private
checkpoint storage, compatible agent/model and explicit Anthropic pricing.
Before launch, the source grant and linked personal initiator must match the
conversation. Native hosted turns bind the exact original provider identity.
GitHub requires an active department grant listing `get_pull_request` explicitly
and an exact repository ID mapped to a configured repository. The verification
PR is reserved for identity linking.
The step runs separately from parallel stages and pauses the DAG in
`WAITING_INPUT` after recording the initial turn and releasing its sandbox.
One verified reply can resume the same task and session at a time. `/done`
restores the captured DAG once, using the final validated output and cumulative
turn usage. The native host records a terminal turn after verified cleanup or
proof it stayed undispatched. An unsettled launch keeps the execution fenced. Waiting execution
cancellation requires sandbox cleanup and settled runtime turns.

### Resource locks and webhook debounce

Set root `lock_key`, for example `{{trigger.repo}}:pr:{{trigger.pr_number}}`,
and optionally `debounce_seconds` from 0 through 300. Only literal fragments and
bounded string/integer trigger fields are allowed. The rendered digest scopes to
the organization and department, so different workflows in that department
serialize on the same key. Playground bypasses production locks. Shared workspace
workflows retain their separate ownership contract.
Substituted delimiters are percent-encoded before the key is hashed.

Resource-scoped webhooks persist their own queued execution and offer. The first
event opens a fixed debounce window. Events for the same resource and revision
inside that window, or while an owner and queued successor exist, replace the
successor's pending input. The ready time stays fixed. The engine claims the queued
input and lock in one SQLite transaction before sandbox allocation. Other trigger
types compete for the same lock and reject busy admission. A pending DAG approval
retains ownership. Cleanup and terminal state govern release. A crashed or unproven
owner has no timed takeover.

`type: script.run` dispatches a saved relative Bash or Python file in a read-only
repository sandbox using `params.script.{interpreter,path,args,success_exit_codes}`.
It uses no model, shared editor, reviewer, connector tools or Playground. The
script writes a UTF-8 JSON object to `PLATFORM_OUTPUT_FILE`. A bounded projected
result contains actual `exit_code` and `data`. Success requires an explicitly
accepted exit code, valid filtered output and sandbox removal. The worker checks
durable task/workflow authority while the command runs and fences result persistence
against cancellation. See [examples](../../docs/repo-workspaces.md#deterministic-scripts).

### Conditional DAG routing

Use `steps[].condition` or `flow[].condition` alongside the edge's `from` and `to`.
Expressions accept `trigger` fields, outputs of dependency ancestors, scalar
literals, comparisons and `and` / `or` / `not`. Access uses dotted fields or
literal string keys. For example, `outputs.verify.exit_code != 0` reads a field
from the predecessor's JSON object output. Missing or incompatible values remain
unknown and a condition selects a route only when it evaluates to Boolean true.
The parser bounds and validates the AST and the runtime interprets it as data.

All unconditional predecessors must have completed. When a step has conditional
incoming edges, at least one edge from a completed predecessor must match as well.
The optional step condition is then checked. A skipped step creates a `SKIPPED`
step row with a reason, no task ID, no output and zero usage. Approval checkpoints
persist `skipped_steps`; resumed runs preserve those decisions and their row IDs.
Shared-workspace workflows require their existing fixed graph.

MCP profile step inputs use explicit `authorized_resources` with `connector_id`,
`tool_name: read_resource` and `resource_id`. The workflow preflight freezes the
profile digest and checks the exact binding against both policy layers.

Connector-only hosted Claude steps require a read-only scoped connector inventory
and use the hosted broker. Repository steps retain their existing disjoint tool
inventory. Both backends enforce the frozen and current connector scope.

`CRON` execution requires a matching durable receipt for a currently enabled
revision. The engine reads the principal and `scheduled_at` input from that
receipt, enforces the existing actor and department budget checks, and atomically
claims the run after rechecking current schedule authority before any sandbox work.

Queued execution admission uses a status-gated SQLite update before allocating
the sandbox. A cancelled or duplicate ordinary delivery cannot gain a second
execution owner. Already-claimed channel and approved checkpoint paths keep
their existing authority. Queued manual runs with a stored payload hash verify
the saved revision and input again before claiming the run.
Eligible active executions transition through `CANCELLING`. The engine stops
admitting steps, and admitted tasks receive cancellation through their owning
runtime. It acknowledges only after task exit and sandbox cleanup are confirmed.
At acknowledgement, the run's admitted definition supplies unstarted step keys.
Those steps are recorded as `CANCELLED` without assigning a task.
Unresolved cleanup leaves the cancellation request pending.
For `script.run`, confirmed cancellation uses the owned workspace's `RELEASED`
receipt. A present receipt without release keeps the step `CANCELLING` and
retains the current task state while the execution awaits cleanup.

## 1. Service Identity & Mission
The **Workflows Engine & Playbooks Service** (`workflows/` and `backend/api/workflows.py`) is the autonomous workflow automation engine of the AI Agents Platform. It compiles declarative multi-agent playbooks into directed acyclic graph (DAG) executions, enforces department budget caps (`HARD_STOP`), manages ephemeral sandboxes, coordinates parallel stages, and delivers real-time notifications to communication channels.

---

## 2. Core Components & Architecture

### 1. Workflow Engine (`engine.py`)
* **Topological DAG Execution**: Resolves step dependencies (`depends_on`) to construct a valid execution schedule. Steps with satisfied prerequisites execute immediately; steps waiting on upstream outputs remain queued.
* **Parallel Multi-Agent Stages**: Leverages `concurrent.futures` to dispatch independent workflow steps concurrently across multiple specialist agents.
* **Department Budget Enforcement (`HARD_STOP`)**:
  * Evaluates current department spend against `monthly_budget_usd`.
  * If the budget is exhausted, halts execution immediately and raises `BudgetExceededError`, preventing cost overruns.
* **Department MCP Governance Checks**:
  * Verifies that any MCP tools required by workflow steps are permitted under `department_mcp_access`.
  * Blocks unauthorized tool calls with `MCPGovernanceViolationError`.
* **Conditional Trigger Rules**: Evaluates step condition expressions against parent step outputs to conditionally skip or execute downstream branches.
* **Idempotency & Deduplication Engine (`compute_execution_hash`)**: Generates deterministic SHA-256 payload hashes (`workflow_id + payload`). Detects matching active (`QUEUED`, `RUNNING`) or recently `COMPLETED` runs, returning cached deduplicated results to eliminate duplicate compute and prevent token waste.
* **Asynchronous Queue Dispatch**: Integrates with RabbitMQ (`platform.workflows.execution`) for decoupled execution of heavy playbooks with fast HTTP `202 Accepted` response times.
* **Maker-Checker Reviews & Evaluations**: Intercepts critical milestones requiring human or managerial sign-off before downstream stages proceed. Captures `RunEvaluation` ratings and feedback.
* **Human approval authority**: The existing terminal workflow approval slice persists scoped decisions and uses authenticated dashboard links when configured. Legacy Telegram/Slack shared-secret callbacks remain disabled; channel membership, receipt of a link and model output cannot approve an action. Generic channel-native approval and mid-DAG continuation remain later-phase work; see [P01 authority limits](../../docs/architecture/p01-policy-algebra.md).
* **Channel Notifications**: Formats and dispatches execution lifecycle events (started, step completed, failed, finished) to bound Slack and Telegram channels via integrated MCP connectors.

### 2. Workflow Parser (`parser.py`)
* **Declarative Schema Definitions**:
  * `WorkflowDefinition`: Represents the complete playbook containing metadata, triggers, department scope, and steps.
  * `WorkflowStepDefinition`: Represents an individual step, specifying `step_key`, `name`, `agent_id`, `prompt`, `depends_on`, `condition`, `timeout_seconds`, and required `skills`.
* **Bidirectional Format Translation**: Seamlessly parses and converts between YAML and JSON representations without data loss.
* **Dependency Validation**: Validates step graph integrity, preventing circular references or undefined step dependencies.

### 3. Sandbox Manager (`sandbox.py`)
* **Isolated Execution Environments**: Manages execution boundaries for workflow tasks through `SandboxManager` and `SandboxSession`.
* **Modes of Isolation**:
  * **Ephemeral Workspace Directories**: Creates isolated temporary directories with automatic cleanup on workflow termination.
  * **Docker Containers**: Provisions sandboxed container environments for executing untrusted code or isolated build pipelines.
* **Environment Injection**: Securely injects scoped environment variables, API credentials, and project paths into sandbox sessions.

---

## 3. Interfaces & Execution Flow

```python
from workflows import WorkflowParser, WorkflowEngine, SandboxManager

# 1. Parse playbook
parser = WorkflowParser()
workflow_def = parser.parse_yaml(playbook_yaml_str)

# 2. Initialize execution engine
engine = WorkflowEngine(
    db_manager=db_manager,
    runtime_adapter=runtime_adapter,
    sandbox_manager=SandboxManager()
)

# 3. Execute workflow DAG
execution = await engine.execute_workflow(
    workflow_id=workflow_def.id,
    inputs={"target_branch": "feature/payments"},
    department_id="dept_engineering"
)
# Returns WorkflowExecution record with step outputs, tokens, and cost breakdown
```

---

## 4. Invariant Rules & Guardrails

1. **Hard Budget Stops**: If a department's monthly spend meets or exceeds `monthly_budget_usd` under `HARD_STOP`, no new workflow executions or subtasks may proceed.
2. **Dedicated Runner Agents**: Every registered workflow must have an associated dedicated runner agent (`wf-agent-{id}`) configured with the workflow's default skills and scope.
3. **No Unchecked MCP Invocations**: Steps executing external MCP actions must pass department-level whitelisting checks.
4. **Deterministic Sandbox Cleanup**: All temporary filesystem sandboxes and ephemeral containers must be cleanly disposed of regardless of execution success or failure.

---

## 🔄 Mandatory `AGENTS.md` Synchronization Rule

> [!IMPORTANT]
> Whenever any logic in `workflows/` (`engine.py`, `parser.py`, `sandbox.py`) or its corresponding API router (`backend/api/workflows.py`) is modified, the developer or agent **MUST** update this `AGENTS.md` file in the **SAME commit**.

## Execution component ownership
engine.py remains WorkflowEngine lifecycle/coordinator and public compatibility exports. execution_models.py owns execution results and policy errors; conditions.py owns pure trigger evaluation; stages.py owns DAG-stage planning; step_runner.py owns step prompt rendering, governance checks, runtime invocation and result capture. WorkflowEngine delegates step execution through a composed WorkflowStepRunner, preserving existing method entry points. No schema or endpoint changes are introduced by this extraction. Source files stay at most 500 physical lines; runtime compatibility is unverified because tests/build/startup are not authorized.

## Truthful states and optional notifications
WorkflowStepRunner now records actual COMPLETED/FAILED/CANCELLED or pause states; runtime absence/start failure/timeout cannot become COMPLETED. Pause states stop later dependent stages and leave workflow/step completed_at unset. This is not a new automatic whole-workflow resume mechanism; existing task sessions remain resumable. Step SQL is owned by WorkflowsRepository.save_workflow_step_run. Runtime changes assigned to the public engine are passed to its composed step runner. Missing budget authorization defaults to denial. The unused full orchestration dependency is no longer constructed by backend workflow wiring.

WorkflowNotifier is injected by the composition root and receives connector lookup/delivery callbacks. Notifications use shared integrations/channels and audit call_notify_{execution_id} as STARTED then COMPLETED/FAILED. Existing calls are not automatically resent. Missing notification implementation/connector or delivery failure does not change execution outcome, and does not claim successful delivery. No schema/outbox/exactly-once guarantee is introduced. Public engine error/result imports remain compatible; parser imports no longer eagerly load the execution engine.

WorkflowStore/WorkflowNotifications define the narrow injected contracts. Stage planning rejects duplicate keys, unknown dependencies and cycles rather than silently running an invalid graph sequentially. This correction is source-reviewed only.

Step skill context is injected by the composition root; the step runner no longer imports skills_service. An executing step with configured skills and no context provider fails explicitly. A missing runtime still records its own failure without loading optional skill context.
## Tool-free playground execution
`execute_workflow(..., playground=True)` requires a runtime advertising `supports_playground`; unsupported runtimes fail before sandbox/run creation. It forces `trigger_type=PLAYGROUND`, namespaces hashes with `playground:{workflow_id}`, creates an empty ephemeral directory without copying the source workspace, and uses the existing DAG and budgets. Each step calls `start_playground_task(..., workspace=...)`; task IDs begin `pg_task_`. Existing configured agents are required; no fallback agent is substituted. Failures and timeouts produce FAILED step/run records, not fabricated success. Runtime launch errors are persisted as failed step output. Sandbox paths are populated on queued records and cleanup follows execution. Playground suppresses channel completion notifications, external HITL escalation and automatic maker-checker launches. Missing input requires a fresh run; dashboard approval/resume and durable recovery are outside this initial mode. Agent/step skills remain prompt context; live tools do not run. Production execution behavior remains the default.

### Playground MCP declarations
Workflow-level and step-level `mcp_servers` remain declarative metadata in tool-free playground runs and do not require department connector grants, because no connector or tool is invoked. Both governance prechecks remain mandatory for ordinary executions. Tenant/department authorization, runtime capability enforcement, budget checks, prompt scanning, and empty runtime tool/MCP inventories still apply. Regression tests cover both declaration scopes without live model calls.

### Step log lifecycle
Each step inserts a workflow_step_runs row in RUNNING status, with task_run_id, formatted input and started_at, before launching its runtime task. Completion updates that same row with final status/output/token counts/cost/completed_at. Active steps therefore appear in execution inspection while inference is running instead of only after completion. Scoped execution detail joins persisted runtime events/errors for the log viewer.

Direct engine playground launches also generate pg_exec_ IDs. Model timeouts include the configured wait duration and point to runtime/provider diagnostics.

## Execution origin for shared agents
Live workflow step IDs now use wf_task_ (playground keeps pg_task_). Existing legacy IDs are classified through workflow_step_runs, so prefixes are not the source of truth. Step tasks always inherit their configured agent organization. Maker-checker task records are created before dispatch with parent_task_id/root_task_id referencing the originating step; reviewers and delegated descendants remain workflow activity. Shared agent definitions are not reclassified as workflow agents. Persistence resolves workflow_execution_id/workflow_id through direct step records and parent/root lineage; UI office scoping hides these executions while keeping global Tasks and workflow logs available.

## Revision-aware workflow authoring
Existing workflows retain their database ID, webhook token and dedicated runner identity during editing. Version 1 is saved at creation; effective configuration updates append full snapshots with changed fields/actor/summary under an atomic transaction. API validation rejects duplicate step identifiers, missing dependencies and cycles before saving. Explicit step keys in WorkflowParser are preserved verbatim rather than slugified, keeping depends_on and prompt output references stable; generated fallback keys still use the existing name-based slug. compute_execution_hash accepts optional revision; API and engine paths pass the current saved revision so definition edits do not reuse old results. Playground/office origin behavior is unchanged. Revision history is configuration history; it does not retroactively assign immutable definition snapshots to previously queued or completed runs.

## Merge into modular execution
engine.compute_execution_hash includes saved revision; playground has a distinct namespace. Prequeued execution IDs/status/hash/sandbox_path are reused. step_runner accepts playground_workspace, saves RUNNING origin before runtime dispatch, upserts the same step ID with observed state/error/usage, and fails missing runtime/timeouts. Prompt/output checks and optional approval delivery arrive as injected callbacks from backend/workflow_wiring. Live human approval waits at most1800 seconds; playground additional-input requests cancel/fail and never launch reviewer/notification callbacks. Reviewers inherit parent/root lineage. DAG validation remains strict.

agent_scope checks configured step/reviewer ownership before dispatch: exact workflow organization; non-admin authenticated users must have the agent department, unattended triggers require the workflow department. Auto-provision uses the workflow tenant/department, never the first global agent. Failed checks settle execution FAILED.

## Workflow Assistant authoring schema removal (2026-10-31)
`workflows/authoring_schema.py` and `workflows/workflow-authoring.schema.yaml` have been removed alongside `backend/workflow_assistant/`. `validate_workflow_definition` in `workflows/parser.py` remains the shared DAG validator for workflow creation and editing.

## Friendly chat-created workflows
Create with AI is a new model-only planning UI/API under the existing workflows capability. Strict candidates are translated into native step key/agent/prompt/depends_on/mcp_servers/params and metadata.channel_binding. Exact declared resources are validated from current department grants/configured allowlists and carried into step instructions plus params.authorized_resources. Channel delivery is ON_COMPLETE with trigger_enabled=false; webhook_enabled=false; optional cron is parsed with croniter. Unknown agents/connectors/resources/tools, invalid dependencies/cycles and invalid cron block creation. The shared creation path provisions a dedicated runner and saves the workflow initially inactive. No workflow is executed or activated by the chat.

Playground diagnosis: pg_exec_ runs intentionally have no live connector access. A configured repository reference is data, not an attached runtime tool. Chat authoring validation now rejects known preview-only disclaimers inside future execution prompts; existing workflow definitions are not automatically migrated.

Manual production executions can be dispatched locally through /execute?use_queue=false&background=true using the same engine and a precreated QUEUED record. This is real execution, not Playground, and preserves tool/governance/budget checks. RabbitMQ queue dispatch remains a separate explicit option; local dispatch adds no MCP tool implementation.

## Real governed connector execution
Before the DAG starts, WorkflowEngine captures an immutable execution tool context (organization/department/initiator + channel binding) and preflights every step's supported provider/tools/resources/current permissions and notification destination. Invalid required step scopes fail the execution before model dispatch; optional delivery failures are recorded separately. WorkflowStepRunner saves the task, prepares its per-task scope from the captured definition, then starts the normal runtime. Connector workflows also scope tool-free analysis steps; reviews of their data cannot use shell/file tools. Playground skips all live scope preparation and notifications.
Supported operations currently read GitHub.com activity and send literal plain-text Telegram/Slack messages to exact approved IDs. The native authorized_resources array narrows each step; legacy connector-only definitions use their configured resource allowlists as the upper bound. Unsupported declared tools/providers, missing credentials/grants and display-name channel aliases fail explicitly. The exact known sentence “This is an inactive preview; do not claim execution.” is stripped only from production formatted step input for compatibility; saved workflow definitions/revisions and Playground prompts are unchanged.
WorkflowNotifier now uses the captured binding and governed notification_guard instead of choosing the first connector by provider. It rechecks current rights and requires delivery acknowledgement, preserves no-auto-retry audit semantics, and skips a destination already delivered by an explicit workflow step. The notifier constructor/call signatures remain compatible; injected legacy deliver/lookup functions are retained attributes but no longer provide governed delivery. Notification failure remains best-effort and is audited separately from step completion. No integration or model was executed for verification.

Completion notifications remain optional: invalid/denied destinations produce a stored notification_error warning and no send, while authorized GitHub/model steps continue. An explicit channel-send step remains a required operation and fails on missing access. Explicit authorized_resources narrows legacy per-step connector supersets, so a copied Telegram declaration alone cannot create a delivery tool. Scope preflight is authoritative for required steps; optional delivery warnings are separate from execution.error_message.

Completion notification failures retain safe connector diagnostics via notification_guard and notification_error. Main workflow COMPLETED remains distinct from delivery failure. No resend or runtime verification was performed for the diagnostic correction.

## Deterministic channel action steps
`channel_action.py` owns explicit `params.channel_action` with strict fields:
`action: send_channel_message`, `connector_id`, `channel_id`, `source_step`.
The source must be in depends_on. Only its nonempty output is delivered; output
up to60,000 characters is preserved and delivered as numbered bounded parts; larger reports fail explicitly without truncation.
No prompt parsing or model decision triggers sends. After saving RUNNING task/step
and prepare_scope, step_runner dispatches this action through WorkflowToolExecutor
instead of model inference. Exactly one scoped delivery tool and one destination
are required. All live tenant/initiator/agent/department/resource checks, atomic
no-retry call claims and provider acknowledgements remain mandatory. The task
becomes COMPLETED only after receipt verification and a still-RUNNING check.
Failure follows normal failed-step recording; Playground rejects delivery actions
without invoking tools. Native definition validation checks action structure and
source dependency. Existing tool-calling model steps retain their behavior unless
explicitly converted. No tests, application or provider calls were executed.

WorkflowStepRunner passes workflow.organization_id when resolving explicit step skills. Plugin workflow skill IDs are checked against that organization source and full content injected before the prompt guard/model launch. Analysis skills belong on model steps, not deterministic channel delivery steps.

## Shared workflow skills (supersedes per-step selection UI)
All AI steps inherit the deduplicated union of definition.skills and legacy
steps[*].skills, normalized by skill_inheritance.workflow_skill_ids. Supported
native entries are string IDs or attached-skill objects with id/location. Missing
IDs fail explicitly. WorkflowStepRunner resolves these through the organization
plugin source before model invocation; server channel_action steps skip skill
loading entirely. Legacy step assignments remain readable but are now shared.
New authoring writes only workflow-level skills. No execution/tests were run.

Long report delivery no longer truncates source output at3500 or completion-notification output at2500 characters. Channel actions preserve <=60000 characters and the shared adapter numbers/splits long reports. Oversize reports fail explicitly, partial acknowledgement fails the delivery, and historical runs are never resent.

## Repository workspaces (`repo_sandbox.py`)
Steps that run or change code declare `params.workspace` {connector_id, repository, ref?, mode: read|write, pr_title?} (strict; validated at save by validate_workflow_definition and before execution by prepare_execution_context). Workspace steps cannot declare mcp_servers or channel_action and cannot run in Playground. The step runner calls integrations.repo_workspace.open_workspace instead of prepare_scope. That call authorizes, clones on the host, and starts a container via repo_sandbox.start_container. In write mode, after a COMPLETED step it calls publish_workspace (new agent/... branch + draft PR) and appends the PR URL to the step result. Publish failure fails the step. close_workspace always runs in `finally`. repo_sandbox requires Docker on POSIX and a digest-pinned PLATFORM_SANDBOX_IMAGE, with no fallback. Containers use --network none, --cap-drop ALL, no-new-privileges, read-only root, tmpfs /tmp 512m, 256 pids, 2g memory, 2 CPUs, non-root user (uid 1000 with chown when the backend is root), sleep 3600, and mount only the worktree at /workspace/repo. The legacy per-execution SandboxManager above is unchanged and is not the isolation boundary for these steps. See docs/repo-workspaces.md. Static review only; Docker was not run.

## Workflow settings (`settings.py`, `egress_proxy.py`)
WorkflowDefinition.settings is preserved by the parser and validated by validate_workflow_definition via settings.validate_settings: model in {'default', tier IDs, PROVIDER_MODELS IDs}; machine_size small/medium/large (MACHINE_SIZES); network_allowlist with at most 20 exact hostnames. settings_for_workflow and model_for_task raise on invalid stored settings, so steps fail closed. repo_sandbox.start_container(worktree, image, size, secrets, egress) applies the size limits. Secrets are passed as `--env NAME` with values only in the docker CLI subprocess env (_docker keeps only PATH/HOME/DOCKER_* from the host). With an allowlist, start_egress creates an internal network sbxnet_<hex> and a proxy container sbxproxy_<hex> (PLATFORM_SANDBOX_PROXY_IMAGE, digest-pinned, python3, read-only mount of egress_proxy.py, user 65534, also connected to bridge), and the sandbox gets HTTP(S)_PROXY. egress_proxy accepts CONNECT to exact allowlisted hosts on 443 only and dials only ipaddress.is_global addresses. remove_egress runs on failure and in close_workspace. See docs/workflow-settings.md.


Write workspace steps with params.required_outcome=pull_request fail unless publish_workspace returns changed=true and a nonempty pull_request_url. No changes is no longer a successful required-PR outcome; following notification steps remain blocked by the failure. General write workspace no-op behavior is retained when no PR outcome is required. Workspace configuration/preflight validates declared PR mode and pinned image before any steps. No runtime checks performed.


repo_sandbox.configuration_status reports configured/errors/verification=configuration_only by checking POSIX/docker binary presence and pinned image syntax; it never executes Docker. Manual/AI authoring uses it for warnings. Existing workflow preflight validates proxy_image too when a network_allowlist is present, before any step notifications. No tests/Docker/build/startup executed.


Channel action configuration now requires exactly one matching step mcp_servers connector and authorized_resources destination/tool (send_message or post_chat_message), in addition to its explicit source dependency. Workflow execution preflight checks every channel action before any steps, preventing a malformed final notification from being discovered only after a PR is published. The saved Core plugin patch PR workflow notify_done scope was repaired with an immutable configuration revision; historical failed execution status/PR receipts were retained and nothing was retried. No tests/build/startup/provider calls or messages were performed. Repository workspaces still use per-step shallow clones cleaned up afterward; a shared Git-object cache is not implemented by this repair.


Repository workspace preparation now reuses the tenant/connector/repository Git object cache described in integrations/AGENTS.md. Every step still gets an independent refreshed checkout and host-only separate gitdir; depends_on does not share uncommitted files. Cleanup releases only run-owned state. Cache reuse never substitutes for current authorization or remote ref refresh. No runtime verification performed.


## Lifecycle notifications are channel-binding configuration (2026-11-02)
notification_modes.py defines COMPLETION_ONLY (terminal COMPLETED/FAILED/CANCELLED), START_AND_COMPLETE (start plus terminal), EACH_STEP (start, each executed step outcome, terminal) and NONE. Legacy ON_COMPLETE (success only), ON_FAILURE and ALWAYS final-status behavior remain compatible. WorkflowNotifier.notify retains its final-call signature and delegates to notify_event; engine hooks notify_event after successful preflight/start and each sequential/parallel step result. Preflight/governance failures can report final failure without a start event when a valid frozen binding/audit actor exists. Playground never sends. Step notifications show factual key/status/error; final reports preserve existing output/template semantics and include errors. Notifications are optional delivery, never DAG work or model calls; failure is notification_error, not workflow failure. An error for one lifecycle event does not suppress other events; each event is attempted at most once, without automatic retries.
Progress notifications must be represented by metadata.channel_binding.notify_mode rather than synthetic notify_start/middle/done steps. validate_workflow_definition rejects unknown notification modes. Explicit channel-action business deliverables remain supported and required. The latest saved core-plugin workflow was migrated to one create_pr work step plus EACH_STEP channel binding in revision3; historical executions/receipts were not rewritten or rerun. No tests/build/startup/messages performed.

## Execution backend inheritance and preflight
WorkflowSettings adds execution_backend: direct_api (default), claude_code, codex_cli, antigravity_cli. backend_policy.py resolves params.execution_backend > workflow settings; null/omitted step overrides inherit. Unknown/empty values are rejected by validate_workflow_definition; known pending backends can be authored. Engine calls whole-DAG preflight before connector-context preparation/start notifications/step execution; any pending AI engine fails the execution before earlier work, without fallback. Deterministic channel_action steps retain separate validation and do not start agent engines. backend_for_task reads workflow_step_runs -> workflow_executions -> workflow/step, including pg_task_ and inherited review parent lineage; missing workflow identity fails closed. No schema migration or dedicated backend runner enabled. See docs/execution-backends.md. No tests/startup/model/Docker execution.

## Hosted SDK read-only admission
backend_policy.preflight_backends accepts optional db/workflow and engine supplies both, checking hosted agent read grants/key/model/pricing before any step executes. Hosted steps require read-only params.workspace, no tool-network allowlist or automatic reviewer. Existing integration preflight rejects workflow secrets and checks the separate SDK image. Repository preparation skips the generic Direct API container for claude_code; hosted lifecycle owns its own containers. See runtime/claude_hosted guide. Native Linux only; SDK engine is disabled by default and unverified. No runtime/Docker/model calls.

Mid-run budget admission subtracts current-period execution_settled hosted cost from the requested incremental workflow cost, since the ledger already contributes it to department spend. Pending/unknown holds remain reserved independently. No checks executed.

## Safe sandbox startup diagnostics
sandbox_diagnostics.docker_failure classifies Docker stderr into fixed codes/hints (disk, mount sharing/path, architecture, image access, daemon, registry network, resources, entrypoint or START_REJECTED). Only static messages, integer exit code and a 12-character SHA-256 correlation reference are surfaced; raw paths/credentials/stderr are not copied. repo_sandbox container and egress startup preserve the failure boundary/cleanup while returning the sanitized diagnostic in ToolAccessError and server warnings. No Docker run or retry occurred; historical execution errors remain unchanged.


## Department and current actor admission (2026-11-05)
agent_scope.require_agent_scope accepts db and is applied to steps/reviewers in whole-DAG
preflight for every engine entry point. A department-scoped agent must match the workflow's
stored department even for organization admins; JWT department claims never authorize a
cross-department assignment. Personal user_context is revalidated against ACTIVE current DB
user/org/operation role and current membership before queued work begins. Explicit server-owned
organization services retain their scoped mode. No-context scheduler paths still enforce stored
organization/department ownership. Unknown missing agents continue to fail through existing
configuration checks. API input bodies for execute/Playground are model data, not authoring grants;
subject/step scope is checked against the saved definition. Execution detail/evaluation intersects
persisted execution/step/task scopes, including legacy histories. No engine/model/tests executed.

Queued workflow admission rechecks the current active database account and department membership before budget/run creation, including empty DAGs. Request-local department claims are refreshed from current capped memberships; signed login claims do not retain revoked privileges.

Workflow engine retains the public UnauthorizedUserDepartmentError compatibility export used by REST execution/playground imports. No local runtime verification performed.


approval_config validates one terminal human_approval with all other steps as ancestors and an exact governed channel/source dependency; parser validates it for manual and AI workflows. Integration preflight checks URL, source read scope and explicit merge grant before earlier steps. approval_runner creates no model process and rejects Playground; human_approval persists gate state, sends one audited Telegram/Slack report/link and returns WAITING_APPROVAL to release worker/sandbox. Resolution after authenticated decision rechecks active actors/grants/TTL/revision/PR facts and SHAs; terminal success/rejection/expiry/failure updates task,step,execution atomically. CANCELLED/otherwise stopped execution is not overwritten. Multiple PRs are bounded10; earlier merges can change base and block later ones pending fresh review. RESOLVING after process interruption is not retried; inspect receipts. No arbitrary post-approval DAG continuation is supported in this slice.


AI-15 specifies future provider-neutral action intents and checkpointed approval continuation. Current terminal-only approval_config/human_approval behavior is unchanged; do not claim middle-DAG/quorum/restart resume until P07 implements/tests it. Approval, execution and external receipt states remain separate; repeated current policy/evidence checks are mandatory before dispatch.

## AI-18 policy and agent scope
Read ../../docs/architecture/p01-policy-algebra.md before changing admission or planning. Preserve current and captured policy plus declared scope at existing step/tool/workspace/notification/merge guards. Do not expand scope or replace agents/connectors to work around denial, rewrite workflow/captured revisions, auto-retry unknown external writes or treat approval as permission/success. Generic conditional actions without a supported continuation remain blocked; the terminal PR gate does not implement arbitrary mid-DAG resume or channel-native approval. Source/CI evidence and rollout limits: ../../docs/governance-policy-guide.md.

## AI-19 merge dispatch ownership
human_approval.resolve delegates server-only writes to integrations.pr_merge.merge_subject instead of sending PUT inline. Existing terminal state/atomic human-claim semantics remain; fresh review rechecks approver on provider reads and actual merge independently loads the persisted approver/exact subject. Existing receipt JSON/output now includes immutable one-attempt audit IDs, head/base/merge SHAs, approver/agent and UTC times with STARTED/COMPLETED/NOT_DISPATCHED/UNKNOWN detail. Failed batches preserve earlier receipts; no automatic resend. See ../../docs/github-pr-governance.md. No schema migration, workflow rerun or live message/merge performed.

AI-31 channel_trigger_rules defines strict provider-neutral matchers and an allowlisted parameter projection shared by dispatch and preview. Regex patterns allow literals, dot and edge anchors, with no quantifiers or groups. Text is bounded and control characters are stripped. Matching is independent of sender and workflow authorization.

Trigger settings are stored in metadata.channel_trigger in the existing revisioned definition. Preview uses the actual selected binding channel ID and the same pure matcher as dispatch.

AI-31 channel_trigger_dispatch plans against current connector account, exact configured channel, department grant, active saved workflow revision, linked operator-or-higher sender and manager-or-higher configuring principal. The dedicated settings endpoint records that principal from the session. Planning does not dispatch.

Channel dispatch reserves one QUEUED execution per verified inbox event/workflow under the live outbox lease. Engine admission rechecks the saved revision and current trigger policy and atomically claims QUEUED before sandbox setup. CHANNEL payloads are labeled data appended to the task prompt and never expand skill names or template substitutions.

CHANNEL admission also requires the live event lease in the atomic claim. The worker only marks unclaimed QUEUED runs failed while still owning the lease.

AI-34 reserves params.dag_approval for a dashboard barrier policy with exact approver roles, 60–259200 second TTL, quorum 1–10 and required initiator separation. It cannot combine other step parameters or MCP connectors. The durable schema is available while engine wiring is in progress.

AI-34 engine isolates ready dashboard barriers, writes outputs and token/cost totals atomically before returning WAITING_APPROVAL, and resumes only via an atomic approved checkpoint claim. Continuation retains the original frozen tool context and skips checkpointed steps. Playground and shared source workspaces are unsupported for these barriers.

See [DAG approval state and recovery](../../docs/dag-approvals.md) for the YAML contract, evidence and continuation invariants.

Optional params.dag_approval.channel_binding_id queues a Telegram approval card in the suspension transaction. The dashboard remains available if delivery is unconfirmed.

DAG approval summary_step is optional and must name a direct dependency when channel_binding_id is set. Only that checkpoint output is selected for channel disclosure.

optional_public_url returns a valid dashboard origin or None for optional interactive Details links.

Terminal human_approval can specify channel_binding_id matching its declared Telegram destination. Interactive delivery does not require PLATFORM_PUBLIC_URL. Pinned PR evidence and existing merge resolution are retained.
PR batch steps can set params.discover_open_prs_author to execute one governed open-PR listing with an exact author. A dependent step with params.open_pr_source uses the returned PR numbers, defers candidates beyond ten and completes without inference when the list is empty.
Receipt-scoped PR review returns a strict JSON report with eligible_pull_numbers and findings. The terminal gate intersects those numbers with server-verified pinned subjects before requesting approval. Empty batches produce a valid empty eligibility report without a model call.
Receipt-scoped reviews carry the discovery author into the governed tool scope alongside the bounded candidate numbers.
For receipt-scoped PR batches, delivery scope and merge authorization are checked when the terminal gate has eligible subjects. Empty batches complete without preparing a notification scope or resolving a dashboard URL.
When a receipt-scoped PR approval gate has no eligible subjects, its terminal result includes the review findings so completion notifications can distinguish an empty batch from blocked PRs.
PR approval can be requested for complete, successful observed CI and a passing change assessment. The post-approval merge continues to enforce fresh strict GitHub merge evidence.
New PR approval subjects distinguish the directly observed target branch SHA from GitHub's PR base snapshot. The final merge rechecks the approved target and head and relies on GitHub to enforce configured branch rules.
PR eligibility report parsing accepts literal line breaks and tabs in model JSON strings while preserving strict field, type, and size validation.
Batch PR review asks for concise per-PR decisions and concrete blockers in the eligibility report, without reproducing patches or listing successful checks.
For new receipt-scoped reviews the connector worker serializes the eligibility report from validated completion arguments. Models supply plain-text findings and a separate eligible_pull_numbers array.

Workflow step skill resolution passes the saved workflow department to the shared plugin resolver. Workflow chat builds its skill catalog using the same department.

## Sequential terminal PR merges

`human_approval.start_gate` keeps the initially eligible subjects in order and exposes only the first for merge approval. `pr_approval_sequence.prepare_next` reads fresh v2 GitHub evidence after a confirmed merge and requires the same reviewed head, author and target branch name, complete evidence and passing observed CI. It pins the new target SHA and opens a new approval with its own expiry. No model call is needed when the initially reviewed head remains the same. The previous decision and new pending row (and Telegram delivery when configured) commit together. The execution, gate step and task remain waiting until the queue is exhausted or resolution stops. Changed evidence, failed or ambiguous merge, rejection, or expiry stops the run and preserves earlier receipts. Final step output collects `merge_receipts` and `unresolved_pull_requests`. For link-only delivery, the initial workflow logs link shows all successive decisions. Existing active multi-subject approvals require a fresh run before any additional merge.

AI-42: aggregate PR review instructions require inspecting the diff on the reviewed head/base and grounding findings in changed files or behavior. Partial or uninspected diffs are excluded from model eligibility; server receipt and merge checks still apply.

Optional channel trigger relevance policy defines bounded instructions and minimum confidence. Deterministic matching remains the first filter. Dispatch reservation and restoration require a durable MATCH for the exact event, workflow revision, binding, linked sender and principal before an opted-in rule can launch.

Channel relevance worker claims one row per deterministically eligible event/workflow under the live ingress lease, reserves department model budget, then invokes the organization Direct API model. Only persisted MATCH can enter normal revalidated dispatch. Interrupted STARTED attempts stay fenced. Four model calls are allowed per event.

TriggerRule supports up to 32 stable provider sender IDs, cooldown_seconds (0–86400) and max_runs_per_hour (1–1000 optional). Sender filtering supplements linked-user authorization. Capacity checks use all earlier durable dispatch reservations and run before inference and again in the dispatch write transaction, across revisions. Admission honors the already-reserved slot.

The channel classifier checks its event-wide attempt cap against durable candidate rows in the same transaction as the claim, so lease recovery or changing eligibility cannot reset the count.

A confirmed PR receipt atomically schedules read-only advancement. The worker leases the continuation and reauthorizes before refreshing successor evidence. Lease expiry permits replay of reads only. The original merge claim is never replayed. Successor reports include current changed paths and observed merge blockers.

Revoked channel bindings or credentials terminate confirmed-merge advancement with a sanitized outcome and retain the confirmed receipt.

Sequential merge cards include the initial per-PR finding and uncertainty when supplied by the review, alongside fresh evidence. The excerpt is descriptive and cannot change the receipt-derived subject.

The exact GitHub write intent contract models comment/review separately and fingerprints the approved action, workflow step, connector, repository, PR, head, event and body. The shared parser requires one matching exact tool/resource scope and a direct approval dependency. This contract is pending authoring and execution integration.

Native params.pr_write_approval requires an isolated matching declared GitHub tool and a single durable DAG checkpoint. The engine checkpoints the exact operation digest and display text before decision. After claim the server executes fixed arguments without model inference, rechecks current quorum and revision at each provider request, and requires a tool receipt.

Merge resolution immediately attempts its own confirmed continuation, with the worker retained for recovery. Classification accepts only one JSON document after removing a supported outer wrapper.

## Trigger cooldown timestamp scope
_has_capacity joins only channel_trigger_dispatches. reserve_dispatches writes
those execution timestamps in UTC; manual/cron naive rows do not participate.
This is a documented query invariant, not a timestamp migration.

## Explicit checkpoint approval modes
DagApprovalPolicy.mode is CONTINUATION or INDEPENDENT (default). CONTINUATION permits
a currently eligible initiator/revision author; INDEPENDENT excludes both. Roles,
quorum, expiry, live initiator checks and single continuation claims still apply.
Legacy omitted mode / separate_initiator:true remain independent; false or a
conflicting legacy flag is rejected. Frozen policy_json is authoritative; existing
waits are not rewritten. Exact GitHub pr_write_approval requires an INDEPENDENT
checkpoint at definition validation, suspend and actual write authorization. The
terminal human_approval/merge contract is separate and has no new mode opt-out.
See ../../docs/explicit-approval-policy.md.

Root shared_workspace version 1 declares the repository target. params.shared_workspace defines edit, verify and publish, with required verifier dependencies and an optional independent approval barrier. The owning controller serializes shared runs and requires confirmed Draft PR evidence for completion. Verifiers use Claude Code, Direct API or saved argv on a frozen copy.

`impact_tracker.read_impact` attributes signed GitHub observations to
completed repository publication audits or confirmed shared-workspace PR
receipts. It requires matching branch, publication time and original head
evidence. Conflicting identities remain unobserved. [Impact](../../docs/workflow-impact.md)

The impact tracker counts verified reverts separately from historical merges,
using the original merge SHA, numeric pull identity and target branch.

`impact_reconciliation` shares manual and scheduled provider reads. Scheduled
requests bind the stored personal initiator and execution department and
recheck the frozen and current capability layers before each request.

Online evaluation validates a weighted rubric in `settings.online_evaluation`.
The evaluator redacts and bounds selected completed outputs and generates
numeric criterion scores with a tool-free Direct API judge. Statistics are
grouped by immutable revision, rubric digest, provider and model.
For a retried step, the evaluator verifies distinct, contiguous task attempts
within the pinned retry limit and the same tenant and agent. Earlier attempts
must have the worker's confirmed first-request rate-limit evidence for Direct,
or confirmed script exits and released workspace receipts bound to identical
source and image digests for scripts. The final completed attempt supplies the
output sent for grading.
[Automatic sampling](../../docs/workflow-online-evaluation.md#automatic-sampling)
uses a deterministic execution/rubric bucket and supports a saved 0–100 percent.
Changing the sample percentage preserves score comparability.
[Evaluation](../../docs/workflow-online-evaluation.md)


Sandbox mkdir failures with verified target absence settle through finish_execution; ambiguous startup remains owned for reconciliation. Human approval terminal settlement releases a confirmed clean pause only when all recorded merge receipts are COMPLETED or NOT_DISPATCHED. DAG resume checks budgets on the approval claim transaction and validates shared ownership before claim.


interruption_monitor defines an explicitly mounted private /private/v1/workflow-interruption route and mTLS client. Deployment peer authority and independent observation lookup are required. The signed v2 statement binds a fresh nonce, execution and snapshot, plus a separate independent evidence digest; the monitor's request assertions cannot establish cleanup.
