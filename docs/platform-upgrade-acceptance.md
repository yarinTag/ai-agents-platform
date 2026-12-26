# Platform upgrade acceptance

This record maps the original P0–P3 implementation plan to the shipped
contracts and evidence. A passing isolated provider fixture establishes the
platform's behavior in that fixture. Paid provider, external channel and
installation acceptance have their own evidence requirements.

## P0 Streaming and runtime diagnostics

| Requirement | Implemented contract | Isolated evidence | Remaining acceptance |
| --- | --- | --- | --- |
| Anthropic text, thinking and tool streaming | Direct SSE assembly, private transcript continuation, summarized adaptive thinking and explicit legacy thinking budgets | Anthropic stream contracts and real Direct worker/SQLite/FastAPI socket acceptance | Dedicated Anthropic model project |
| OpenAI-compatible streaming | Chat Completions SSE, tool arguments, complete usage and interrupted-charge handling | Chat Completions stream and real Direct worker replay cases | Dedicated OpenAI Chat Completions model project |
| Claude Hosted stream | Private SDK worker, redacted thinking summaries, streaming broker and settled usage | Pinned SDK/native CLI container and broker cases | Dedicated provider and installed broker |
| Live trace and diffs | Paired tool observations, bounded redacted tool output, edit patches, source-specific observed reasoning duration | Direct file Read/Edit, UTF-8 paging, task replay and live Chromium cases | Paid model trace |
| Reconnect and scope | Task-bound cursor replay, global metadata stream, workflow activity snapshots, current-scope checks | Access, task replay, global activity and Chromium refresh/disconnect cases | Installed multi-instance event delivery |
| Workflow Logs and Mini-Chat | Shared Markdown, explicitly labeled syntax colors, tool cards, graph, scoped chat/task readers | Dashboard unit tests, built Chromium Workflow Logs and Mini-Chat scope-switch acceptance | Customer deployment usability |

See [runtime contracts](../poc/runtime/AGENTS.md) and
[REST API contracts](../poc/backend/api/AGENTS.md).

## P1 Runtime controls

| Requirement | Implemented contract | Isolated evidence | Remaining acceptance |
| --- | --- | --- | --- |
| MCP bridge | Exact deployment/connector recipe, stdio and TLS MCP, current department policy, private Hosted proxy | Direct worker, real local MCP transports and Hosted broker cases | Installed connector profiles |
| Cron | Revision/principal-bound UTC occurrence, durable reservation and confirmed RabbitMQ dispatch | Real RabbitMQ schedule acceptance, duplicate publication and lost unacknowledged delivery recovery | Customer scheduling topology |
| Cancel and rerun | Atomic queued cancel, active Direct stop, cleanup fence, same-input rerun | API race cases, actual worker termination, Chromium history controls | Installed worker failure reconciliation |
| Step retry and optional failure | Direct first-request rate-limit and confirmed script-exit retries, same pinned source/image, bounded backoff | Direct failure cases and actual Docker pinned-script retry tests | Customer workloads |
| Direct API department budget | Per-HTTP-attempt reservation on the shared durable ledger, current task/workflow lineage and conservative usage settlement | Real SQLite and loopback HTTP cases for concurrency, insufficient funds, unknown usage, overrun, retry, cancellation and v5 preview; required CI pending | Dedicated paid model and verified server rates |
| Windows resume | Cross-platform file lease and immutable task/conversation continuation | Windows Direct resume job and local Windows session tests | Dedicated provider chat |

See [workflow contracts](../poc/workflows/AGENTS.md) and
[scheduler contracts](../poc/backend/scheduler/AGENTS.md).

## P2 Orchestration, Git and isolation

| Requirement | Implemented contract | Isolated evidence | Remaining acceptance |
| --- | --- | --- | --- |
| Conditional DAG | Validated expressions, persisted skip decisions and approval continuation | Core DAG and approval-resume cases | Customer workflows |
| Deterministic scripts | Saved Bash/Python, read-only repository sandbox, bounded JSON result | Actual Docker script, cancellation and retry acceptance | Customer script sets |
| Resource locks and debounce | Department-scoped durable owner and queued successor, atomic manual/Cron/channel claim, fenced pre-dispatch recovery and confirmed terminal release, persisted cleanup boundary and exact task observations, fixed debounce, current input | Real RabbitMQ coalescing, approval-held owner, SQLite transaction/restart recovery and actual Direct worker exit/callback cases | Independent deployment evidence for interrupted owners |
| Maker-checker and delegation settlement | Reviewer completes within the step deadline and budget; child insertion, parent wait and eligible continuation are atomic | Real loopback reviewer and dependent step, two competing SQLite child reservations | Customer multi-agent workflows and live recovery drills |
| Interactive sessions | Signed Slack or GitHub replies, exact private task, approval/current-policy gates and `/done` | Signed local provider responses resume actual Direct worker and DAG | Dedicated Slack and GitHub App callback environment |
| GitHub App and PAT | Host-managed scoped tokens, exact approved repositories and audit evidence | RSA and token scope fixture, parallel checkout against local Git repositories | Dedicated installation and repositories |
| GitLab | Explicit project, pinned ref/tree/blob transport and bounded snapshot | Real local TLS and snapshot integrity cases | Dedicated GitLab project |
| Multi-repo shallow/sparse/submodules | Parallel independently authorized sources, declared gitlinks, independent private checkouts | Git materialization, exact checkout receipts and Docker script consumers | Real isolated repositories |
| Dependency cache | Encrypted lockfile-scoped archives, private executable tmpfs, bounded prefetch | Docker Python, small npm, dashboard npm and native better-sqlite3 | Customer dependency benchmark |
| Branch picker and PR diff | Current-authority branch filtering, individual/shared branch persistence, recorded revision diff | Chromium English/Hebrew branch editing, colored diff, changed-revision and current-access denial | Real isolated GitHub App |
| Hosted session continuation | Personal and workflow opt-in private encrypted native checkpoint | Actual pinned SDK/native CLI resume with tool access restrictions | Real model project and installed checkpoint custody |
| Kubernetes Runner | Immutable machine profiles, signed delivery, Ready/Running/Stopped/Released, VM and network boundary | Real Kata/QEMU/KVM, dual-stack Cilium and PostgreSQL for Standard/Large/X-Large | Independent installation monitor, partition/fencing, production credential and database authority |

