# Optional external adapters

Inactive source_copy.PreparedSourceCopy(snapshot,parent,current) prepares a fresh
private fd-anchored GitLab source copy, new files only (0400) and dirs0500, without
Git metadata, executable grants, symlinks/hardlinks or credentials. Mandatory
current(scope,commit_sha,snapshot_sha256) checks repeat through preparation and
verify(). Exact inventory/bytes/UID/inode/link/mode checks precede internal receipt.
Context close and failed entry clean only owned preparation data. Replaced roots
are preserved; cleanup errors retain private reconciliation evidence. Modes are not a
read-only mount, OS sandbox or Runner readiness/termination proof. No active
registration, Job mount/cache or engine invocation. Exact contracts/gates:
[source copy](../../docs/architecture/ai-62-source-copy.md).

Inactive gitlab_snapshot.py/gitlab_snapshot_contracts.py extend GitLabReadClient
with snapshot(ref): pinned recursive tree pagination and raw blobs, repeated
current whole-repository read checks, Git object identity verification and bounded
immutable opaque bytes. Only regular files/directories; links/submodules/LFS,
traversal/.git/aliases and partial/capped inventories reject. No filesystem,
checkout/cache/mount, writes or active tool. Stable encoded source bytes exclude
plan/attempt authority to avoid input-checksum cycles. Exact limits/gates:
[snapshot contract](../../docs/architecture/ai-62-gitlab-snapshot.md).

Inactive gitlab_read_contracts.py/gitlab_read.py add GitLabReadClient bound to one
numeric project, immutable plan, connector and explicit HTTPS origin/CA. project()
projects exact-ID metadata; resolve_ref() freezes a branch/tag/ref to a full commit
and verifies pinned SHA identity. Closed paths only, PRIVATE-TOKEN host callback,
repeated current(scope,operation,subject) checks, post-read credential rotation
check, no redirects/environment proxy/cookie auth or retries. No global discovery,
checkout/cache/archive/submodule, write, catalog/tool or runtime wiring. Existing
GitHub implementation is unchanged. Contract/gates and unexecuted scopes:
[GitLab reader](../../docs/architecture/ai-62-gitlab-read.md).

`channels.py` contains the single Telegram/Slack message delivery implementation used by MCP verification and workflow notifications. It has no startup/container imports. `find_channel_connector(database, provider, organization_id)` selects a connector only from the supplied tenant's catalog. `resolve_telegram_target` retains configured-chat placeholder resolution. `deliver_channel_message` accepts a configured connector, target and text, sends once with a five-second timeout, and succeeds only after HTTP 200 and provider `ok=true`.

Telegram uses bot_token and chat_id/allowed_channels; Slack uses bot_token and the selected channel through chat.postMessage. Missing credentials/connectors or unsupported providers raise ChannelDeliveryError. Exceptions shown to users omit credential-bearing URLs and provider bodies. There are no automatic retries or simulated successes.

MCP POST `/api/v1/mcp/test-channel-message` returns 503 for an absent connector, 400 for delivery/configuration rejection, and the existing success envelope with delivery=delivered only on acknowledgement. If an audit actor exists, mcp_tool_calls progresses STARTED → COMPLETED or FAILED. No new schema columns are introduced.

WorkflowNotifier is an optional composed adapter; notification exceptions never change workflow execution outcome. Audit IDs use call_notify_{execution_id}; an existing call is not automatically resent. Unconfigured connectors/no audit actors are logged as unavailable without claiming delivery. Delivery acknowledgement/audit are not a transactional exactly-once guarantee; no outbox or retry worker is introduced. All source files stay at most 500 physical lines. No messages were sent and no runtime checks were performed in this task.

