# AI-50 delivery status

This record tracks the Enterprise Self-Hosted epic and the historical
2026-11-27 source baseline through its dependent tickets.

## Isolated Runner acceptance — 2026-12-17

The approved disposable CI path now exercises the actual Runner lifecycle
from Preparing through Released on pinned Kata/QEMU/KVM, dual-stack Cilium,
and real PostgreSQL with an RLS-constrained role. The completed cases use
three independently fingerprinted test profiles:

| Profile | Container CPU and memory | Live Pod cgroup, including overhead |
| --- | --- | --- |
| Standard | 500m, 512 MiB | 600m, 576 MiB |
| Large | 1000m, 1024 MiB | 1100m, 1088 MiB |
| X-Large | 2000m, 2048 MiB | 2100m, 2112 MiB |

The named disposable cluster verifies the VM identity and private deny-all
boundary, current quota and CRI limits, ordered resource UID receipts,
authenticated encrypted input delivery, actual guest consumption, signed
Running and Stop, removal of QEMU, CRI, Cilium endpoint, scratch, guards
and capsule, workload certificate revocation, and a signed Released
decision that survives recovery rotation. The independent monitor uses
a distinct mutual-TLS channel and settlement key. Evidence comes from
[Kata acceptance](https://github.com/yarinTag/ai-agents-platform/actions/runs/50184022387)
and the same-commit
[required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50184022314),
commit `7e5a354`.

The installation-specific gates remain open for a deployed Runner:
production ingress and workload attestation, admission/fencing under
partition and recovery, independently operated monitoring, production
credential issuance/revocation and policy integration, the unified database
authority/cutover, backup and restore, provider/model and customer acceptance.
The CI relay and certificate authority are disposable fixture infrastructure.
See [the lifecycle contract](ai-56-runner-lifecycle.md) for the tested scope.
Production activation requires separate approval and installation evidence.

The local SQLite application authority check now rejects new connections and
schema startup on a frozen cutover source. A process that has observed cutover
authority refuses missing or replaced source files without compatible control;
verified thaw requires the same physical source receipt. A durable external
startup decision and complete PostgreSQL production repository ports remain
necessary. The isolated PostgreSQL suite at `5db3370` passed a native
encrypted staged-schema backup/restore exercise with separate credential and
backup keys, 11 SQLite cutover cases and 7 PostgreSQL cutover cases.
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50422354480)
[Source authority contract](ai-52-source-freeze-cutover.md) and
[recovery acceptance](../disaster-recovery.md#isolated-postgresql-backup-acceptance).

The Kata lifecycle acceptance also exercises authenticated monitor transport
interruption at the Running, termination and Released settlement gates. The
attempt revision and owned protection resources remain fenced until a verified
reply is received. Installation-specific network partition and multi-node
authority recovery remain deployment acceptance requirements.

All three Kata profile cases passed at `fea56a7`, including the authenticated
monitor interruptions at each settlement gate. JUnit reports zero skipped
or failed cases.
[Kata lifecycle acceptance](https://github.com/yarinTag/ai-agents-platform/actions/runs/50423898156)
and [required CI](https://github.com/yarinTag/ai-agents-platform/actions/runs/50423898087).

## Historical inactive AI-56 HTTPS transport source checkpoints

The explicit lifecycle monitor now obtains engine-start, termination and
release proofs over challenge-bound mutual TLS and feeds them through the
current settlement gates. Independent collector deployment and partition
acceptance remain open. [Monitor contract](ai-56-runner-lifecycle.md#private-lifecycle-monitor)

Guard deletion after Start now requires independent termination evidence and
observed Job absence. The opt-in release path adds current cleanup receipts,
signed infrastructure-removal evidence, and authenticated cluster absence
observations. Installation evidence collection and live acceptance remain open.
[Release contract](ai-56-runner-lifecycle.md#verified-termination-and-release)

The opt-in Start coordinator dispatches one Job and preserves its validated UID
for bootstrap. A separate path validates a signed engine-start observation and
live container ownership before recording Running. The private engine monitor
and real isolated-cluster acceptance remain open.
[Start contract](ai-56-runner-lifecycle.md#starting-the-job-and-recording-running)

The explicit Runner can now settle pre-Job Ready with a durable receipt after
matching approved installation evidence, live prerequisite observations and
authenticated recipient read-back. Start intent and Job dispatch recheck
fresh evidence and current input authorization.
[Ready contract](ai-56-runner-lifecycle.md#verified-preparation-and-ready)

The Runner now resolves three exact operator-configured machine sizes and has
a read-only comparison of the RuntimeClass, guard resources, network policy
inventory and quota for Preparing attempts. Local comparison and SQLite
Runner checks passed. Real isolated-cluster acceptance remains open.
[Observation contract](ai-56-runner-lifecycle.md#observing-preparation)

The inactive explicit PostgresClusterProvisioner now composes ordered next-resource
selection, current/durable dispatch authority, concrete TLS and atomic result
settlement. It checks successful effect provenance before resuming, creates at
most one prerequisite, never Job/Ready, and retains uncertainty on receipt failure.
Real database/TLS negative source cases were added but not run. No startup or
workflow wiring, retries, deployment, database operations or cluster calls.

Explicit create failure settlement now atomically records FAILED/UNKNOWN,
retains ambiguous late UIDs and revokes/fences the attempt without clearing its
operation token. Even a definitely unsent HTTP request cannot reset a previously
committed intent. Added isolated PostgreSQL source cases including revocation
trigger rollback; not run. Automatic controller/reconciliation and cleanup gates
remain open; no runtime/database/cluster operations were performed.

An explicit inactive success-result path now atomically saves create UID and
SUCCEEDED effect/history under original authority checks. Late results preserve
revocation/UNKNOWN operation fences; no lifecycle transition or automatic
controller. Source PostgreSQL cases cover rollback through a real SQL trigger,
ordered prerequisites, immutable receipts and recovery. They were not executed.

The subsequent inactive PostgresClusterCreateAuthority callback reuses the effect
journal to commit IN_FLIGHT before HTTP create permission, after locked current
ownership/operation/policy, ordered resource and namespace UID checks. Concurrent
or unresolved dispatches deny. No schema addition, active connection, controller,
receipt settlement or lifecycle success. Real PostgreSQL source cases were added
to required CI selection but not run; post-commit server fencing remains open.

Subsequent source review tightened mutation errors: timeout/throttle and unknown
or malformed 4xx reasons are UNKNOWN, not definite rejection. Recognized exact
status/reason pairs alone yield REJECTED. Added error-only real TLS POST/DELETE
source cases for single dispatch and authorization denial; none executed.

The [transport extension](ai-56-kubernetes-transport.md) implements fixed-plan
explicit-CA Kubernetes GET/create/UID-preconditioned foreground delete, fresh
host callbacks, bounded decoding, late UID retention and deletion acknowledgements
that never prove process termination. It is not connected to startup, workflows
or the durable journal. Namespace ABA, current authority/epoch and absolute
deadline need server-side enforcement before activation. Readiness/input staging,
per-effect recovery and partition-safe termination/cleanup remain open.
Pure protocol and real loopback HTTPS negative cases were added to CI selection;
manual isolated-cluster cases are separate. None were executed. No cluster
requests, tests/imports/build/typecheck or other runtime verification occurred.

## Historical authority and infrastructure baseline — 2026-11-27

The user authorized continued implementation and source review, explicitly
declining isolated tests/build/typecheck/runtime verification on 2026-11-27.
Do not infer authorization from historic CI/local evidence. No active DB,
workflow/grant/credential, deployment, model or external connector was changed.

Read-only local inventory: kubectl exists but `kubectl config get-contexts`
contains no contexts. No helm/kind/minikube/k3d was found on PATH. Docker's selected
context is desktop-linux; read-only container inventory is empty. Cached images
include PostgreSQL/RabbitMQ and unrelated applications, not a demonstrated
Kata/Cilium/GitLab/inference stack. No known pilot connection configuration was
identified. This is evidence about local configuration only, not proof that no
remote/customer infrastructure exists. The existing enterprise Compose file is
not the approved VM-isolated pilot profile and was not started or modified.

## Latest implementation

AI-52/55 policy-port continuation: same-cursor PostgreSQL current-policy capture
now plugs into the shared store without SQL emulation, preserving existing policy
algebra. Tenant/parent-row/policy locks, strict JSON and DB UTC timestamps apply.
No runtime evaluator/admission or GitLab grant is activated. Current registry
still lacks implemented GitLab capability, and policy scope must lock before
Runner rows. Real PostgreSQL source cases/CI selection were added, not executed.

AI-62 private source-copy continuation: new fd-anchored files, current authority,
exact inventory/content/inode verification and owned-copy cleanup are implemented
as inactive source. File modes do not prove read-only mounts or OS isolation;
no Job/backend/engine wiring or lifecycle success. Real private-file/PostgreSQL
source cases were configured, not executed. [Contract](ai-62-source-copy.md).

AI-62 pinned opaque snapshot continuation: the inactive reader now acquires a
complete bounded tree at a resolved commit and checks exact raw Git blob bytes.
Unsafe paths/aliases, symlinks/submodules/LFS and partial/capped responses reject.
Encoded source bytes avoid plan-hash cycles. No filesystem/cache/mount, broker
integration or Job activation. Pure/real-TLS-negative source cases were added;
none run. [Contract](ai-62-gitlab-snapshot.md).

AI-62 adds an inactive exact-project GitLab metadata/ref reader with explicit
origin/CA, fresh host PRIVATE-TOKEN, repeated current authority and full pinned
commit identity. Existing GitHub checkout/cache paths are not extended. Pure and
real TLS error source cases enter runtime CI; manual real GitLab reads remain
separately opt-in. No tests/calls ran. Checkout, clean copies, mount enforcement,
production validators/broker and input integration remain gates.
[Contract](ai-62-gitlab-read.md).

AI-57/58/65 input assembly now canonically encodes opaque source/base bytes,
verifies plan.input_sha256 and exact bound parent/source inventory, and rechecks
current source/lineage/quarantine and ownership. No path/system role/config/home
restore or Job mount/upload is provided. Planning capture, GitLab checkout,
delivery fencing and Ready remain gates. [Contract](ai-57-input-assembly.md).
Source pure/PostgreSQL/file cases and CI selection were added, not executed.

AI-57/58 exact-base continuation: PostgresArtifacts.read_base now reads only the
immutable plan's promoted base, requires pre-bound parent lineage and current
transactional authority, and checks retention/quarantine before/after blob I/O.
Base0 inherits nothing and missing bases never fall back to latest head.
read_current remains inspection; no input restore/staging/Ready or runtime wiring.
Real PostgreSQL/file source cases were added to required CI but not run.

Source freeze/cutover continuation: strict source receipts, explicit SQLite
single-organization-admin DML freeze, same-connection final snapshot validation,
physical-file/guard integrity and durable PostgreSQL STAGED/ABORTED decisions
were added as source. Thaw requires matching target ABORTED/current personal admin;
failed target verification has an explicit abort path. No ACTIVE state/backend
selection/hold release is implemented. Contract and critical file/process/restore
limits: [source freeze/cutover](ai-52-source-freeze-cutover.md). No source file was
opened/frozen, target initialized, CLI/test/build/import/runtime run. All cases
are unexecuted source and CI configuration only. Production ports, primary startup
fencing, backup/key recovery and real runtime acceptance remain open.

Current-authority continuation: postgres_identity/postgres_policy_view now supply
same-cursor personal status/role/membership and resource reads, reusing existing
governance.validation for authorized v1 configuration operations. Archive authority
callbacks recheck current task/workflow/connector/department scope and restrict raw
frozen-context inspection to admins. Workflow organization-first locking matches
policy writes; GitHub inherited-grant mapping is shared with SQLite unchanged.
Contract/remaining gates: [current authority](ai-52-current-postgres-authority.md).
This closes the generic-callback gap for configuration and archive metadata only;
live capability/frozen ceilings, artifact-source authority, governed authority
writers, unified production backend and cutover remain. Added PostgreSQL source
cases/CI selection were not run; no application/DB/runtime actions occurred.
The v4 PostgresAuthorizedHistory entry wrapper selects each validator internally,
including the admin-only frozen-context path, rather than accepting a caller's
choice of callback. Source-only cases cover that boundary as well.

Further continuation: a separate `operational-history` v4 source profile now
composes 62 tables, adding channel/identity/invitation/budget/authoring/session/
schedule/memory/collaboration and provably scoped event/audit records. New sticky
operational holds join task/execution holds; unknown reservations are preserved,
not refunded. Metadata-only current-validator views omit token/text/session data.
Contracts/exclusions: [operational migration](ai-52-operational-migration.md).
Unknown source tables reject rather than disappear; standalone SQLite Runner
ownership and unattributed/global state remain explicit reconciliation gates.
Source tests/CI selection were added but not run. No source database was opened,
CLI invoked, migration applied or service started. Next implementation work is
the production current-policy/repository/cutover path and broker/Runner gates;
the staging inventory must not become a second live authorization authority.

Continuation: AI-52/55 now also has a source-only `agent-history` v3 migration
profile with 37 tables, explicit agent/resource/task ownership closure, preserved
tool-call evidence and both task/execution replay holds. It reuses the existing
snapshot/import engine and does not activate an archive as live policy. Contracts:
[agent/task migration](ai-52-agent-task-migration.md). Added source tests are selected
for PostgreSQL CI but not run. The source inventory prerequisite is implemented;
production policy adapters, remaining operational data, cutover and acceptance
still remain. No source database was opened and no migration/CLI executed.

Extended the existing uncommitted artifact foundation rather than replacing it:

- `poc/storage/artifact_access.py`: trusted immutable input receipt, explicit
  audience intersection, transitive source inheritance/current checks and sticky
  quarantine. Parent presence/integrity/retention remains a live dependency.
- `artifact_postgres.py`: commit/promote/read integration, creator-private legacy
  defaults, validator-omission denial and rechecks after I/O/head-lock waits.
- `artifact_postgres_schema.sql`: explicit additive FORCE-RLS input/quarantine
  tables; no startup migration.
- `poc/tests/test_artifact_access.py`: real PostgreSQL/file test source, not run.
  Required CI selection was extended but not executed/published here.

Exact contracts/limitations: [AI-58/65](ai-58-artifact-access.md).
Source review and `git diff --check` only; changed owned source files stay below
500 physical lines. Prior 55-test artifact evidence predates these changes.
The workspace already contained extensive unrelated/uncommitted work; it was
preserved. No commit, PR, Trello message or card-status change was made.

## Remaining delivery order

The workflow-history v5 archive and version-2 freeze expand the reviewed
source inventory to 77 tables and preserve new Workflow capability evidence
with sticky replay holds. The exact target profile and matching abort receipt
are required for configured source access. See
[workflow history migration](ai-52-workflow-history-migration.md).
Production backend ports, shared workspace/Runner recovery, point-of-effect
authority and live activation remain open.

The optional application source authority gate queries the existing PostgreSQL
ABORTED cutover receipt and holds a shared target advisory lock during each
retained SQLite connection. The gate rejects fresh-process missing-source
recreation, differing local thaw and a new STAGED decision. It requires the
explicit deployment configuration described in [source cutover](ai-52-source-freeze-cutover.md#explicit-external-source-authority).
Full backend selection, point-of-effect fencing and recovery epochs remain open.

1. AI-52/55: complete the unified PostgreSQL authority/migration/cutover design
   and implementation, current production policy adapters, budget/effect broker
   fencing and recovery/reconciliation. Avoid parallel SQLite/PG authorities.
2. AI-58/65/57: integrate complete trusted input capture and safe opaque context
   assembly; operational quarantine/reviewed-base recovery, quota/retention and
   scoped memory/log/export checks. New storage callbacks alone do not finish it.
3. AI-53/56/59/60/61: pinned installation lock, approved VM-isolated cluster,
   admission/network enforcement, authenticated broker access and actual Runner
   mutation/readiness/start/termination/cleanup receipts. No host fallback.
4. AI-54/62/64: pinned internal model benchmark and GitLab read slice, then one
   opt-in end-to-end inactive/test-scoped workflow with artifact/log/cleanup evidence.
5. AI-76/68 and AI-63: governed remote MCP/scoped UI, then verified write/draft-PR
   effects with independent approvals and durable receipts.
6. AI-66/69/75/74: packaging, operations, restore and customer acceptance. AI-67
   and Air-Gap acceptance are a later separate gate; engine spikes remain optional.

Source implementation can continue without a cluster. Completion of runtime,
security, model-quality and customer acceptance requires separately authorized
verification and the selected infrastructure. Do not mark the epic or dependent
cards Done on source/CI configuration alone.