Cache performance is workload-dependent. The native compilation workload
reduced median repeated workflow time by 97.16%. The measured dashboard,
small npm and Python workloads remained below the original 70–90% target.
The exact measurements and the selected archive settings are in
[repository workspaces](repo-workspaces.md).

See [Claude Hosted](claude-hosted.md), [repository workspaces](repo-workspaces.md)
and [Runner delivery status](architecture/ai-50-delivery-status.md).

## P3 Continuous Intelligence

| Requirement | Implemented contract | Isolated evidence | Remaining acceptance |
| --- | --- | --- | --- |
| PR Impact | Server-owned publication receipts, signed lifecycle/review observations, exact revert evidence and reconciliation | Actual Docker Direct publication with local Git merge/revert and provider lifecycle fixture | Real GitHub draft PR, review, merge and revert |
| Online evaluation | Tool-free judge, exact execution revision, stored rubric/judge identity, deterministic sampling and budget | Real task-backed workflows in two revisions, local provider grading, repeat-safe Chromium comparison | Paid judge and agreed rubric quality |

See [workflow impact](workflow-impact.md) and
[online evaluation](workflow-online-evaluation.md).

## Verified baseline and installation gates

The required CI at `b793297` succeeded, including all three built-dashboard
Chromium scenarios, Windows Direct resume, real RabbitMQ, Docker runtime,
native cache, and PostgreSQL contracts.
[Required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50419135356)

The subsequent `23d3e99` required CI succeeded on its second attempt. The first
native cache job failed during the Docker daemon readiness probe, before the
benchmark ran. The native cache and aggregate required gate passed on rerun.
[Required CI rerun](https://github.com/yarinTag/ai-agents-platform/actions/runs/50420257556)

The isolated Runner acceptance at `7e5a354` verified the signed lifecycle
through Released on the three profiles.
[Runner acceptance](https://github.com/yarinTag/ai-agents-platform/actions/runs/50184022387)

Manual provider cases are available for Direct Anthropic/OpenAI, GitHub App
reads and draft publication, and GitLab snapshot reads. They require the exact dedicated connection
scope and, for model calls, a budget.
[Manual acceptance](operations-runbook.md#manual-direct-provider-acceptance)
The paid evaluation acceptance separately exercises two saved revisions and
two real judge calls under a single explicit budget.

Commit `fea56a7` passed the required CI, all four Chromium cases and the
three Kata lifecycle profiles with authenticated monitor transport interruption
and recovery at each signed settlement gate.
[Required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50423898087)
and [Kata lifecycle JUnit](https://github.com/yarinTag/ai-agents-platform/actions/runs/50423898156).

The source freeze and PostgreSQL STAGED/ABORTED contracts have isolated passing
database evidence. Commit `5db3370` passed the local SQLite application cutover
fence and encrypted PostgreSQL backup/restore cases (11 SQLite, 7 PostgreSQL
decisions and one backup case, zero skips).
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50422354480).

Production still requires
complete governed PostgreSQL service ports, external durable backend selection,
the current point-of-effect authority gate, independent installation
credentials/monitoring and reviewed restore epochs.
The opt-in external gate binds each retained SQLite source connection to
its current target abort and physical local thaw. The PostgreSQL shard at
`fa6b630` passed all 375 tests including 12 SQLite and 8 PostgreSQL cutover
cases, with zero skips and failures. The configured source case verifies the
external decision, local thaw, shared lock and missing-source refusal. The
Kata and Cilium jobs also passed. The native npm job in that CI run failed
during a public package TLS handshake before the benchmark began.
[PostgreSQL and runtime CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50469122046).
The next required CI at `d13493b` passed, including all 375 PostgreSQL-shard
tests, 307 runtime cases and the native npm case (zero skips in these shards).
Both real repository script variants, the external source credential-loss
case and the three-profile Kata and Cilium checks passed.
[Required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50469902965),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/50469902812),
[Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/50469902884).

Commit `b63830f` also passed required CI, RabbitMQ, PostgreSQL, Kata and Cilium.
That revision covers atomic manual/Cron/channel resource acquisition and the
configured retained-source facade's successful application initialization and
subsequent denial after a new cutover is staged.
[CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50470762027).

Commit `8b7bf8a` passed required CI, including the real RabbitMQ case where
the consumer disconnected after claiming the execution and before consuming
dispatch authority. Only the unconsumed owner expired, and its successor ran.
[CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50471659737).

The separate `workflow-history` v5 profile adds the 15 P0–P3 workflow tables
to the 62-table operational inventory and introduces the matching version-2
source freeze, exact stage/abort and external authority. The PostgreSQL shard
at `1062604` passed all 386 tests, including eleven new v5 cases, with zero
failures and skips. The subsequent v5 archive reader at `4f00a50` passed
required CI, including 387 PostgreSQL cases with zero failures or skips.
The new reader case verifies current scope, member revocation, exact output
pages and redaction, and denial for missing or changed recovery holds.
[PostgreSQL CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50476384789).
[Reader CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50477164449).
[Workflow history contract](architecture/ai-52-workflow-history-migration.md).
[Source authority](architecture/ai-52-source-freeze-cutover.md),
[recovery](disaster-recovery.md).

The subsequent required CI at `ec60e5f` succeeded, including the v5 native
encrypted PostgreSQL restore and current-authorized history and budget projection.
[Required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50478039816).

The Direct budget continuation passed 81 local regression cases, including
both signed interactive workflow continuations, evaluation and relevance.
One Windows symlink case lacked the required local privilege and the native
Unix socket case was deselected. The Windows MCP stdio success case also
failed on a clean `ec60e5f` baseline; the Linux CI path provides its required
coverage. A subsequent nine-case local Direct and v5 source preview run
passed after adopting the nonempty standalone reservation identity. The
active worker cancellation case separately verified the retained hold.

Required CI for `eb7e338` succeeded, including the runtime, PostgreSQL and
dashboard gates for the Direct budget ledger.
[Required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50482550563).
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/50482550533)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/50482550542)
also succeeded.

