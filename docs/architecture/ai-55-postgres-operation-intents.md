# AI-55 PostgreSQL operation intents

`PostgresRunnerOperations` composes the existing PostgreSQL journal and its
installation→attempt lock order. It is inactive and receives no Kubernetes client.

`begin(org, attempt, owner_token, owner_epoch, revision, operation)` supports
Provision from Requested and Start from Ready. It repeats live ownership, lease,
recovery epoch and deadline checks and requires the exact revision/IDLE state.
It records STARTED and a distinct operation_token atomically before transport.
Provision moves to Preparing. No caller boolean establishes cluster success.

`record_resource` accepts an OwnedResource whose kind/name matches the immutable
plan and operation. It stores the acknowledged UID immediately. Exact retries
do not add revisions; a replaced UID fails. STARTED and UNKNOWN claims can retain
late evidence after revoke, lease expiry or recovery without restoring authority.

`finish(..., outcome=NOT_DISPATCHED)` resets the operation only if no resource from
that operation was acknowledged; it never clears revocation. UNKNOWN retains the
operation token, revokes execution and blocks automatic retry/owner takeover.
Ready/Running/Released success requires separate adapter evidence. Stop/Delete cleanup
intents use the separate contract below.

Explicit journal initialization adds nullable operation_token transactionally;
it is not called by startup. Existing ambiguous rows without an operation token
cannot adopt a new one: they remain fenced for explicit reconciliation. Tokens
and private plans must not be exposed in HTTP or diagnostic projections.

Real PostgreSQL CI tests cover ownership races, crash fencing, late/duplicate UID,
tenant scope and refusal of fabricated success. This extends the source contract;
it does not activate a Runner or prove cluster termination, staging, isolation,
full migration/cutover, environment-head promotion or artifact durability.

## UID-bound Stop/Delete intents

`PostgresRunnerCleanup` is an internal opt-in journal for authorized controller
cleanup. `begin(org, attempt, revision, operation, resource)` accepts Stop on a Job
or Delete on an exact acknowledged kind/name/UID. It atomically revokes execution,
sets Stopping and stores a separate STARTED cleanup intent/token. Execution lease
expiry or restore cannot prevent retirement of a known resource. Callers must
authorize cleanup independently before invoking this internal method.

The additive sandbox_runner_cleanup table is tenant-scoped with FORCE RLS and a
composite attempt FK. Its deterministic key includes operation and exact resource
identity. Installation/attempt row locks and a partial unique index serialize one
STARTED/UNKNOWN cleanup per attempt. Creation/effect operation tokens and UID receipts
are retained, including when their outcomes remain unknown.

`finish` accepts NOT_DISPATCHED, UNKNOWN or REQUEST_ACCEPTED. REQUEST_ACCEPTED requires
the exact resource UID acknowledged by the trusted transport. Identical receipts
are idempotent and immutable. UNKNOWN can later retain REQUEST_ACCEPTED evidence
under its original token across lease expiry, revocation and restore. Only a
definitively NOT_DISPATCHED request can acquire a fresh token for another dispatch.
Acknowledged or unresolved requests cannot be automatically replayed.

REQUEST_ACCEPTED records transport acknowledgement. Resource absence, process/VM
termination, staged input readiness and Released require distinct verification.
No adapter, startup worker, active database migration or workflow execution is
introduced. Existing initialization explicitly creates the new table and policy;
CI exercises real PostgreSQL races, tenant boundaries and rollback.
