# Workflow operations and incident recovery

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

Run `poc/tests/test_direct_provider_live.py` only with an isolated Anthropic or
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
uv run --no-sync python -m pytest --noconftest -q poc/tests/test_direct_provider_live.py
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

## Manual GitHub App read acceptance

The Linux-only `poc/tests/test_github_app_live.py` verifies authorized branch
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
uv run --no-sync python -m pytest --noconftest -q poc/tests/test_github_app_live.py
```

For a separate GitLab test project, `poc/tests/test_gitlab_read_live.py` is the
existing opt-in metadata, ref and bounded pinned snapshot check.