The terminal resource and task-coordination continuation passed 111 local
regression cases in a disposable source snapshot. A subsequent 29-case run
on the final source passed with zero failures, including stale and forged
cleanup receipt rejection, malformed/unreleased workspace fences, actual
worker exit codes, completion callback gating, concurrent child admission,
and a reviewer followed by a dependent model step with exact budget charges.

CI at `c65f0c1` identified two Playground cases in which a synchronous local
startup rejection was classified as unresolved cancellation. The subsequent
fix distinguishes a fresh launch with confirmed absence of runtime ownership
from one with a possibly active owner. All 26 local Playground, cleanup,
Direct trace, cancellation and interactive continuation cases passed.
[Initial CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50510033591).

The original implementation plan and the accepted continuation remain open
until the required live provider and installation evidence has been obtained
and the final reviewed PR includes the completed scope.

The Playground correction at 6e9648a passed [required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50510884769),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/50510884746)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/50510884745).
Subsequent offline [interruption retirement](operations-runbook.md#interrupted-resource-owners)
requires independent signed evidence. A deployment monitor and live incident
exercise remain separate from local SQLite crash tests.


The review regression correction at 08c6098 passed [required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/51177555998),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/51177556424)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/51177556013).
The additional network and Namespace retirement gate at 2ec660a passed
[required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/51251328121),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/51251328168)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/51251328235).
The Pod deadline and controller ownership changes at 5bf968d passed
[Kubernetes and required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/51252677408),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/51252677356)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/51252677334).
The first Chromium attempt timed out waiting for a highlighted Python token.
A targeted rerun of the same commit passed.

The optional workflow interruption monitor now supports automated reconciliation
of consumed ordinary SQLite resource owners. Local verification includes 43
workflow interruption, scheduler impact and sandbox profile cases with real
SQLite, loopback mTLS, a stopped subprocess and filesystem cleanup. A live
independent evidence source and installation configuration remain necessary.

A paired Windows microbenchmark of 100 activity authorization decisions on
an isolated real SQLite database compared the previous EventScope source
against the revised source using the same administrator, task and event. Three
alternating samples had median times of 5.393 s and 2.975 s respectively, a
44.84% reduction in authorization time. The scope is a single event; the test
revokes the selected department between events and confirms immediate denial.
This measures the resource authorization path independently of SSE transport
and browser rendering.


The activity authorization optimization at f6ba06b passed
[required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/51257418242),
[Kata](https://github.com/yarinTag/ai-agents-platform/actions/runs/51257418174)
and [Cilium](https://github.com/yarinTag/ai-agents-platform/actions/runs/51257418183).
The repository script authorization continuation passed 90 local isolated
regression cases, with one POSIX-only descriptor-relative lockfile test
skipped on Windows. A paired SQLite microbenchmark of three alternating
five-check samples measured median 818.63 ms versus 25.55 ms (96.88%
reduction in authorization time). The Docker warm-run trial measures the
end-to-end impact independently.
