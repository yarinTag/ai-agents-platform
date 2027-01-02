# Workflow operations and incident recovery

[AI-69 recovery and support](../docs/installation-recovery-and-support.md)
covers scoped diagnostics, restored installation epochs and Runner admission holds.

Start in MCP Hub → Webhook Diagnostics for ingress, Workflow Logs → Run audit timeline for dispatch and receipts, and Run approvals for the persisted decision. Correlate by execution ID. Record the affected organization, department, connector, time window, ingress ID, workflow revision, approval ID and receipt IDs. Keep raw payloads, message text, credentials and callback data out of incident notes.

## Webhooks and outbox

| Observation | Operator action |
| --- | --- |
| HTTP 200 and no new receipt | Check for deduplication, a handshake, identity proof or an ignored event. An HTTP 202 means a supported event and its outbox job committed. |
| HTTP 403 | Compare the exact connector URL and provider account, secret version, preserved body and clock. Check that all serving instances use the same authoritative configuration. |
| HTTP 429 or replay flood | Limit the affected route or pause the provider subscription. Keep verification and deduplication enabled. Check queue depth, receipt age and storage capacity before restoring delivery gradually. |
| HTTP 503 or sustained QUEUED/RETRY | Check storage permissions, free space, write contention, and that the API lifespan started the trigger worker. Preserve the queue and receipts. |
| PROCESSING remains after restart | The trigger worker can reclaim a 60-second expired lease. Check attempt count and the correlated dispatch. After the fifth unsuccessful attempt, preserve the FAILED record and diagnose the cause before authorizing new work. |
| Ingress completed but no run appeared | Check input retention, trigger match, exact channel binding, linked sender, fixed principal and current saved revision. |
| Duplicate dispatches or alternating provider verification failures | Pause affected delivery and fence divergent writers. Compare routing, account scope and database targets. Preserve a consistent snapshot of each store, reconcile dispatches and provider effects, then select one authoritative store. Do not replay the other store's jobs to catch up. |

Use [webhook ingress](webhook-ingress.md) for limits, provider-specific checks and deployment mode. For Telegram transport changes, confirm the configured webhook or polling mode and provider registration before restoring delivery.

## Workflow resource owners after restart

An expired unused resource claim can be retired before dispatch. For a terminal
execution whose outer sandbox cleanup was confirmed, acquisition and webhook
polling can retire the remaining owner after every current task cleanup receipt,
terminal step and RELEASED repository workspace agrees. A missing or outdated
receipt leaves the resource held. Reconcile active interrupted executions and
unconfirmed repository or provider effects through their owning execution and
infrastructure evidence before authorizing further work on that resource.

## Approval recovery after restart

| Persisted state | Operator action |
| --- | --- |
| DAG PENDING | Check original expiry, eligible roles and revision. An eligible user can decide in the dashboard if chat delivery failed. |
| DAG APPROVED, unclaimed | Let the worker resume the checkpoint. If it cannot continue, inspect current revision, initiator authority and eligible quorum. |
| DAG CLAIMED, run interrupted | Inspect stored step results and external receipts. Reconcile possible effects before requesting a new run. A claimed continuation is not automatically replayed. |
| Card SENDING | The card worker marks a stale claim UNCONFIRMED after five minutes. Inspect the original channel and use dashboard fallback. Never resend an initial card purely because its receipt is missing. |
| Terminal approval RESOLVING | Check the callback claim and external receipts. A queued Telegram decision can be consumed after restart. An already-consumed claim that stopped mid-resolution requires operator reconciliation. |

Disable Listen, Approve or Send on the exact binding for the affected action. For wider compromise follow [credential recovery](disaster-recovery.md). See [DAG approval recovery](dag-approvals.md) and [interactive approval failure modes](interactive-channel-approvals.md).

## Unknown GitHub merge or changed base