## Governed workflow execution tools
New modules are independent of backend startup/router imports:
- tool_definitions: hard-coded executable inventory, strict Pydantic RepositoryInput(repository,days=7,1..90) and MessageInput(channel_id,text<=60000), real resource ID validation, and deterministic implementation metadata registration. Canonical GitHub tools are get_repository_activity/list_commits/list_issues/list_pull_requests/list_releases; Telegram send_message and Slack post_chat_message. Unknown providers/actions are unsupported, never simulated. ensure_tools may register missing mcp_tools metadata but never creates/changes grants. Department wildcard grants cover newly registered implemented tools; explicit lists must include the requested names.
- tool_scopes: execution/step snapshots in server-owned SQLite records. Bound org/department/workflow/execution/task/agent/current initiator; declared connectors/resources/tools cap access. All steps of an integration-backed workflow receive a scope, even model-only steps with no tools. Empty agent permission configuration delegates only the explicitly governed workflow scope; nonempty agent config/database grants further restrict tools. dangerously_skip_permissions never bypasses connector policy. Live task/execution, expiry, initiator status/role/membership, current agent/tenant, connector status, resource allowlists, department/tool grants and budget are rechecked per call. Permission/config growth cannot expand a captured scope; revocation invalidates use.
- provider_http: stdlib HTTPS to fixed api.github.com/api.telegram.org/slack.com hosts, verified TLS, 10-second socket timeout, <=2 MB responses, no redirects, proxy inheritance, caller URLs, credential-bearing logging or automatic retries. Provider bodies/headers are excluded from errors.
- github_activity: authenticated read-only commits/issues/PRs/releases, API version 2026-03-10, UTC lookback and bounded pagination (3 pages of50 per category; <=45000 projected content characters). Issues/PRs use updated_at; releases use published_at; ordinary tags are excluded. Cap-hit output explicitly marks partial=true. Only selected fields are returned, tagged untrusted_external_data; no repository script/content executes. Permissions are rechecked before/after each HTTP request.
- scoped_channels: literal Telegram numeric IDs/@channel usernames or Slack C/G IDs; no alias guessing, first-channel fallback, Markdown execution, external link previews or arbitrary methods. Slack mention/control delimiters are escaped. Sends succeed only on HTTP200 and provider ok=true. A dispatched message cannot be rolled back by later cancellation.
- tool_executor: runtime tool schemas narrow repository/channel enums to the frozen scope; model-supplied credential/URL/identity fields are forbidden. Each actual invocation atomically claims a deterministic call_exec_ audit ID before I/O; at most32 new connector calls per step. Duplicate reads reuse a successful receipt after fresh authorization. Delivery is at most one attempted logical report per task/connector/channel; changed text or unknown/failed attempts are not retried. Calls progress STARTED→COMPLETED/FAILED. Known denied tools use call_denied_ FAILED audits without hostile arguments. Message audits store only channel ID + text SHA256, not message bodies or credentials. Read results are persisted as private audit data. Completion checks require receipts for every declared repository/channel and explicitly requested operation; prose is insufficient. These are application audit records, not a tamper-proof/exactly-once system.
- notification_guard: frozen completion binding, exact connector lookup, current initiator/grant/tool/channel checks and a real execution agent as audit actor. An explicit successful send step suppresses duplicate completion delivery to that destination. Atomic call_notify_ claims forbid ambiguous resend; notification failure remains an optional delivery failure rather than fabricated success or a changed model result.
Existing channels.py remains the separate legacy manual verification/ChatOps adapter; governed runtime/notification execution uses the stricter scoped_channels implementation. Nothing here is an OS sandbox or a defense against arbitrary trusted backend code. No GitHub writes, GitLab/Trello/SQL/filesystem tools or CLI-MCP bridge are implemented in this version. Tests were added as source only; no execution or live calls were performed.

Optional delivery correction: invalid completion-notification configuration is persisted as notification_error inside workflow_execution_tool_contexts and does not abort authorized data steps. Explicit send steps still fail when their required destination is invalid. A step with authorized_resources uses only the referenced subset of its declared mcp_servers (older builders copied notification connectors into all steps); unrelated connector declarations do not authorize sends. Optional notification failures remain blocked/audited without converting a good summary into a failed model run.

Manual MCP channel tests now reuse scoped_channels, including exact target and provider receipt checks; channels.py remains for legacy ChatOps callers only.

provider_http reads bounded error bodies and maps recognized Telegram rejection descriptions to fixed safe diagnostics (missing chat, bot membership/posting rights, blocked bot, migrated group, bad token, rate limiting). Unrecognized response text, migrated destination values and credentials are never reflected. No permission/target changes or retries occur automatically.

Telegram diagnostics additionally recognize bots-cannot-message-bots, bot-cannot-initiate-user-conversation and deactivated-recipient rejections using fixed safe text. No raw response is exposed and no destination is automatically changed.

