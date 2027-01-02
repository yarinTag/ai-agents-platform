# AI-63 draft recovery

For ordinary write workspaces the host creates a commit with the exact workspace
parent. The manifest retains the connector, repository, base branch and SHA, head,
task, domain, epoch, execution, step, byte count and SHA-256 of the exact
binary-capable Git patch. Older inventory-only records have no downloadable patch.
Publication does not grant artifact read access. Existing capability and approval
rules still apply. A rule requiring separate approval cannot be satisfied by this
automatic path.

SQLite workspace_effects reserves a unique execution and step before sending.
The operation ID hashes the canonical manifest. A new-branch push with an empty
lease combines branch creation and push. Each dispatch rechecks current grants
and commits UNKNOWN before the network call. A stopped workflow, stale epoch or
expired lease blocks the next dispatch. A reply can still settle the original
effect. Confirm a draft only on an exact open, draft, number, URL, repository,
branch and SHA match at both ends. Never infer success from an HTTP status alone.

GET /api/v1/workflows/executions/{execution_id} exposes publication.operation_id,
branch_creation, push and draft on the corresponding step. UNKNOWN can mean a
dispatch or reply was lost. A personal manager can call
POST /api/v1/workflows/executions/{execution_id}/steps/{step_id}/publication/reconcile
after the run ends. The server checks original and current policy and reads the
exact remote head. An unknown draft also needs a unique matching PR. Divergence
or uncertainty returns 409. PUSH_CONFIRMED does not create a PR. DRAFT_CONFIRMED
does not rerun the step or rewrite historical task and audit outcomes. Review
the original failure and preserve evidence before any new execution.

PUBLISHED_PROMOTION_BLOCKED retains a confirmed draft and the old domain head.
Review the conflicting version before further work. No automatic retry or merge.
New operations store a base64 payload in workspace_patches in the same SQLite
transaction as the UNKNOWN push. The host renders at most 4 MiB from the pinned
parent and commit without external diff drivers, text conversions or newline
normalization. A missing or altered payload prevents draft dispatch. Include
this private table in protected backups. It contains source code, including
deleted lines. Never include the payload in ordinary logs or support exports.

GET /api/v1/workflows/executions/{execution_id}/steps/{step_id}/publication/patch
requires a stopped execution, personal manager scope and current and frozen
repository read authorization. It returns a no-store attachment with X-Patch-SHA256
and audits the digest and size. A patch does not prove a push or a draft succeeded.
The v5 archive checks every digest and rejects missing or orphaned payloads.
Its existing 32 MiB aggregate inventory limit covers the encoded data.

## GitLab draft workspaces

Set both PLATFORM_WORKFLOW_GITLAB_CHECKOUTS=1 and PLATFORM_GITLAB_DRAFTS=1.
Select provider gitlab, mode write, an exact project path, connector_id and
branch ref on the agent workspace. Grant clone_repository and open_pull_request
explicitly. The existing checkout profile supplies the read credential and
pinned HTTPS server, CA and numeric project. Use a dedicated project with
CI disabled. The host verifies this project setting before checkout and push.

PLATFORM_GITLAB_DRAFT_PROFILES is a host-only JSON object keyed by organization
ID, connector ID and decimal project ID. Each entry contains exactly binding,
token and ci_disabled. Use the lowercase SHA-256 of the compact ASCII-escaped
JSON array [server,ca_pem,project_id,repository] from the normalized checkout
target as binding. Use a distinct, project-scoped writer token and boolean
true for ci_disabled. Never expose either profile to the worker.

The host checks the exact branch before and after a shallow fetch. Links and
submodules are rejected in this path. Changes to .gitlab-ci.yml are blocked
including renames. The host verifies the newly pushed head and unchanged base
before requesting a draft. It reads back the canonical MR URL, project IDs,
open draft state and head, start and base SHAs. Missing diff refs leave the
draft UNKNOWN. Reconciliation uses only reads and requires a unique match.
Required outcomes verify the confirmed journal, URL, revision pair and patch
for the same execution, step and task. No merge or automatic resend is enabled.

Disposable Git and SQLite tests cover policy boundaries and journal transitions.
The PostgreSQL activation test checks archived patch bytes and project identity.
Dedicated Git service qualification and active PostgreSQL publication remain open.
