# Claude Agent SDK hosted backend

## Status

Hosted Claude supports isolated repository analysis and governed connector reads through the Claude Agent SDK. The backend is disabled by default. Verification covers local authorization and receipts. Linux container, SDK and provider execution remain deployment acceptance gates. Direct API is also available. Codex and Antigravity remain pending.

The design follows the official hosting and secure-deployment guidance:

- https://code.claude.com/docs/en/agent-sdk/hosting
- https://code.claude.com/docs/en/agent-sdk/secure-deployment
- https://code.claude.com/docs/en/agent-sdk/python
- SDK version pinned to the observed release https://github.com/anthropics/claude-agent-sdk-python/releases/tag/v0.2.177

## Architecture

Workflow engine -> hosted task runner -> SDK worker container -> HTTP relay container -> private Unix socket -> host credential/policy/budget broker -> fixed Anthropic Messages endpoint.

Only the host broker decrypts the organization's Anthropic key. The worker sees an expiring, run-bound broker capability; it has no database or provider secret. The relay has no repository, secrets or external network. No host TCP listener or host-gateway mapping is used. A separate internal Docker network is created per hosted run. Repository data still goes to the organization's selected Anthropic model by design.

## Personal task sessions

Set the persisted agent's `runtime_provider` to `claude_code_native` and
configure `PLATFORM_HOSTED_SESSION_ROOT` as an existing service-owned absolute
directory with mode `0700` on the native Linux deployment. Use a separate
directory for each platform database. The existing SDK image, Anthropic key,
pricing and feature flag also apply. The server authenticates a personal
task's initiator and rechecks their current task and department access during
each turn. The personal profile has an empty read-only workspace and uses no
project files, skills, runtime tools or connectors.