Notification diagnostics preserve ToolAccessError safe policy/provider messages in both mcp_tool_calls.error and the surfaced notification_error. Unexpected exception details remain generic to avoid credentials. Existing failed/unknown claims are never retried automatically; earlier generic errors cannot be reconstructed.

## Lossless multipart reports
message_parts.py splits plain-text reports up to60000 Unicode characters into
parts <=3500 UTF-16 units, including [i/n] headers when multipart. Content and
whitespace are preserved, with preferred newline/space boundaries; no ellipsis.
scoped_channels sends sequential parts with3.1-second spacing between parts of
this report and reauthorizes each part. Pacing is not a global rate-limit guarantee.
A logical report is one existing atomic audit claim, not a claim per part. All
parts must return verified receipts before COMPLETED. Receipts retain the first
provider_message_id plus provider_message_ids and parts_delivered. Failures retain
acknowledged-count diagnostics; failed/unknown batches never automatically resume
or resend, even after partial delivery. No individual chunk-progress transaction
or exactly-once guarantee is introduced. Manual test input remains <=3500 chars;
runtime MessageInput permits <=60000. Tests and live calls were not run.

## Repository workspaces (`repo_workspace.py`)
Not a model-callable tool. Server-owned operations `clone_repository` and `open_pull_request` get metadata-only mcp_tools rows (`tool_repo_<sha>`) for agent permission and audit checks; they are not added to OPERATIONS. authorize_workspace rechecks the execution context initiator, tenant/department agent, CONNECTED GitHub connector, credentials, repository in allowed_repos, department grants (open_pull_request must be explicit; `*` is rejected for writes), agent MCP restrictions and budget. It runs before clone, before push and before PR creation. Host git ignores system/global config, disables hooks/fsmonitor/symlinks/submodules/redirects/non-HTTPS protocols, and receives the token only via GIT_CONFIG_* env extraHeader. Clone: depth 1, single branch, no tags, --separate-git-dir outside the mount, worktree .git pointer removed; every later git call passes explicit --git-dir/--work-tree. Publish: add --all, reject .github/workflows/, .github/actions/, .gitmodules, >200 files or >50000 changed lines, commit --no-verify, push HEAD to a new branch with an empty --force-with-lease (branch must not exist), then POST /repos/{repo}/pulls draft=true (provider_http.request_json now takes accepted statuses; 201 here). The PR body fences untrusted model output. Audits are `call_repo_<sha256(task:operation)>` STARTED→COMPLETED/FAILED with no automatic repeat. git stdout/stderr is never surfaced. Storage: workflow_repo_workspaces(task_id, execution_id, workspace_json) with state ACTIVE/RELEASED. Static review only; no GitHub calls were made.

## Workflow secrets (`workflow_secrets.py`)
store_secret validates UPPER_SNAKE names (rejecting reserved names, PLATFORM_* and DOCKER_*), at most 50 per workflow, 32 KB per value, and exactly one of value/external_ref. Encrypted values use AES-256-GCM (cryptography) with PLATFORM_SECRETS_KEY (base64 of 32 bytes) and AAD `workflow-secret:v1:<workflow>:<name>`. External values are AWS Secrets Manager ARNs limited to PLATFORM_EXTERNAL_SECRET_ARN_PREFIXES, rechecked at use and fetched with lazily imported boto3; provider errors are replaced by fixed text. resolve_workflow_secrets is all-or-nothing and checks the row's organization. repo_workspace.open_workspace resolves settings/secrets after authorization and before cloning, writes a host-only 0600 redactions.json when secrets exist, starts egress when allowlisted, and records machine_size/egress/secret_names (never values) in workflow_repo_workspaces. publish_workspace refuses changed files containing any secret value (>=4 chars). Storage: workflow_secrets table (UNIQUE workflow_id+name, ciphertext/nonce BLOB or external_ref, FK cascade) through WorkflowSecretsRepository: list (metadata only), get material, upsert, delete.


Repository workspace configuration now rejects params.required_outcome=pull_request unless params.workspace exists in write mode. Existing prepare_execution_context validates the pinned sandbox image after current workspace authorization and before any workflow step/start notification. No Docker/network calls in this preflight. Explicit open_pull_request grants remain required; wildcard grants do not cover writes. No grants were edited. Source review only.