1. Record the exact repository, PR number, reviewed head and base SHAs, decision actor and merge receipt. Reconcile each PR separately.
2. For STARTED or UNKNOWN, inspect the provider's actual PR state and merge commit with authorized access. If merged, verify the commit against the reviewed subject and record the external evidence. If open or inconclusive, escalate with the receipt and do not retry the original claim.
3. For NOT_DISPATCHED or changed head/base, reconcile changes through the repository's normal workflow. Collect current branch-policy evidence, CI and review results and obtain a new human approval before a new governed merge.
4. Preserve prior decision and receipt records. Record confirmed and unresolved effects separately. See [GitHub governance](github-pr-governance.md) and [run audit limits](workflow-run-audit.md).

## Restoration

Confirm one authoritative receiver and database. With operational authorization, follow a new event from an approved test channel through the expected revision, run and receipt. Check dashboard access and decision history. Record the controls restored and the owner of every unresolved provider effect.

## Manual Direct provider acceptance

Run `tests/test_direct_provider_live.py` only with an isolated Anthropic or
OpenAI project and explicit budget approval. The test uses a temporary SQLite
database, generated tenant workspace and synthetic document. It launches the
normal Direct worker through a workflow, checks persisted Read/Edit trace and
usage, then opens an interactive chat, waits for its question and resumes the
same runtime session. The provider transport uses the configured production
endpoint for the selected provider.

Set the following variables for one provider per invocation. Supply the dedicated
credential through the named file, which must contain a single key.

| Variable | Value |
| --- | --- |
| `PLATFORM_LIVE_MODEL_ACCEPTANCE` | `isolated-provider-project` |
| `PLATFORM_LIVE_MODEL_PROVIDER` | `direct_anthropic` or `direct_openai` |
| `PLATFORM_LIVE_MODEL_ID` | Explicit thinking-capable Anthropic model or streaming OpenAI Chat Completions model |
| `PLATFORM_LIVE_MODEL_KEY_FILE` | Path outside repository to isolated project credential |
| `PLATFORM_LIVE_MODEL_INPUT_USD_PER_MILLION` | Current input-token price for that exact model |
| `PLATFORM_LIVE_MODEL_OUTPUT_USD_PER_MILLION` | Current output-token price for that exact model |
| `PLATFORM_LIVE_MODEL_TOTAL_BUDGET_USD` | Approved total estimated spend, in USD |

With the development environment installed, run:

```shell
uv run --no-sync python -m pytest --noconftest -q tests/test_direct_provider_live.py
```

The worker receives one third of the configured budget for each phase
(workflow, initial chat and resume), with a 4096-output-token limit. The
worker's pre-request reservation estimates are based on the supplied prices.
The provider project should have its own spending limit. The test records
the workflow and resumed session's estimated costs and selected provider/model
in JUnit when a
JUnit report is requested. On failure, inspect the isolated trace and confirm
provider charges before issuing another paid run. Ordinary CI uses the local
provider fixtures and does not invoke this manual acceptance.

### Manual paid evaluation acceptance

`tests/test_workflow_evaluation_live.py` uses the same explicit model,
credential file, token prices and total budget as the Direct provider test.
Enable it separately through `PLATFORM_LIVE_EVALUATION_ACCEPTANCE=isolated-provider-project`.
The budget is for two bounded generation workflows and two durable judge
reservations. Each test invocation uses its own disposable department and
SQLite database. The saved workflow changes its answer from amber to cobalt
while the rubric remains identical. The judge must produce scores 0 and 100,
with one settled charge for each revision and no new charge when sampling repeats.

```shell
uv run --no-sync python -m pytest --noconftest -q --junitxml=evaluation-acceptance.xml tests/test_workflow_evaluation_live.py
```

Use the designated provider project spending limit in addition to the local
estimated budget. The test records provider, model, scores and total estimated
cost. The ordinary CI evaluation uses scripted local providers.

## Manual GitHub App read acceptance

The Linux-only `tests/test_github_app_live.py` verifies authorized branch
discovery and a real parallel Git checkout through repository-scoped short-lived
installation tokens. Use two small dedicated repositories from the same
installation. Supply their expected branch commits and selected file paths in
the explicit JSON array. The workflow stores the exact two checkout receipts
in its own disposable SQLite database and removes its run-owned staging.

