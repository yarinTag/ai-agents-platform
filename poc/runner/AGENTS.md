# Isolated Runner foundation (AI-56)

This package is inactive: no startup registration, execution backend, Kubernetes
credentials, HTTP endpoint, mutation transport, workflow dispatch or host fallback.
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
termination, Released, mutation transport and workflow activation require later
implementation and real-cluster acceptance. See storage/AGENTS.md and the AI-55
operation-intent contract for exact state, schema and internal caller authority.