prepare_execution_context also validates the pinned proxy image before steps when workflow settings enable network_allowlist. No proxy/Docker process is launched by this static check. Workspace permission metadata is registered by chat catalog reads independently of grants; wildcard write restrictions stay enforced. No runtime checks performed.


Channel action configuration now requires exactly one matching step mcp_servers connector and authorized_resources destination/tool (send_message or post_chat_message), in addition to its explicit source dependency. Workflow execution preflight checks every channel action before any steps, preventing a malformed final notification from being discovered only after a PR is published. The saved Core plugin patch PR workflow notify_done scope was repaired with an immutable configuration revision; historical failed execution status/PR receipts were retained and nothing was retried. No tests/build/startup/provider calls or messages were performed. Repository workspaces still use per-step shallow clones cleaned up afterward; a shared Git-object cache is not implemented by this repair.


## Persistent repository object cache (2026-11-02)
repo_cache.py replaces open_workspace's fresh network clone with a persistent backend-only bare object cache. Default root is <SQLite database parent>/repo_cache; PLATFORM_REPO_CACHE_DIR can override it. Hash namespaces separate organization, connector and case-insensitive GitHub repository. Cache/tenant/entry directories are backend-owned 0700; 0600 no-follow lock files use cross-process POSIX flock (30s acquisition limit). Neither cache nor Git metadata is mounted in the sandbox. No credentials/remotes/helpers are written to cache config; current credentials travel only in the existing sanitized Git environment.
Every use reauthorizes after acquiring its lock, resolves the advertised remote default branch or exact requested branch/tag, then fetches depth=1 into refs/cache/tip with fsckObjects, no tags/submodules/redirects and automatic maintenance disabled. Lookup timeout is30s; fetch retains the existing180s bound. Revocation, cancellation, credential rotation, missing ref or network failure fails closed with no stale/offline fallback. Authorization is rechecked before fetch, before materialization and afterward. Write workspaces still require branch bases; tags are detached read checkouts.
Materialization initializes a new separate gitdir, copies Git objects/shallow boundaries without hard links or alternates, checks out the refreshed commit, and removes the worktree .git pointer. Cache config, refs, credentials, edits and run-created commits are never copied back from executions. Independent object copies allow concurrent runs and cache eviction without corrupting active workspaces. Existing close_workspace still deletes each run's container/worktree/gitdir but retains the shared cache.
Retention is lazy per tenant: PLATFORM_REPO_CACHE_TTL_SECONDS defaults604800 (7 idle days), PLATFORM_REPO_CACHE_MAX_ENTRIES defaults8, PLATFORM_REPO_CACHE_MAX_ENTRY_BYTES defaults536870912 (512MiB). Expired/LRU idle entries are removed under their own locks; busy entries are skipped and may temporarily exceed limits. Oversized entries are not retained after a usable independent checkout is created; these are retention limits, not hard fetch-time disk quotas. Lock files persist to prevent lock-inode races. Cleanup errors defer eviction without invalidating a checkout; refresh/materialization failures invalidate that cache entry. No cleanup daemon or stale branch reuse.
workspace_json.repository_cache and the existing clone_repository audit receipt record {hit,refreshed,retained,commit,base_branch}; hit means an existing cache entry, not measured byte savings. No SQLite schema/API changes or new callable tools. Source contracts in test_repo_cache.py use real local Git/files and no external transport mocks; they were not executed. No tests/build/typecheck/Docker/GitHub/model/workflow calls performed.


notification_guard.deliver_notification adds optional event_key (default complete). Completion keeps legacy call_notify_<execution_id>; start/step events use deterministic hashed suffixes. Audit arguments include event plus destination/message hash. Step events use the corresponding execution step agent; start uses the first explicitly assigned workflow agent captured as context.notification_agent_id when no step row exists. Current tenant/department/initiator/connector/tool/channel policy is rechecked for every send/part. Legacy final bindings retain suppression after an explicit same-destination delivery; new lifecycle modes distinguish task deliveries from progress and do not suppress a requested final report. Atomic claims prohibit automatic repeat of completed/failed/ambiguous sends. No new tables/permissions, retries or externally sent messages in this task.

