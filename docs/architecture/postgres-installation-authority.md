# AI-52 PostgreSQL installation authority

The process selects its backend before constructing the default database manager.
Selecting PostgreSQL rejects SQLite manager construction even when the DSN,
namespace, connection or current authority is unavailable. The legacy SQLite path
retains its independent source authority checks.

Activation holds a SQLite writer reservation through the PostgreSQL commit.
Every populated application table must be in the v5 inventory except for the
authority control, separately verified platform settings and the domain archive
below. This includes extensions added after staging. Preserve the source
intact. Never empty a journal to pass this check. Both activation and subsequent
transactions reject superusers and roles with BYPASSRLS.

### Agent version history

The workflow-history preview returns an additional `agent_domain_archive` when
state is present. Review its counts and SHA-256 separately from the primary
snapshot. Supply that digest as `expected_domain_sha256` to `freeze_source`
with the workflow-history profile. The primary import alone omits this archive.
Freeze verifies department, agent, project, writer settlement, monotonic history,
manifest hashes, workflow output bindings and quarantine references. It installs
write guards and binds the archive and guard inventory to the source receipt.
Unsettled attempts require reconciliation before retrying.

Activation copies the reviewed records into the tenant's RLS-protected
`installation_domain_archive` in the same transaction as the live decision.
Readiness rechecks the archived bytes against the decision. The archive is
limited to 100,000 records and 32 MiB of encoded rows. It retains quarantine
and metadata only. It confers no artifact access, executable state or writer lease.
The same receipt includes workspace publication records and MCP schema approvals.
Unknown remote effects require reconciliation before freeze. A confirmed draft
must match its recorded branch and commits. Archived approvals retain the
observed schema digest and never enable a tool on the target.

Staging verifies a frozen source against the imported archive. The new
storage.postgres_installation.activate_target operation is an independent,
**one-way** administrative decision. Use only on disposable acceptance installations
until a full restore drill and the remaining execution paths have been qualified.
No live activation was performed. It takes the external v5 configuration, frozen
source path, current target administrator ID, exact staged revision and approved
change ID. It checks the source receipt, target rows and replay holds under the
exclusive installation lock and records the recovery epoch and audit together.
The decision remains STAGED to fence the old source. Both abort paths and a
database constraint prevent abort after activation. Never thaw the old source
after live writes. Recovery must restore the authoritative target and advance
authority under a separately reviewed recovery procedure.

InstalledPostgres checks the unique cutover, source proof, live epoch and tenant
under a shared advisory lock on each v5 transaction. The application uses
PostgresIdentityStore for login, current accounts, memberships, departments and
catalog summaries. Configure [OIDC](../installation-oidc.md) before serving.
A database administrator must provision DDL rights only for enrollment and
activation. Use a restricted runtime role with enforced RLS and separate grants
for reads, audit inserts and consumed-state writes. Never assign BYPASSRLS.

The API reports identity-and-catalog readiness. The exposed operations are
installation login, session refresh, tenant user list for admins, departments,
agents, workflow summaries and scoped audit and support downloads.
See [recovery and support](../installation-recovery-and-support.md).
No prompts, workflow definitions or webhook
secrets are returned by catalog reads. The general SQLite routers, background
jobs and queue worker are deliberately unavailable under this selection.
Do not treat this profile as execution-ready. Completing PostgreSQL dispatch,
migration of newer journals and full backup and recovery remains outstanding.
The disposable PostgreSQL suite exercises activation, tenant separation, epoch
change, API projections, one-time state and refusal of unsafe abort. CI execution
is required before relying on these contracts.
