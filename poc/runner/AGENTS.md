# Isolated Runner foundation (AI-56)

Cleanup review repairs validate resource type, Stop/Delete semantics and exact
integer revision before invoking caller authorization. Current DB claims still
recheck concurrency. Objects match their own (kind,name) rendered manifest labels
and namespace; Namespace is validated once. HTTP media types are normalized.

This package is inactive: no startup registration, execution backend, Kubernetes
credentials, HTTP endpoint, workflow dispatch or host fallback. The explicit
Kubernetes cleanup transport below is available only to an injected trusted caller.
AI-52/53/55 remain prerequisite gates, not implicitly completed dependencies.

- `models.py`: strict frozen RunnerPlan v1 binds SandboxAttempt, full profile,
  initiator/agent/environment/domain, base_version, config_revision, input digest
  and requested_at/deadline_at Unix seconds. Preparation consumes the same bounded
  lifetime as execution. Canonical JSON SHA-256 identifies the immutable plan.
  OwnedResource records kind/name/cluster-returned UID after acknowledged create.
- `kubernetes_inspect.py`: injected read-only ClusterReader protocol. No concrete
  client or credentials are provided. inspect_job requires namespace and Job UID
  receipts, exact profile/template, checks namespace first, and returns UNKNOWN
  on mismatches, defaulting or API errors. Authenticated 404 yields ABSENT only;
  it never proves process termination, authorizes replay or advances Released.
  Job completion/failure is separate from cleanup and agent output acceptance.
- Durable SQLite journal belongs to `storage/sandbox_runner.py`; see its guide.

Exact source scope, state/claim rules, integration gates and remaining work:
[AI-56 lifecycle design](../../docs/architecture/ai-56-runner-lifecycle.md).
No tests/imports/build/cluster/agent execution or other runtime verification run.

## AI-51/52/55 PostgreSQL migration source
Opt-in PostgreSQL ownership/effect journals and configuration/history import are
implemented under poc/storage. Version2 execution history is archive-only with
replay denial. No DATABASE_URL auto-switch, active backend, database migration or
runtime verification. Exact contracts: docs/architecture/ai-52-configuration-migration.md
and docs/architecture/ai-52-execution-history-migration.md at repository root.
Production dashboard build and typecheck passed; backend tests remain unexecuted.


## PostgreSQL operation-intent journal
The PostgreSQL source foundation includes PostgresRunnerOperations (storage): durable Provision/Start intents and exact acknowledged resource UIDs with separate operation tokens. Ambiguous outcomes fence execution and retain late receipts.

PostgresRunnerCleanup adds independently journaled Stop/Delete intents for exact
acknowledged resource UIDs. Execution revocation and cleanup reservation are atomic;
uncertain cleanup blocks redispatch while creation claims retain late evidence.
REQUEST_ACCEPTED records the API acknowledgement of the target UID. Process/VM
termination, Released and workflow activation require later implementation and
real-cluster acceptance. See storage/AGENTS.md and the AI-55
operation-intent contract for exact state, schema and internal caller authority.

## AI-56 Kubernetes cleanup adapter

kubernetes_api.KubernetesCleanupApi receives explicit HTTPS server, CA file,
installation_id and token_provider. It uses TLS hostname verification, a closed
sandbox resource path inventory, bounded JSON responses/timeouts, trust_env=False,
redirect denial and fresh bearer credentials per request. Errors expose fixed
categorical reasons. DELETE sends DeleteOptions with exact UID precondition and
Foreground propagation. Acknowledgements must identify the exact resource UID.

kubernetes_cleanup.dispatch_cleanup loads the immutable plan and recorded UIDs
from the injected PostgreSQL journal. It binds the configured installation,
canonical target and exact parent Namespace UID/labels. The mandatory current
authorize callback runs before reservation and before mutation. begin durably
revokes execution; require_dispatch rechecks the STARTED token and current
installation recovery epoch immediately before HTTP deletion. Stop and Delete
request Job deletion. Guard resources can be deleted only on the pre-Start path
with no recorded Job; post-Start guard removal requires future termination proof.

Preflight failure/absence settles NOT_DISPATCHED. Any failure after the mutation
boundary settles UNKNOWN and blocks redispatch. Failed journal settlement returns
UNKNOWN/CLEANUP_JOURNAL_UNCONFIRMED with the durable claim preserved. Success is
REQUEST_ACCEPTED/DELETE_ACCEPTED_NOT_TERMINATION_PROOF. No successful response
changes the attempt to Released. This slice has no Provision/Start transport or
production wiring. CI verifies actual Kubernetes API behavior on disposable kind
with suspended Jobs, separately from Kata/Cilium isolation and process acceptance.
