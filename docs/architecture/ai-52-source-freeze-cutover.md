# AI-52 / AI-55 source freeze and staged cutover decisions

The source-only milestone on 2026-11-27 introduced the freeze and staged
decision contracts. Subsequent isolated CI exercised them against real SQLite
and PostgreSQL with a restricted RLS role. The current application stays on
SQLite and the PostgreSQL target remains staged/archive authority.

The separate [workflow-history v5 profile](ai-52-workflow-history-migration.md)
uses the same protocol with receipt schema version 2 and the expanded 77-table
guard inventory. Select the matching profile explicitly for new freeze and
external-authority configuration. The v1/v4 contracts below retain their
original identity and digest.

## Scope and non-executable decisions

This slice supplies real database-DML freeze code and durable STAGED/ABORTED target
decisions for the approved single-organization pilot. It does not promote the v4
archive to a live backend. There is no ACTIVE/COMMITTED/Ready state, activation
method, automatic backend selection, hold release, process termination receipt or
host fallback. All returned reports explicitly grant no activation/dispatch.

The intended preparation order is: review/preview source; import the inactive v4
copy successfully; stop/drain or fence all source workers/effects through the
future operating procedure; freeze the exact unchanged source; stage against that
copy's actual rows/holds. If source changed after preview/import, freeze fails
without installing a control record. Use a newly approved snapshot and compatible
fresh target, never silently merge an updated source into the old target.

Stopping processes, outstanding external effects, final encrypted backup/key
restore, excluded-data review and readiness of the complete production backend
remain independent gates. A source write freeze is not their proof.

## Strict source receipt

`cutover_contracts.FrozenSource` is a strict frozen v1 contract:

| Field | Contract |
| --- | --- |
| organization_id | Explicit nonempty bounded tenant ID |
| cutover_id | Exactly 32 lowercase hexadecimal characters, never reusable after abort |
| source_identity_sha256 | Hash of canonical resolved path/device/inode identity |
| snapshot_sha256 | Exact operational v4 tenant snapshot digest |
| guards_sha256 | Hash of actual stored trigger/table SQL inventory |
| excluded_sha256 | Hash of bounded platform_settings rows, not a credential export |
| frozen_by, frozen_at | Verified personal source administrator ID and Unix freeze time |

Reports contain these identifiers/digests and source_state=FROZEN,
dispatch_allowed=false; no source path, settings values, passwords or content.
Global settings remain excluded from organization authority; their digest detects
changes during freeze rather than copying legacy defaults/credentials to runtime.

## SQLite freeze transaction

`freeze_source(path,org,actor_id,cutover_id,*,expected_sha256)` opens only an explicit
existing file using mode=rw; no default database, auto-creation or facade import.
Caller must authenticate the maintenance actor ID. The same source transaction
requires exactly one organization matching org and a current ACTIVE ORG_ADMIN.
It refuses multi-tenant files rather than freezing another tenant's work.
Any standalone SQLite Runner row, including an orphaned/foreign owner, also
requires separate recovery before a whole-file freeze; its journal is not silently
excluded from the single-organization safety check.