| Variable | Value |
| --- | --- |
| `GITHUB_APP_TEST_READS` | `isolated-repositories-only` |
| `GITHUB_APP_TEST_APP_ID` | Numeric test App ID |
| `GITHUB_APP_TEST_INSTALLATION_ID` | Numeric test installation ID |
| `GITHUB_APP_TEST_PRIVATE_KEY_FILE` | Path outside repository to test App RSA private key |
| `GITHUB_APP_TEST_REPOSITORIES` | JSON array of exactly two objects with `repository`, `repository_id`, `ref`, `expected_commit` and `sparse_paths` |

The dedicated App must have read access to repository contents. Each expected
commit is a full lowercase Git SHA for the named branch. Each sparse path list
selects at least one ordinary file or directory. A branch update during
acceptance requires a fresh operator-approved expected commit.

```shell
uv run --no-sync python -m pytest --noconftest -q tests/test_github_app_live.py
```

For a separate GitLab test project, `tests/test_gitlab_read_live.py` is the
existing opt-in metadata, ref and bounded pinned snapshot check.

## Manual GitHub App draft and impact acceptance

The separate `tests/test_github_app_draft_live.py` performs one actual
publication to a dedicated test repository. The Linux Docker workflow uses a
local scripted model endpoint, the normal isolated Edit tool, host Git
publication and the real GitHub App API. The test also requests the newly
published PR's pinned patch through the normal authenticated execution API.

Use the isolated App credentials above with Contents and Pull requests write
permission and set:

| Variable | Value |
| --- | --- |
| `GITHUB_APP_TEST_WRITES` | `isolated-draft-pr-only` |
| `GITHUB_APP_TEST_DRAFT_TARGET` | JSON object with `repository`, `repository_id`, `ref` and `expected_commit` |
| `GITHUB_APP_TEST_DRAFT_IMAGE` | Approved digest-pinned repository sandbox image |

The selected test branch must contain `platform-acceptance.txt` with the single
line `platform-acceptance-before`. The model fixture verifies the checked-out
commit and exact content before returning the Edit request. The new branch
changes that line to `platform-acceptance-after`. Run with a private JUnit
report to retain the draft number, URL, workflow ID and commit.

```shell
uv run --no-sync python -m pytest --noconftest -q --junitxml=draft-acceptance.xml tests/test_github_app_draft_live.py
```

The test leaves the created draft and branch available for subsequent
operator review. If publication stops mid-effect, inspect the dedicated
repository and local audit under the recorded workflow ID before retrying.

For the subsequent impact acceptance, configure signed GitHub App lifecycle and
review delivery to the isolated deployment according to
[channel ingress](channel-ingress.md) and [workflow impact](workflow-impact.md).
After recording the original publication in that deployment, an authorized
operator reviews and merges a dedicated acceptance PR, verifies the observed
merge and inline review metrics, then verifies an exact revert against the
recorded target branch. Capture the execution, audit, PR, merge and revert
identifiers. A separate isolated Slack binding and authenticated thread
provide the interactive-session acceptance. Send a verified reply and
`/done` to the selected thread while its workflow is waiting and verify the
same runtime session and following DAG step.

## Interrupted resource owners

Use this offline procedure only for ordinary SQLite installations under exclusive
operator control. Disable worker startup, schedulers and queue consumers first.
Exclude shared runs, cutover installations and externally managed source authority.
Use the existing approval or session recovery procedure for outstanding gates.
Keep a backup and retain the external incident record. A missing PID, timeout,
empty runtime map or missing sandbox path cannot prove cleanup.

From poc, inspect the exact resource owner without initializing the application.

    python -m storage.workflow_interruption DATABASE INSTALLATION EXECUTION

The output is an **unsigned proposal**. Its true fields are required assertions,
not observed facts. An independent monitor must match the installation, exact
execution, scoped tasks and snapshot against its own observations. Verify the old
owner cannot restart, all workers and descendants have exited, all containers,
network resources and sandbox directories are removed, and every publication,
connector write and in-flight model request has a known operational outcome.
Reconcile remote state against provider receipts. Never retry an ambiguous write.
A final invoice may remain unknown and its budget reservation remains intact.
If any evidence is missing, keep the lock and investigate.

