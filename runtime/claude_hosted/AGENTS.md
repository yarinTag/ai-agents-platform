# Isolated Claude Agent SDK hosting

Each broker instance owns a separate, revocable one-hour grant for model
messages and the exact authorized tool names. Only the opaque handle reaches
the worker. The broker checks persisted grants alongside live authorization
and revokes them on shutdown or socket startup failure.

The hosted executor checkpoints public activity and usage roughly once per
second, including when the SDK becomes idle. Model progress and reasoning
summaries, authorized tool activity and assistant messages trigger an immediate
checkpoint. The global EventService receives only scoped activity metadata.
After successful stream settlement the final visible reasoning summary may
include `duration_ms` with `duration_source: observed_blocks`, measured by
the broker across completed thinking blocks. Interrupted or ambiguous block
boundaries have no completed-duration field.
Native transcript pipe frames remain private, and terminal events are
reconciled against saved task status.

## Personal native checkpoints

- `personal_dispatch.py` selects an explicit `claude_code_native` agent and
  a persisted non-workflow task with exactly one immutable personal admission.
  The per-task nonblocking file lease spans launch through finalization.
  An exact saved `sdk_<UUID>` is required for continuation.
- `personal_policy.py` checks the initiating user's current operator-level
  department and task access, agent, model, instruction fingerprint and key
  version. Personal hosted runs use an empty read-only workspace and empty
  tool/MCP inventory. Book requests under `hosted_personal:<task_id>` in
  the existing `hosted_model_requests` ledger. Per-turn usage stays separate
  from the ledger-backed cumulative session summary.
- `session_wire.py` sends a bounded JSON invocation over stdin, with an
  optional base64 checkpoint on the second line. The worker restores only the
  exact native session JSONL within ephemeral `CLAUDE_CONFIG_DIR` and uses
  explicit SDK `resume`. Private output uses ordered 32 KiB chunks and a
  length/identity/SHA-256 seal, capped at 4 MiB. Checkpoint frames are consumed
  before the activity and log pipeline. Same-session appending is required.
- `session_checkpoint.py` uses AES-256-GCM in the private, absolute
  `PLATFORM_HOSTED_SESSION_ROOT` directory. The authentication scope binds the
  deployment image, SDK/CLI versions, task, user, organization, department,
  agent, project, model, system instruction fingerprint and credential version.
  Files publish via atomic replacement. Success and the resume ID are
  published after confirmed worker exit, cleanup, reconciled usage, current
  authority and checkpoint commit. Ordinary repository and connector steps
  use ephemeral sessions.

## Interactive workflow checkpoints

`workflow_session_policy.py` verifies the persisted run, revision and exact
`agent.session` step before loading the encrypted checkpoint. The binding
includes the original Slack or GitHub subject, connector/version, channel
and thread, workflow definition digest, step, agent, model and organization
credential version. Each broker call and timed host recheck validates the
turn receipt and current source. Native workflow sessions use the saved
machine size and an empty read-only workspace with zero tools. The lease
serializes checkpoint access while the durable claim owns turn settlement.
Only proven-undispatched turns or turns with confirmed isolation cleanup
can release the receipt. Repository, shared-workspace and connector modes
keep their own lifecycle contracts.

The broker and container relay now forward provisional SSE frames without
buffering the complete response. The host settles usage and rechecks execution
authority before releasing `message_stop`. An error after headers closes the
stream with sanitized failure evidence instead of returning a second HTTP
status. Ambiguous dispatched requests retain their reservation. Windows can
import the wire and budget code for tests. Hosted serving still requires native
Linux and a private Unix socket.

Usage parsing accepts SSE data: with or without its optional single leading space;
both forms retain the same strict ordering and terminal accounting requirements.

For supported models already requesting adaptive thinking, the broker requests
provider-summarized display when the SDK leaves the display mode unspecified.
Hosted SSE previews only that explicitly requested summary, with bounded and
redacted complete-line snapshots. The live and settled events use the same
preview ID. Connector-only turns emit final summaries only. The final summary
and terminal message require completed usage settlement and current authority.
SDK signatures and opaque continuation content stay private.

