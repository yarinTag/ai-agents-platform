# AI-82 Run-owned Git checkout and writer lease

This is an inactive SQLite and local-host contract. AI-81 continues to reject
execution in shared-workspace mode. The controller needs a captured workflow
tool context and uses the declared editor's current governed clone authority.

## Storage and host ownership

`install_shared_workspace_schema(conn)` explicitly creates
`shared_run_workspaces` outside startup. Its primary key is the execution ID.
The row binds organization, department, workflow and revision, GitHub connector,
exact repository, requested ref, host identity, local root and editor step.
It retains the resolved base commit and branch once available. Rows persist
after cleanup as tombstones. Credentials and Git objects are absent from SQLite.
Parent deletion does not cascade into the workspace ownership record.

The host controller uses a stable host ID and a private absolute local root
reserved for this installation. Same-run host operations use a POSIX file lock
under that root. The lock is separate from the checkout and survives checkout
deletion. A different host cannot take ownership. SQLite compare-and-set guards
state and generation and rechecks the running execution and workflow revision
before making a checkout ready or granting a writer. Deployments must retain
the original host identity and root for reconciliation.

## Lifecycle

| Operation | Result |
| --- | --- |
| `prepare(execution_id, organization_id)` | Reserves PROVISIONING, materializes an independent checkout from the existing cache and records its pinned branch/commit as READY. A repeated authorized prepare reads the existing pin. |
| `start_writer(..., attempt, launch=...)` | Requires the exact running editor task and claims the sole writer slot with a new generation. Calls the trusted host launcher synchronously under the lock. Only the file-tree path is supplied to the launcher. |
| `finish_writer(writer, stopped=...)` | Clears only the matching generation and attempt after the trusted host controller confirms termination. Stale receipts fail. |
| `freeze_writer(writer, stopped=...)` | Requires matching READY ownership and termination proof. Stages a private file copy, records its base-bound digest and clears the writer in one SQLite update. |
| `release(..., stopped=...)` | Fences further writer claims, settles any writer only after termination proof, deletes the checkout and records RELEASED. Repeating release is safe on the owning host. |

Missing files or interrupted preparation fail closed and require a new
execution. Ambiguous launch or unconfirmed termination retains ownership and
fences the workspace. A controller can retry cleanup after restart using the
same host configuration and verified stop evidence. There is no timeout-based
lease reclaim. Git metadata stays in a sibling directory outside the future
worker's mount. A tag-only target cannot become a publication base.

The launch callback is a server-owned synchronous dispatch boundary. It must
bind a deterministic worker identity to the persisted attempt and generation
before making a mount available, and never schedule deferred launches.
The stop callback must corroborate that exact worker and prove no process or
mount can remain or arrive, including after a lost launch response. Both
callbacks run under the ownership lock and must avoid re-entering the
coordinator. The active worker, cancellation hooks, startup reconciliation,
mount policy, and verification/publish integration remain subsequent work.
Existing legacy workspaces and enterprise migration inventories are unchanged.

## Frozen revision (AI-83)

The host retains the file tree at `revision-<generation>` under the private
workspace root. The digest is a domain-separated SHA-256 of the pinned base
and canonical path, Git mode, size and content hash for every file. The copy
uses descriptor-relative traversal and rejects symlinks, hard links, special
files, cross-device traversal and unsupported Git base modes. Git metadata and
empty directories are omitted. Content includes regular untracked files, so
the future publisher must enforce change and secret restrictions and construct
the Git tree from exact captured bytes without clean filters.

An interrupted rename/database handoff may leave a host-only orphan. No
revision is consumable without its persisted descriptor and a fresh integrity
check when copying. Workspace release removes locally retained revisions.

## Verifier receipts (AI-83)

The opt-in `shared_workspace_verifications` table binds each receipt to the
execution, generation, base commit, digest, declared verification step and
exact task attempt. Admission requires a running step/task match and current
repository authority for that verifier's agent. One verifier at a time gets
an integrity-checked private copy, separate from the editor's files and the
frozen tree. The host adapter launches under the ownership lock and waits
outside it. It supplies the actual process exit and a redacted log excerpt
of at most 8192 UTF-8 bytes.

`PENDING` blocks publication, writer replacement and workspace deletion.
Confirmed termination allows cleanup and records `PASSED` for exit 0 or
`FAILED` for a nonzero exit. Lost results and revoked authority cannot
produce a passing receipt. An interrupted worker can be reconciled as
`ABORTED` only after independent proof that its process and mounts are gone
and no deferred launch can occur. Publication must select the latest receipt
for every required verifier on the current base and digest, under the
workspace lock. An older pass cannot override a newer failure.

These contracts are inactive. Runtime verifier dispatch, publication and
activation are still pending.

## Exact base checkout

Shared workspace preparation copies the Git object store to private metadata
and materializes the pinned base from raw blobs. It validates path, mode,
size and object identity before exposing the file tree to the editor.
Repository filter and line-ending attributes do not transform the starting
files. The legacy per-step workspace keeps the default cache materializer.

## Docker attempt journal (AI-86)

For shared-mode resources only, `shared_workspace_docker` binds each Docker
container or network name to the owning execution, generation, attempt and
opaque label. The create request requires a durable `CREATING` row. The host
records the exact returned Docker ID as `CREATED` before issuing a container
start. Cleanup uses exact IDs and marks `REMOVED` after Docker lists no such
resource. Hosted Claude Code journals the network, relay and worker. Direct
API and deterministic verifiers journal their tool or command container.

The engine takes a separate run-wide host lock for the entire shared
dispatch and records one durable admission per execution before sandbox
creation. A claimed approval continuation uses the same owning host and
revision. The personal-manager recovery action takes that lock without
waiting. If a crashed execution was left `RUNNING`, recovery marks the
execution and active steps failed and fences the checkout. It can adopt a
uniquely observed named and labeled create, and confirms removal before
releasing writer or verifier claims. Inconclusive creation remains fenced.

Source review only. The installer, Git, Docker, tests and runtime were unexecuted.