BEGIN IMMEDIATE acquires the writer transaction before the final snapshot is read.
The extractor now has `extract_rows_on_connection` and
`operational_snapshot_on_connection`, which read the caller's existing SQLite Row
snapshot without starting/committing another transaction. Source content, schema,
scope and expected preview digest are validated in that same transaction.
SQLite's writer serialization is documented in its
[transaction contract](https://www.sqlite.org/lang_transaction.html).

Only after validation, fixed BEFORE INSERT/UPDATE/DELETE guards are installed on
all 62 v4 source tables and global platform_settings. During state FROZEN they
RAISE(ABORT,SOURCE_AUTHORITY_FROZEN) before row DML. Guard/control creation and freeze
metadata commit together; failures roll back. Existing and new application
connections encounter the database guards rather than relying on a UI flag or a
connection-local prepared-statement authorization cache. This is an implementation
contract awaiting actual-driver tests, not executed concurrency evidence. SQLite
documents trigger operation and RAISE behavior in
[CREATE TRIGGER](https://www.sqlite.org/lang_createtrigger.html).

Control table `platform_authority_fence` columns:
id=1 singleton PK/CHECK, organization_id, cutover_id, state FROZEN|THAWED,
proof_json, guards_sha256, frozen_by, nullable thawed_by, updated_at Unix seconds.
Fixed control triggers require the backend-only platform_cutover_authorized SQL
function; ordinary application connections do not register it. The guarded
maintenance connection registers it but still performs actor/hash checks first.
Reserved guard-name collisions are rejected, not adopted.

Exact freeze retry verifies stored proof, physical identity, trigger/table SQL,
content digest and excluded settings. Another active ID conflicts. After a prior
THAWED decision a new cutover ID may freeze again, but the aborted ID cannot be
reused. `inspect_frozen(path,org)` re-reads guard/control/content on one read-only
snapshot and returns a receipt only for matching frozen state. A copied/restored
file has a different physical identity and cannot inherit the old receipt.
Restored-file rebinding needs a separate reviewed recovery operation.

The v4 source inventory recognizes the fence table as excluded control metadata.
It is not imported as a new tenant authority. All other unknown tables still
reject; standalone SQLite Runner ownership still requires reconciliation.

## PostgreSQL decisions and abort protocol

`PostgresCutoverDecisions(connect,namespace)` uses the existing signature-validated
v4 namespace/transaction; no DATABASE_URL/default fallback. Explicit
`initialize(org,actor_id)` requires a current personal PostgreSQL admin and adds:

| Column | installation_cutover_decisions |
| --- | --- |
| organization_id, cutover_id | Composite PK; organization FK |
| source_proof_json, source_proof_sha256 | Immutable canonical strict source receipt and digest |
| state | CHECK allows STAGED or ABORTED only |
| revision | Positive CAS version; starts at 1 |
| recorded_by, recorded_at | First decision's current personal target admin and DB creation time |
| staged_by, staged_at | Actual verified stage actor/time, nullable for direct abort; required for STAGED |
| aborted_by, aborted_at | Nullable original abort actor/time |

ENABLE/FORCE RLS uses transaction-local app.current_org_id. A partial unique index
permits at most one STAGED decision per organization. Schema initialization is
explicit only, never startup. Unknown future states fail rather than being aborted
or replayed by an older binary.

- `stage(org,source_path,actor_id)` locks organization and current personal admin,
  inspects the actual source freeze, matches the existing v4 migration receipt,
  re-reads/validates/hashes all imported target rows and verifies execution/task/
  operational holds with new_import=false. Missing/changed holds are never repaired.
  It stores STAGED only after these checks. Exact same-source retries are idempotent;
  another active source or an aborted ID conflicts. This is still not activation.
- `abort(org,cutover_id,expected_revision,actor_id)` requires current target admin
  and exact STAGED revision, then writes irreversible ABORTED. Repeating an existing
  abort preserves original actor/time/revision. It never refunds reservations,
  clears imported holds or repairs uncertain effects.
- `record_abort(org,source_path,actor_id)` can record ABORTED directly from the
  actual frozen source when target content/hold verification prevented STAGED.
  Current target identity/schema must still be available. This is the explicit
  failure-recovery path, not a source-only success flag or target-data repair.
- `aborted(org,cutover_id,actor_id)` is an internal context manager verifying
  current target admin, exact source receipt and durable ABORTED state. It retains
  PostgreSQL authority/decision locks until the caller's source transaction exits.

`thaw_aborted_source(path,org,actor_id,cutover_id,decisions)` uses that concrete
decision context, compares the exact frozen source receipt and guard/inode proof,
then commits THAWED in SQLite. It cannot accept a boolean, an unrelated cutover,
an unverified copied file or a STAGED decision. Target role suspension denies thaw
even though the old source admin record is frozen. Repeated thaw is idempotent;
old proof remains for correlation. No workers/dispatch are started by thaw.

If target is unavailable or its identity/schema cannot be recovered, source remains
frozen. There is no force-thaw switch or automated fallback. Restore/reconciliation
must reestablish the durable target decision before recovery. The protocol orders
target ABORTED before source writes, avoiding a pretend cross-database transaction.

## Explicit external source authority

Applications retaining a SQLite source after an aborted cutover can set
`PLATFORM_SQLITE_SOURCE_AUTHORITY_FILE` to an absolute deployment-owned JSON
file. The object has five required string fields:

| Field | Binding |
| --- | --- |
| organization_id | Single source organization |
| cutover_id | Exact 32-character lowercase hexadecimal cutover identity |
| namespace | Existing signature-validated target schema matching the selected profile |
| source_path | Absolute path matching the application SQLite database |
| target_dsn_file | Absolute path to a protected PostgreSQL connection string file |

The optional string `profile` selects `operational-history` (the default v4
contract) or `workflow-history` (v5). A profile/receipt/schema mismatch denies
application source access.

The config is read while constructing DatabaseManager. Keep both files outside
model-accessible workspaces; retain the configuration across startup and
coordinate changes when selecting a new cutover. With the variable unset,
ordinary SQLite startup retains its existing local authority checks.

`PostgresCutoverDecisions.source_open` uses a read-only PostgreSQL transaction
with the current schema signature and tenant-local RLS. It takes a transaction
shared advisory lock derived from the namespace and organization, verifies
the exact durable ABORTED receipt and refuses any STAGED decision in that
organization. The application compares this receipt with the physical source's
local THAWED control before opening for normal use. It holds the target lock
until the SQLite connection commits or rolls back and closes. The target
initialization, stage, abort and thaw authority paths take the matching
exclusive lock before organization and source access. Target connect, lock
and statement timeouts bound the verification attempt. Missing or invalid
configuration, missing credentials, target unavailability, malformed receipts,
local source loss and incompatible authority fail closed. Configured source
opens use SQLite `mode=rw` and cannot recreate a missing database.

Only trusted Direct workers inherit the configuration so their own database
reads check the same authority. Model-directed shell environments filter it
unconditionally, including when the deployment passthrough list names it.

## Protection limits and next live-authority gate

Application `ConnectionStore` checks the local authority control before WAL
configuration and before returning a connection. During schema initialization
it also holds `BEGIN IMMEDIATE` and rechecks the control before DDL/seeding.
The same SQLite writer lock serializes startup and source freeze. A frozen,
missing/ambiguous or incompatible reserved control prevents application access.
A THAWED control requires a recorded thaw actor and its strict source receipt
matching the physical database identity. A process that observes cutover
control keeps the path in its known-source inventory and refuses self-healing
or a replacement without the control. Ordinary databases continue to recreate
their local schema if their file is removed.

Guards cover DML on the reviewed tables, not arbitrary DDL, OS-level file mutation,
malicious database administrators, a removed/recreated SQLite file, already-issued
external requests or processes on partitioned nodes. Trigger/table drift is detected
on maintenance inspection/staging. The local application check cannot discover
a missing cutover source on a fresh process without the configured external
authority, prevent an already-open connection's reads or replace process fencing.
The opt-in target gate covers configured source connections. A partition-safe
point-of-effect authority, deployment-wide backend selection and cutover recovery
epoch remain necessary.
File ownership and trusted maintenance code remain required.

Before any live activation method exists: complete PostgreSQL repository/service
ports and governed writers; enforce backend selection at startup and every effect;
verify source/backup/key restore and authority recovery epochs; retire all old
writers/brokers; reconcile UNKNOWN effects and independently prove deployment,
network/VM isolation, model quality and cleanup. STAGED cannot substitute for these
requirements or complete AI-52/55/50.

## Isolated verification

cutover_test_support.py creates a real one-organization SQLite source and uses
the existing isolated restricted-role PostgreSQL fixture. test_sqlite_cutover_fence.py
and test_postgres_cutover_decisions.py cover previously-open/prepared writers,
new writes/control tampering, exact retries, changed previews, multi-tenant refusal,
guard drift, copied-file identity, target receipt/hold verification, revision CAS,
durable abort/thaw, failed verification recovery, multiple staged sources, current
target admin revocation and RLS. The 7 SQLite and 7 PostgreSQL cases passed
without skips at commit `b793297`.
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50419135356)

The new application authority cases additionally exercise connection and schema
startup denial, ordinary self-healing, observed-source file loss/replacement,
incompatible control, and the real durable abort-to-thaw path. All 11 SQLite
and 7 PostgreSQL cutover cases passed without skips at `5db3370`, alongside the
encrypted backup/restore acceptance.
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50422354480)

At `fa6b630`, all 375 PostgreSQL-shard cases passed with no failures or skips,
including 12 local cutover and 8 target cutover cases. The new application
configuration case proves real PostgreSQL shared advisory exclusion, exact local
thaw, missing-file refusal and invalidation after a subsequent staged source.
[PostgreSQL CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50469122046)