## Hosted SDK repository preparation
repo_workspace.open_workspace resolves the step backend. claude_code requires a read workspace, no workflow secrets or egress, checks PLATFORM_CLAUDE_SDK_IMAGE, clones through existing current-policy/cache/audit logic and persists execution_backend=claude_code with container=null. The runtime hosts the separate SDK container; close_workspace still releases run checkout state. Direct API container preparation is unchanged. tool_scopes.prepare_execution_context checks the SDK-specific image and secret restriction for hosted workspaces before any work. No grants or production runs changed; no execution verification.


github_prs adds read-only list_open_pull_requests(repository,author?) without lookback, bounded300 open PRs, and get_pull_request_review(repository,pull_number) with immutable head/base, files/patches (<=60000 chars), reviews/checks/statuses (bounded300 each) and synthetic merge-commit checks. Missing/binary/truncated patches, draft/unknown/dirty state, missing/failing CI or change requests block candidate_ready. github_activity PR projection now includes author/labels/branches/draft/URL. tool_definitions uses operation-specific strict schemas. pr_approval_policy extracts candidates only from successful persisted review receipts and rechecks current authority; model claims never pin merges. merge_pull_request is metadata/server-only, explicit department and agent grant required, wildcard rejected. provider_http allows explicit PUT only to fixed GitHub host. Approved SHA-pinned squash merge requires merged=true and commit SHA receipt; unknown/failed writes are never retried automatically. GitHub rules remain final authority; head SHA is atomic provider precondition, base is rechecked immediately beforehand (no REST atomic base-SHA precondition).


AI-15 target adapter contract is documented in docs/architecture/adr-ai-15-generic-connector-governance.md. Future descriptors/strict schemas/provider resource canonicalization/event verification and reconciliation must be backed by implementations and conformance tests; no generic arbitrary-URL/shell shortcut. Existing GitHub/Telegram/Slack dispatch remains current behavior until P01/P02 refactor. Provider verification is separate from metadata configuration and business authorization.

## AI-16 repeated capability checks
Existing adapters now share governance.enforcement.require_capability: tool scope preflight/step preparation and per-call authorization, repository clone/push/PR, notification targets and PR review/merge subject authorization. Execution context stores governance policy snapshots and workflow_revision. Current and frozen typed policy intersect existing exact scopes/legacy grants/current identity/agent/budget; no receipts or authenticated approval checks removed. Generic requires_approval blocks dispatch; only existing server merge path can continue with its persisted authenticated approval. AI catalog remains configuration-only. Full compatibility/branch limits: docs/architecture/capability-policy-v1.md. No live connector calls/messages executed.

## AI-18 adapter authority limits
../../docs/architecture/p01-policy-algebra.md distinguishes explanatory decisions from actual dispatch. Keep existing exact captured tool/resource scopes, current user/grant/resource/budget checks, task/run lifetime and successful receipts in addition to typed current/captured policy. Never use arbitrary HTTP, shell, another connector/agent or broader resources to evade denial. Internal approval_path is not a caller flag or approval grant; merge stays server-only behind persisted personal approval and fresh reviewed-SHA evidence. Channel send/listen/approve are independent; legacy callbacks stay disabled. Unknown writes do not become retryable just because policy was relaxed. These are contributor instructions, not new adapter behavior.

## AI-19 PR adapter slice
github_pr_evidence owns version2 immutable PR/diff/CI/review/branch evidence, bounded pagination/patches and strict fail-closed merge readiness. github_pr_writes implements explicitly declared, exact-head comment_pull_request and review_pull_request (COMMENT/REQUEST_CHANGES only). tool_definitions adds three separate reads, strict write schemas, effects and read dependencies; unknown schemas reject. tool_scopes binds resources per operation and never implicitly adds new writes to old resource-only steps. tool_executor redacts/hashes body in deterministic audit identity and requires acknowledged provider write receipts. pr_merge reserves call_merge_ before PUT, validates a current personal persisted RESOLVING claim/exact subject and stores approver/agent/SHA/time receipts; status UNKNOWN/NOT_DISPATCHED is in result JSON while existing call status is FAILED. pr_approval_policy requires version2 proof fields and accepts per-request approver guards. Exact bounds, unsupported branch rules, grant compatibility and unverified provider paths: ../../docs/github-pr-governance.md. No live writes/reads/merges occurred.

Review precedence uses validated timezone-aware submitted_at, with ID only as a tie breaker and case-insensitive reviewer identity. A review created earlier but submitted later must supersede an older approval; malformed chronology marks partial evidence and blocks merging.