The deployment monitor signs the exact UTF-8 bytes of Python
`json.dumps(statement, sort_keys=True, separators=(',', ':'), allow_nan=False)`
with Ed25519. Store the proposal object under `statement` and the hexadecimal
signature under `signature` in a JSON receipt. Only the trusted local operator
may select the installation and its pre-provisioned raw 32-byte public key.
Never use a key supplied by a workflow or receipt sender. The CLI is a privileged
database maintenance tool. It does not provide a monitor or manage trust roots.

    python -m storage.workflow_interruption DATABASE INSTALLATION EXECUTION --public-key PINNED_KEY --receipt RECEIPT

Within five minutes of issuance the command rechecks the current snapshot under
the SQLite writer lock. Future, changed, invalid and already consumed statements
cannot authorize retirement. RUNNING becomes FAILED and CANCELLING becomes
CANCELLED. Unfinished eligible tasks and steps follow the same outcome.
The transaction preserves completed work and billing records, saves the signed
receipt and signer fingerprint in audit_logs as workflow.interruption.retired,
then releases exactly one owner. Verify that audit entry before restarting
consumers. No step, PR, tool call or workflow is replayed. Review a new run
separately. The offline command remains independent of the optional automated recovery worker described below.

### Optional continuous interruption reconciliation

Enable only after provisioning a separate monitor with access to independent
process-tree, container, filesystem and remote-effect evidence. The platform's
workflow-enabled scheduler accepts a host-managed JSON configuration through
`PLATFORM_WORKFLOW_INTERRUPTION_MONITOR_CONFIG`. The file contains exactly
the following fields, with deployment-specific paths.

```json
{
  "installation": "installation-id",
  "server": "https://private-monitor.example.invalid",
  "ca_file": "/etc/platform/recovery/ca.pem",
  "cert_file": "/etc/platform/recovery/client-cert.pem",
  "key_file": "/etc/platform/recovery/client-key.pem",
  "public_key_file": "/etc/platform/recovery/monitor-ed25519.raw"
}
```

The public key is the raw 32-byte Ed25519 key of the independent monitor.
The scheduler polls four consumed resource claims per pass, rotates through
execution IDs every 60 seconds, and uses the application's current SQLite
source authority. It excludes cutover and shared workspace ownership and
retains ambiguous tool outcomes and unresolved workspace cleanup.

The private `POST /private/v1/workflow-interruption` ingress uses
`workflows.interruption_monitor.interruption_monitor_router` with a trusted
mutual-TLS peer resolver and `WorkflowInterruptionMonitor`. Supply a peer
authorization callback and independent observation lookup. The lookup must
verify the exact installation, organization, department, execution,
snapshot_sha256 and task IDs using its own evidence source. It returns those
scope fields, literal true values for owner_fenced, process_tree_stopped,
sandbox_removed and external_effects_reconciled, an integer observed_at UTC
timestamp and evidence_sha256 referencing the independent incident record.
Missing, stale or contradictory evidence must produce a denial. The monitor
does not derive these observations from the scheduler's affirmative proposal.

The v2 proposal contains a fresh 256-bit nonce. The monitor signs canonical
JSON of `{"statement": proposal, "evidence_sha256": digest}`. The controller
pin verifies the signature, exact nonce, installation, scope and current
snapshot under BEGIN IMMEDIATE. A stale response cannot release a resource.
The transaction keeps unresolved charges reserved, saves the signed receipt
and evidence digest to audit_logs and retires the interrupted execution with
no automatic replay. Shutdown aborts new settlement. Failure or inability
to verify the remote evidence leaves ownership intact for a later scan or
operator investigation.

The monitoring route is intentionally mounted only by the separately operated
private monitoring service. A real installation needs its independently
verified evidence source and private trust credentials before enabling the
scheduler. Tests exercise real SQLite, an actual stopped process, filesystem
cleanup and loopback mutual TLS. No production monitor has been configured
or activated.
