# Workflow PR impact

The Workflows hub PR Impact tab shows production publications acknowledged in
the selected 24-hour, 7-day or 30-day interval. It reports observed merged,
open and closed statuses, unknown status, verified reverts, observed inline review comments,
and mean merge time in hours. The API returns merge time in seconds. It uses
the provider's PR creation and merge timestamps and excludes unobserved
durations from the mean.

The existing GitHub App channel ingress accepts HMAC-authenticated
`pull_request` opened, reopened and closed events and new inline
`pull_request_review_comment` events. The connector must have its existing
signed GitHub session settings, including the numeric installation and
repository mappings. Subscribe the App to both event types for this metric.
The receiver persists provider identity, timestamps and commit metadata.
Natural provider keys deduplicate retries and delayed events cannot undo
a proven merge. The metrics store excludes raw webhook bodies, review text
and sender identities. The existing session ingress may handle comment
messages independently.

Attribution uses either the completed repository publication audit or an
exact confirmed shared-workspace publication. It checks the current repository
mapping, PR number, exact branch and publication interval. At least one signed
observation must match the original published commit. The receiver can record
events before a local acknowledgement arrives. Metrics require a visible
production execution and currently accessible connector and exclude ambiguous
attribution. Missing observations stay unknown. Review counts reflect the
receipts observed by this deployment.

The read route is `GET /api/v1/workflows/metrics/impact?window=7d`.
Operational-history v4 explicitly blocks export for tenants with populated
impact receipts pending an impact migration inventory.

The isolated acceptance case uses the workflow publisher with a disposable Git
repository and a local provider. It verifies that a signed merge event updates
the metric and that the reconciliation API counts an exact Git revert once.
The Docker variant starts the saved write workflow through the execution API,
performs an actual sandboxed Edit through the Direct worker, and requires the
server to publish a draft receipt and release the workspace. Both variants
merge and revert the real Git commits before checking the scoped impact API.
[Both acceptance variants passed on commit `e8a5ce2`](https://github.com/yarinTag/ai-agents-platform/actions/runs/50259097715)
in the security and runtime reports, respectively.
Live GitHub delivery and reconciliation remain separate acceptance checks.

## Reconcile a publication

From confirmed PR evidence, operators can refresh missing observations.
`POST /api/v1/workflows/executions/{execution_id}/impact/reconcile` takes an
`evidence_id` and offers either `revert_candidate_sha` or `discover_revert: true`.
Per-step publication uses
its tool audit ID. Shared publication uses its execution ID. Personal operator
access, current and frozen repository policy, and the active GitHub App
mapping are checked again during reads and before settlement. The status and
up to three pages of inline comments are read by fixed GitHub paths. The PR
must remain stable during the read. Incomplete comments are reported as partial.

A candidate revert is counted only when the candidate belongs to the current
target branch, the original merge precedes its first parent, and the
first-parent tree delta exactly reverses the original merge by path, mode and
object ID. The verifier rejects truncated or over-budget comparisons. A proof
preserves the original historical merge and adds one verified-revert count.
The optional search reads up to 100 commits from the pinned target tip and
verifies up to three candidates. Exact standard Git revert trailers take
priority, and recent commits can qualify with custom messages. A trailer
only orders candidates. The tree and ancestry checks still decide the
result. The endpoint signals partial searches or a changing target tip.

## Scheduled reconciliation

When the scheduler and workflow capabilities are enabled, a separate local
worker examines one due publication per minute from the last 30 days.
It needs a connected GitHub App mapping and the execution's stored personal
initiator. Current role, department, connector, repository and both policy
layers are rechecked before each request. If only PR read access is available,
the worker refreshes status and comments. Repository history access also
enables the bounded revert search. Service executions without a personal
initiator continue to receive signed webhook observations.

Each publication has a five-minute SQLite lease. A successful scan and its
next check time commit with the observations and any verified revert. The
next interval is six hours on success and one hour on provider or access
failure. An interrupted worker leaves the claim recoverable after expiry.
An obsolete claim cannot commit metrics. Polling uses the existing scheduler
lifecycle and is independent of RabbitMQ dispatch.

[GitHub webhook events](https://docs.github.com/en/webhooks/webhook-events-and-payloads)
[GitHub commit comparisons](https://docs.github.com/en/rest/commits/commits)
[Git tree objects](https://docs.github.com/en/rest/git/trees)