GitHub PR clients bind headers to the captured credential and compare it with the current authorized connector before each request. Rotation/revocation blocks subsequent old-header requests; in-flight writes cannot be recalled and acknowledged receipts must still be preserved.

channel_providers.py owns trusted registry adapters, immutable channel ID validation and runtime-supported uses. It projects IDs from existing MCP channel configuration. Adding an adapter does not install runtime dispatch.

See [AI-24 provider and identity boundaries](../../docs/channel-identity-policy.md) before adding a provider or using bindings in execution. Keep canonical provider identity and verification in the adapter and current authorization in the shared server path.

identity_proofs.py verifies Telegram private bot messages and Slack signed slash commands, then extracts a stable personal provider subject. Its adapter registry is separate from execution and channel approval.

AI-28 channel_ingress verifies provider bytes using shared identity-proof signature functions, then projects only stable event metadata. ingress_tls checks certificates for the configured public origin and pins global resolved IPs.

See [AI-30 webhook operations](../../docs/webhook-ingress.md) for proxy requirements, provider verification, retry semantics and incident recovery.

INGRESS_ADAPTERS in channel_ingress.py is the trusted provider registry for event verification and projection.

Verified channel adapters project optional message text internally for trigger matching. Identity proof commands and raw provider envelopes are never staged as trigger input.

Signed Slack slash commands other than /platform-link enter ingress as COMMAND after installation and bounded field validation. Slack trigger_id supplies the deduplication identity.

telegram_approval_cards owns Telegram rendering and callback projection. Captured and current governance restrict delivery. Terminal edits retain Details and remove decision controls.

Telegram cards show up to 1,000 characters from the explicitly selected summary_step. The optional dashboard link is independent of callback verification.

Terminal Telegram cards include pinned PR identities and bounded findings. An oversized report fails delivery without truncating reviewed subject identities.
Governed completion names the required operation and exact configured targets when successful tool receipts are missing.
Open PR discovery filters provider results by open state and exact requested author. Review batch scopes enforce the discovered PR numbers at invocation.
Receipt-scoped review completion requires a successful audited call for every PR in the authorized batch.
Batch review scopes also capture the exact author from the discovery receipt. A review result must still match that author and open state before it can receive a successful receipt.
Fresh PR evidence after human approval must match the approved subject author as well as the pinned head and base SHAs.
Execution preflight defers receipt-scoped terminal PR approval delivery authorization until the gate has eligible subjects. Review and discovery scopes still receive normal preflight checks.
PR evidence exposes observed_ci_passed and approval_ready separately from candidate_ready. The PR gate can pin observed-CI approval candidates. Fresh merge evidence still requires the full GitHub merge policy.
New approval subjects pin the directly observed target branch ref and SHA in addition to PR head and provider-reported base. Stable differences between the two base values are diagnostic. Fresh merge checks observed CI and both pins, then submits a head-pinned merge for GitHub to enforce repository rules. Legacy subjects retain the strict evidence path.
Telegram approval callbacks accept channel-attributed posts when sender_chat matches the channel. The signed action and stored delivery receipt still bind the decision to the exact bot, channel and message.

Telegram approval action payloads and provider verification are documented in docs/interactive-channel-approvals.md. Keep callback identifiers and secret material out of diagnostic responses.

AI-49 Slack approval cards use fixed-host chat.postMessage/chat.update and exact channel plus timestamp receipts. Slack form block_actions are decoded only after raw signature verification, and the button value binds the token to its exact action.

Authenticated Socket Mode payloads reuse Slack event, slash command and block action projection. HTTPS continues verifying raw signatures before parsing. The socket dispatcher checks the current installation and credential digest before handling each envelope.

All PR merges, including target-SHA approvals and successors, require current v2 candidate readiness, GitHub approval, base freshness and required checks before the provider write. Target revision changes, changed PR head/author and incomplete evidence surface separately.

merge_subject commits both COMPLETED tool receipt and approval advance_pending in one SQLite transaction following verified provider acknowledgment.

Exact approved PR writes reuse WorkflowToolExecutor with a server-provided approval recheck, existing tool scope and audited write claim. Approval text appears in chat cards before action buttons.

