# AI-84 Publication from a verified GitHub workspace

The inactive host-side candidate builder takes an exact frozen tree descriptor
and makes an independent integrity-checked copy. It uses Git plumbing with a
private temporary index, hashing raw file bytes without clean filters or
ignore rules. It compares the complete Git tree listing to the staged paths,
modes and blob IDs, checks protected paths, change limits and supplied workflow
secret values, and verifies the resulting commit has the expected tree and
only the pinned base as parent. The builder creates local Git objects only.

The opt-in SQLite table `shared_workspace_publications` retains one intent per
execution. It binds tenant, generation, frozen digest, base commit/branch,
connector, repository, publish step, deterministic remote branch, candidate
commit/tree and changed-file count. It survives workspace release. A reserved
publication prevents new editor and verifier attempts for that execution.

| State | Required evidence |
| --- | --- |
| PREPARED | Exact local candidate registered for the live frozen revision |
| PUSH_IN_FLIGHT | Durable dispatch reservation before Git transport |
| PUSH_CONFIRMED | Remote branch observed at the intended commit |
| PR_IN_FLIGHT | Durable dispatch reservation before GitHub PR creation |
| PR_CONFIRMED | Valid exact repository PR number and canonical URL |

The host orchestrator holds the workspace lock while it checks the latest
passing receipts, builds the candidate, and reserves the intent. The selected
publisher agent is persisted with the intent for reconciliation. Each
mutation requires current and frozen clone and explicit publication authority
and commits its in-flight state first. The branch is create-only and named
`agent/shared/<sha256 of tenant and execution>`. The destination base ref
must point at the pinned commit before both mutations. A change between
precheck and PR creation leaves the result unresolved if the returned base
does not match.

The separate read-only reconciliation entry point uses the exact saved
repository, head branch and commit, target base branch/commit, and open
Draft PR evidence including the publication marker. PR lookup additionally
requires current and frozen `list_pull_requests` permission for the saved
publisher. An unknown or missing result leaves the in-flight state intact.
Verification can run after local checkout cleanup if the owning host,
unchanged scoped workflow revision, and current read authority remain
available. The adapter never reissues an in-flight push or PR creation.

Approval-required policy accepts only a declared independent barrier with
a current claimed quorum and matching pinned revision, destination and
verification receipts. The capability check still denies explicitly
forbidden writes. The default app supplies no shared controller. Pilot
evidence is pending. The schema installer, local Git, GitHub transactions
and tests were not run.

GitHub contracts [Git references](https://docs.github.com/en/rest/git/refs)
and [pull requests](https://docs.github.com/en/rest/pulls/pulls).