AI-59 accounting evidence: broker response_usage returns None for malformed JSON/UTF-8,
invalid shapes, duplicate/out-of-order stream boundaries, missing output deltas and
decreasing/invalid cumulative counters. Exactly one start and terminal stop are required;
pings are ignored, including terminal keepalives. Existing cache counters are preserved.
Unknown dispatched usage retains the existing durable reservation and closes the session.
This is accounting validation, not full content-block protocol validation or a general broker.

This module owns the opt-in `execution_backend=claude_code` backend. It supports isolated repository analysis and connector-only read steps. Codex and Antigravity remain pending. No SDK/package/image was installed, built or run during implementation.

## Module contracts

- `policy.py`: requires PLATFORM_ENABLE_CLAUDE_SDK=true, native Linux and digest-pinned PLATFORM_CLAUDE_SDK_IMAGE; pins SDK contract 0.2.177. Validates read-only workspace, no tool-network allowlist, workflow secrets or automatic reviewer sessions. `read_tools` intersects agent grants with Read/Glob/Grep; wildcard compatibility expands only to those three. Preflight checks current organization Anthropic key, selected model and explicit configured pricing. Frozen HostedContext binds task/execution/workflow/org/department/step/agent/credential version/deadline/model/tools/output limit. Every broker call rechecks running states, current initiator/repository/connector/department grants, workspace identity, key version and tool grants through existing governance. No inferred cross-organization context or host-auth fallback.
- `broker.py`: private AF_UNIX HTTP server outside the agent container. Accepts a random per-run capability (never a provider key) in x-api-key or Bearer auth. Only relative POST /authorize and POST /v1/messages[?beta=true] are accepted. /authorize accepts Read/Glob/Grep names within the frozen intersection. All inference goes to fixed https://api.anthropic.com/v1/messages with current organization credentials, TLS verification, trust_env=false, no redirects or transport retries. No provider response error bodies are forwarded. Rejects model substitution, output beyond agent limit (cap 32000), unsupported/server tools, multimodal/opaque document input, elevated service tiers/speed and text bodies >80000 serialized bytes. Total HTTP body cap 2 MB, response cap 16 MB, max 40 successful model calls. Standard text context and cache-write pricing are conservatively reserved; configured prices are estimates, not vendor invoice certification. Non-SSE responses are reconciled before forwarding. SSE flows through bounded, validated frames. The broker withholds message_stop until usage is settled and current authorization is confirmed. The explicitly requested reasoning summary uses the live preview and settlement contract above. SDK thinking blocks and signatures remain private. Provider errors/missing terminal usage stop the session; dispatched ambiguity retains reservation. Requests known not dispatched settle at zero. Failed sessions cannot retry through the broker.
- `relay.py`: network-only HTTP relay in a separate non-root container. It mounts only the private socket directory and relay source, has no application DB, provider credentials, repository or external network. Worker reaches this relay by Docker service name on its own internal network. There is no host TCP port.
- `containers.py`: one relay + one SDK worker on an internal per-run Docker network, DNS upstream disabled, capabilities dropped, no-new-privileges, read-only root, bounded /tmp tmpfs, non-root UID/GID and explicit CPU/RAM/PID limits. Worker mounts only the approved checkout **read-only** and trusted worker source. No host home/config, Docker socket, database or real provider key is mounted/passed. It receives only the scoped broker capability, fixed internal base URL and empty OAuth/auth-token overrides. Cleanup force-removes both containers and network; terminating docker's client alone is insufficient. Docker availability/image/setup failures have no host fallback.
- `worker.py`: installed SDK version must be exactly 0.2.177. Uses ClaudeAgentOptions with an explicit tool inventory, no ambient setting sources/plugins/subagents/MCP, strict MCP config, 20 turns and no fallback model. PreToolUse checks canonical repository paths and asks the broker for current authority. PostToolUse/PostToolUseFailure emit bounded results. API retries disabled; output-token limit is also enforced at broker. Text activity is logged; thinking/signatures remain private. Terminal SDK errors, refusals, permission denials, limit exits and non-completed terminal reasons fail. Only the two text-only checkpoint profiles retain native sessions.
- `execution.py`: integrated hosted task runner. Passes prompt/system/resolved organization skills via stdin, not files/command arguments. Emits existing system/assistant/tool_use/tool_result/usage/result events, redacts the scoped capability, checkpoints stored events at ~1s while active, limits logs to 5000 events/4 MB and lines to 65536 characters. Handles deadline/cancel/shutdown and waits for real process exit. Completion requires successful terminal result, process exit 0, at least one completed repository tool and reconciled paid calls. Unknown usage emits incomplete cost_summary and reserved_budget_usd; holds are not presented as spend. Outer runtime finalization persists the result and invokes existing lifecycle callbacks.
- `Dockerfile`: deployment template, requires a trusted Debian Python 3.12+ base-image digest. Pins claude-agent-sdk==0.2.177 and installs ripgrep/CA certificates. Resulting deployment image must also be pinned by digest. Transitive package locking, image scanning and build verification remain deployment acceptance work; no build has been run.