Exact PR write scopes carry a server-only fingerprint. Preflight can inspect requires_approval capability decisions; execution requires the claimed action callback before preparing scope and on each provider request. Ordinary tool scopes cannot use the approval path.

Slack slash-command identity proof trims challenge whitespace before exact token matching.

Telegram checkpoint cards render the frozen approval mode: eligible initiator/author
may decide CONTINUATION; INDEPENDENT requires another eligible person. Slack reuses
the same card content. Delivery/callback signatures and identity checks are unchanged.
The shared storage eligibility applies mode to callbacks and quorum/resume, and
protected exact PR writes retain mandatory INDEPENDENT authorization.

AI-81 reuses repo_workspace.validate_repository_target for the shared workflow declaration. The function checks existing exact GitHub owner/repo and plain ref syntax and performs no I/O.

AI-82 shared_run_workspace.SharedRunWorkspace prepares a pinned private checkout on the owning host using the scoped Git cache and current editor authority. The host lock serializes preparation, writer launch/settlement, and release. The trusted stop proof must match the writer attempt and generation. Source-only, absent from the active runner.

AI-83 shared_workspace_tree captures a stopped writer's regular file tree by fd-relative no-follow traversal. The SHA-256 binds the exact base commit, UTF-8 file paths, Git modes, byte lengths and file digests. Limits are 40,000 entries, depth 64, 128 MiB total and 32 MiB per file. Empty directories have no Git representation. Verification copies are fresh trees checked against the expected descriptor. SharedRunWorkspace.freeze_writer stages and promotes by generation under the host lock, then records the digest and clears the matching writer lease. No verifier execution is connected.

AI-83 shared_workspace_verification creates a verified independent file copy for a declared verifier, confines synchronous dispatch to the host ownership lock, and waits outside the lock. Trusted stop proof and current authorization precede receipt settlement. Ambiguous dispatch retains the pending claim/copy for reconciliation. No runtime adapter registered.

AI-84 shared_workspace_commit builds a host-only Git candidate using raw blob hashing and an isolated index, verifies the tree inventory and pinned parent, and applies publication path/size/secret limits. repo_workspace._run supports optional trusted stdin for Git plumbing.

AI-84 shared_workspace_publish checks declared publisher and verifier evidence, current/frozen capability and pinned base before dispatch. shared_workspace_github uses an exact create-only Git push and fixed GitHub REST endpoints, validating open-draft/head/base/repository/marker evidence. Reconciliation is read-only and PR evidence additionally needs list_pull_requests. Pending effects are never automatically redispatched. No runtime wiring or GitHub calls executed.

Shared workspace preflight captures the scope and checks each role's current repository authority under frozen policy before dispatch and start notifications. The controller repeats authorization per actual operation.

Generic task startup treats params.shared_workspace as requiring an explicit prepared sandbox, preventing accidental host inference or tools from a shared role with no owning dispatch.

Shared publish uses the live declared approval barrier and exact manifest on each write check. Workspace admission alone can evaluate an approval-required publisher policy without granting dispatch. Telegram approval cards show the safe shared revision summary.

SharedRunWorkspace.admit_new distinguishes pilot dispatch from approved-host drain. Default app mode is off.

reconcile_shared_publication requires a current operator-authorization callback before provider observation and receipt settlement. It performs exact positive GitHub reconciliation and never dispatches push or PR creation.

Shared Docker cleanup uses exact recorded IDs and positive absence. The internal stopped-workspace recovery fences a failed/cancelled execution and can adopt only a uniquely observed exact name/label after uncertain creation. Unverified absence retains the fence.

Shared recovery requires the free run-wide owner lock and exact durable host before marking an orphan RUNNING execution and active task/step rows failed. It then fences and retires journaled resources, retaining unresolved holds.

Stopped shared recovery records recovered_at after exact resource settlement or confirmation that no checkout was created. Repeating an already completed recovery is safe.

Shared checkout uses materialize_shared_checkout to reconstruct exact pinned blobs and Git modes without worktree filters. The cache's default materializer remains the legacy path.

Shared publication retains confirmed Draft PR evidence even if the subsequent current-authority check prevents the workflow from reporting success.

Shared publication takes the exact durable publisher task ID from workflow dispatch and refuses substitution on an existing intent.

SharedRunWorkspace binds the declared editor agent to immutable checkout ownership as well as the editor step key.