A chat follow-up reuses its persisted task ID and the exact saved native
session. The current CLI restores the prior JSONL inside its ephemeral config
directory and resumes it via the SDK. The host checks that the new transcript
extends the previous one, encrypts it with the existing deployment secrets
key, and records a successful turn only after budget reconciliation and
confirmed container cleanup. A credential, image, model or agent instruction
change invalidates continuation. Forks, older unbound sessions and delegate
tasks cannot enter this profile. See the [pinned SDK source](https://github.com/anthropics/claude-agent-sdk-python/blob/v0.2.177/src/claude_agent_sdk/types.py)
and [Anthropic’s session documentation](https://platform.claude.com/cookbook/claude-agent-sdk-05-building-a-session-browser).

Retention is deployment-managed. Include the private directory in the
deployment's retention and encrypted-backup policy. Local checkpoint tests
exercise the storage, pipe and authority contracts. Native Linux, SDK resume
with real transcripts, Docker and Anthropic inference require acceptance.

## Interactive workflow sessions

An independent `type: agent.session` step can select
`params.execution_backend: claude_code` with the normal Slack or GitHub
`params.session` binding. Enable the existing
`PLATFORM_WORKFLOW_AGENT_SESSIONS=1` worker and provision the private native
checkpoint directory and hosted SDK configuration above. The saved workflow
revision and exact step control admission. The text profile uses an empty
read-only workspace and requires a compatible Anthropic agent, explicit
pricing and a linked personal initiator. It excludes skills, workflow secrets,
tool network access and shared workspaces.

A verified input can claim one turn from the original thread or pull request.
The host checks the original verified subject, connector configuration,
workflow revision, current access and native session before loading the
checkpoint. The next input waits for a durable turn receipt after verified
container and network cleanup. An undispatched failure can safely settle its
receipt. Ambiguous cleanup keeps the run fenced. The verified `/done` input
restores the DAG once with the final answer and cumulative ledger usage.

The SDK and its bundled Claude process both run inside the container. The worker passes the exact wheel-bundled binary to the SDK via `cli_path`. It checks Claude Code 2.1.317 before starting the SDK and checks the live SDK init event for the same CLI version and `/workspace/repo` working directory. The host records SDK version, CLI version and image digest from this session and checks the Docker worker's terminal state. Permission hooks complement the read-only mount, non-root process, read-only root, restricted network and resource limits. The first release does not expose Bash, file writes, agents, browser tools, external MCP, user plugins, hooks from the repository, workflow secrets or tool-network egress. Existing repository clone authorization is retained. Publication/draft PR workflows must continue using Direct API for now.

## Configuration (not executed)

Supported host: native Linux Docker. This Unix-socket bridge is not claimed to work through Docker Desktop on macOS/Windows or a remote Docker daemon. Host and Docker daemon must see the same local paths. The server must retain Docker daemon control; it is never given to the agent container.

1. Prepare a trusted Debian Python 3.12+ base image pinned by digest. Build the template at poc/runtime/claude_hosted/Dockerfile only when deployment execution is authorized. It requires a wheel for SDK 0.2.177 and the bundled CLI pin for that release. Review/lock transitive dependencies and scan the final image before deployment. Preload the final image by digest. Task startup uses Docker's no-pull policy.
2. Set PLATFORM_CLAUDE_SDK_IMAGE to that final name@sha256:... and PLATFORM_ENABLE_CLAUDE_SDK=true only after acceptance. No actual flag/environment change was made in this task.
3. Configure PLATFORM_SECRETS_KEY and the organization's own direct_anthropic API key in Runtime settings. Configure the exact Anthropic default/model and explicit finite non-negative token prices through the existing pricing configuration. No environment/global API-key fallback.
4. Use an organization/department-bound workflow agent with Read/Glob/Grep grants and an authorized GitHub clone_repository grant. Organization Anthropic credentials are independent of GitHub connector credentials. Hosted agent provider overrides must be absent or compatible with Anthropic.
5. Set workflow `settings.execution_backend=claude_code`, or override one step with `params.execution_backend=claude_code`. For repository analysis, declare `params.workspace.mode=read`. For connector-only reads, declare `mcp_servers` and the exact read operations and resources in `params.authorized_resources`. A connector-only step starts in an empty read-only directory and uses the same host connector grants and audited receipts as Direct API. These two modes require an empty secrets and egress configuration and no reviewer. Choose a Claude model or inherit the organization's Anthropic default.

The connector-only worker uses the SDK client with an in-process MCP server, while the host broker authorizes and executes calls. [Claude SDK custom-tool guidance](https://platform.claude.com/cookbook/claude-agent-sdk-04-migrating-from-openai-agents-sdk)

Example native definition fragment:

```yaml
settings:
  execution_backend: claude_code
  model: claude-sonnet-4-20250514
steps:
  - key: inspect
    name: Repository analysis
    agent_id: existing-department-agent
    prompt_template: Inspect the repository and explain the authentication flow, citing actual files.
    params:
      workspace:
        connector_id: existing-github-connector
        repository: approved-owner/approved-repo
        mode: read
```

IDs and model are illustrative. They must exist and be currently authorized. Merely saving this definition does not create grants or prove readiness.

## Lifecycle and visibility

Whole-DAG preflight checks the hosted step shape, current agent/tool grants, key/pricing configuration and static feature/image requirements before earlier steps execute. Existing integration preflight checks repository policy and rejects workflow secrets. Runtime rechecks policy on each model and tool authorization request. The host enforces timeout/cancel/shutdown, removes containers and checks actual process exit plus SDK result and completed tool activity. Failures never automatically switch backends or retry paid work. Final model answers must satisfy the existing completed/blocked envelope; missing input, unsupported deliverables or malformed outcomes fail rather than appear completed.

The host creates the worker and records its Docker container ID before attach
and launch. Completion checks the exit status of that exact container.
Cleanup stops the attach client, force-removes worker and relay containers,
and queries the daemon for their absence and network removal. Failure to
confirm cleanup is an error. Durable host restart reconciliation and
generation-bound writer dispatch are separate shared-workspace work.

## Shared workspace role binding (AI-88 source contract)

The hosted task entry point also accepts an internal binding containing the
declared role and shared workspace generation. The editor must still own the
exact durable writer attempt. A verifier must hold its exact pending receipt
for that generation, base and digest. Every broker call rechecks this state,
the agent's GitHub access, hosted tool grants, Anthropic key version and
running execution identity.

An editor's single worktree mount is writable and requires an explicit
`Write` or `Edit` grant in addition to read tools. The wildcard still
expands only to read tools. Worker hooks deny write paths outside the mount,
Git metadata components and symlink traversal. Editor success requires a
completed write tool call. The verification copy is mounted read-only and
has a separate process and broker. Both roles retain fresh ephemeral sessions
and the existing no-shell, no-workflow-secrets, and no-tool-egress boundaries.

The source dispatcher reuses normal hosted task execution and finalization
and binds its container evidence to the exact task and workspace generation.
The callback currently executes synchronously under the host ownership lock.
Only a returned dispatch with confirmed container cleanup can release its
workspace lease, and only an observed worker exit can produce a verifier
process receipt. The running task rechecks current lease authority once per
second even while its SDK stream is idle.

The engine accepts an explicitly injected controller. The default backend
assembly supplies none and keeps shared execution disabled. Direct API
integration and durable crash-time Docker recovery remain pending.
Shared mounts reuse the existing unprivileged repository ownership setup.
Deterministic verification commands use a separate no-network sandbox, with
evidence linked to the same revision. Live compatibility remains pending.

Workflow Logs uses existing events: execution_backend, system, assistant, tool_use (phase started/denied), tool_result, usage and result. Tool events are checkpointed about once per second. The selected run receives activity updates through its scoped detail view. For SSE responses, provisional frames flow through the private broker and relay. The broker withholds the terminal frame until usage is settled and current authorization is confirmed. Workflow Logs can show model response phases and bounded, redacted summaries when the provider request explicitly asks for summarized thinking. SDK thinking blocks, signatures and encrypted continuations remain private. Routine repository and connector steps have ephemeral sessions. Personal tasks and interactive workflow steps use encrypted native checkpoints.

## Budget semantics

hosted_model_requests records each reservation/usage with organization, department, execution and task identity; schema/state contracts are in runtime/claude_hosted/AGENTS.md. Reservations are serialized in SQLite using BEGIN IMMEDIATE. Standard text-only request size is capped at 80000 serialized bytes, output at min(agent limit,32000), successful model calls at 40. The broker reserves a conservative text/framing/cache-write estimate based on configured rates, then settles using returned token counts with conservative cache rates. It does not certify provider invoice prices. Missing or unsupported prices fail before dispatch.

Ambiguous dispatched calls retain the whole reservation as UNKNOWN; a crash can leave RESERVED with the same protective effect. They do not auto-expire or become zero-cost. Known-not-dispatched calls settle at zero. Usage summaries mark uncertainty and show reserved_budget_usd separately from known spend. Existing department budget checks include outstanding hosted holds; finalized workflow totals are not counted again. Operator reconciliation/release tooling is deferred, so ambiguous holds currently need an explicitly reviewed administrative correction.

This change does **not** implement atomic per-call reservation for legacy Direct API workers. Concurrent already-running Direct API work remains a limitation of a shared hard budget. Do not claim a globally race-free spending cap across both backends before those workers are migrated to the same ledger.

## Acceptance still required

The local SSE parsing, transcript projection and SQLite usage-settlement cases
passed in a disposable source snapshot. This does not exercise the private
Unix socket, native Linux, the pinned SDK, Docker or a model provider.

Before enabling: validate image/package compatibility, Unix socket UID permissions and relay readiness, SDK exact routes/headers and SSE parsing, fail-before-side-effects preflight, live revocation, concurrent reservations and reconciliation, all cancellation/timeout/shutdown/crash paths, secret absence from worker/container/logs, filesystem/symlink/network denial, tool/output bounds, usage pricing and rendered UI. A successful real read-only workflow must precede advertising verified readiness. Unsupported SDK auxiliary routes currently fail closed; compatibility issues may require a reviewed extension, never unrestricted API forwarding.