## Accounting and persistence

`storage/hosted_budget.py` owns hosted_model_requests. Its fields are id, organization_id, department_id, execution_id, task_id, model, reserved_micros, charged_micros, state (RESERVED/SETTLED/UNKNOWN), pricing_json, usage_json, created_at; organization/department FKs cascade. Reservations use BEGIN IMMEDIATE and integer micro-USD. Known configured-rate estimates are included in department spend without duplicating finalized workflow aggregates; RESERVED/UNKNOWN are separate `reserved_usd` in budget checks. Crash/ambiguous reservations never auto-expire and require audited operator reconciliation before release. No reconciliation API is added here. This does not retrofit atomic per-call reservations into existing Direct API workers; already-running legacy calls remain a cross-backend concurrency limitation.

## Verification boundary

The local HTTPS connector acceptance exercises `CredentialBroker.dispatch`
against a real MCP server using a scoped hosted tool alias. It checks the
audited successful receipt, bearer redaction and denial before another request
after department access is revoked. This case directly calls the host broker.

The selected SSE decoder, settlement-order and summary tests passed with real
SQLite in a disposable Windows source snapshot. The private Unix HTTP, Docker,
SDK, live inference and browser paths were not run. Container/network behavior,
SDK wire compatibility, rate bounds and complete cancellation are still
unverified. The feature is disabled by default. See docs/claude-hosted.md for
deployment requirements and acceptance gates.

Hosted final answers use the existing direct_outcomes completed/blocked envelope. Missing or blocked outcomes are FAILED. Only successful personal turns advance the checkpoint; a failed follow-up can still use the last successful checkpoint.

Workflow mid-run budget checks subtract this execution’s already-accounted settled hosted usage from the incremental workflow total, avoiding charging the same in-flight SDK usage twice before final aggregate rollup.

The digest-pinned image binds Agent SDK 0.2.177 to bundled Claude Code CLI 2.1.317 and checks session-init metadata. The editor uses an exact generation-bound writable lease with explicit Write/Edit grants. The verifier uses an independent read-only copy. Exact Docker terminal exit and cleanup govern shared attempt settlement.

The required hosted image CI verifies that the pinned SDK wheel imports, contains the exact bundled native CLI, and accepts that CLI as the configured client binary. The probe runs in Docker without networking or provider credentials. Live session-init and brokered inference remain separate acceptance.

## Connector-only reads

Hosted Claude steps can use a nonempty governed read-only connector inventory.
Connector mode excludes repository workspace mounts, local tools, reviewers,
arbitrary egress and writes. The worker starts in an empty read-only directory and
uses the pinned SDK client with the in-process `platform` MCP server. Tool names,
descriptions and input schemas cross to the worker. `/tools/call` on the existing
private broker requires its run capability, an exact frozen alias and bounded JSON.
The host checks current workflow revision, actor/grants, budget and exact resource,
then dispatches through the common executor. An observed tool success and durable
receipts for declared connector work are required for completion. Linux Docker,
the bundled SDK/CLI, and live provider behavior require deployment verification.


Hosted execution uses a dedicated reader shutdown Event; the registered stop Event is exclusively runtime cancellation. Output lines are bounded by MAX_LOG_BYTES and cumulative event/log limits, allowing legitimate larger assistant/result frames.
