# AI-52 / AI-55 workflow capability history migration (v5)

The `workflow-history` profile extends the existing 62-table operational
history inventory to 77 tables. It captures P0–P3 evidence in one SQLite
snapshot and verifies exact rows in a dedicated PostgreSQL namespace.
The original v1–v4 profiles retain their existing table sets and signatures.

## Inventory and recovery boundaries

| Added table | Recorded evidence |
| --- | --- |
| `workflow_schedules` | Saved expression, revision, principal, next and last UTC slot |
| `workflow_schedule_deliveries` | Execution, exact occurrence and original publication deadline |
| `workflow_resource_locks` | Department resource hash, owner, pause status and nullable pre-dispatch deadline |
| `workflow_webhook_dispatches` | Saved revision, exact resource, readiness and offer deadline |
| `workflow_agent_sessions` | Run, task, step, session, initiator and provider-bound thread |
| `workflow_agent_session_inputs` | Exact event, sender, input state, sequence and claim |
| `workflow_agent_session_checkpoints` | Saved bounded checkpoint, cleanup and accounting |
| `workflow_agent_turns` | Task, turn, timing and stored source identity |
| `workflow_pr_impact_events` | Connector, installation, repository, immutable PR identity and lifecycle observation |
| `workflow_pr_impact_reverts` | Original merge, exact revert and observed target tip |
| `workflow_pr_impact_scans` | Evidence identifier, next scan and outstanding lease |
| `workflow_evaluation_run_revisions` | Exact execution revision and rubric digest |
| `workflow_online_evaluations` | Judge and evidence identity, outcome and criteria scores |
| `workflow_evaluation_jobs` | Original initiator, queue state and lease |
| `task_tool_outputs` | Original task creation identity, observed call and bounded redacted UTF-8 bytes |

All additional rows receive `operational_recovery_holds` keyed by the exact
table/key digest with `replay_allowed=false` and the source digest. Holds
record the relevant recovery reason, including unresolved resource ownership,
historical sessions, scan leases, judge dispatch and current task access.
Prior execution and task holds remain in place. No imported reservation,
claim, session, evaluator, schedule or tool output becomes executable.

The preview validates exact columns and tenant closure in one source read
transaction. It enforces saved Cron and webhook revision/input identity,
exact session step/task and input ownership, bounded tool-output size and
encoding, original merge observations for reverts, and rubric digest and
weighted criterion scores. Surviving optional historical identities must
belong to the selected organization; deleted identities remain evidence.
No credentials, contents, transcript or lease tokens appear in the report.

The target uses the existing PostgreSQL migration transaction, signature
check, tenant composite keys, reviewed constraints and forced RLS. An exact
retry re-verifies every row, every checksum and all recovery holds. Missing
or changed holds and mismatched schemas fail closed. Use a fresh v5 namespace
for this profile; an existing v4 target is not automatically upgraded.

## Preview and import

```bash
python poc/migrate_configuration.py --profile workflow-history --source <sqlite-path> --organization <org-id>
```

After inspecting the report and configuring `CONFIGURATION_MIGRATION_DSN`
for the dedicated target database, use the approved digest:

```bash
python poc/migrate_configuration.py --profile workflow-history --source <sqlite-path> --organization <org-id> --apply --schema <fresh-schema> --expected-sha256 <preview-digest>
```

`WorkflowHistoryMigration` returns format version 5 and a scope of
`workflow_capability_history`, including `cutover_ready=false` and
`replay_allowed=false`. The CLI does not start platform services.

## Source freeze and target decisions

`freeze_source(..., profile='workflow-history', expected_sha256=...)` checks
the current personal administrator and single-organization source, re-extracts
the exact v5 snapshot under a writer lock and guards all 77 tables plus the
existing source settings/control metadata. `FrozenWorkflowSource` has receipt
schema version 2, with the same immutable identity, snapshot and guard digests
as the v1 contract. The proof version selects the inventory during inspection.
A verified previously THAWED v1 source may extend its guards under the same
writer lock; downgrade, mixed-profile frozen retries and cutover ID reuse reject.

`PostgresWorkflowCutoverDecisions` uses the existing staged/aborted protocol
with the signature-validated v5 namespace and version-2 receipts. STAGED
requires exact target contents and all three hold layers. ABORTED and the
matching physical local receipt permit an explicit thaw. The configured
SQLite source authority can select `profile: workflow-history`; it holds the
shared external source decision while each local connection is open.
An absent profile continues to select the v4 contract.

The same source/target access restrictions apply as in the
[source cutover](ai-52-source-freeze-cutover.md) guide. Unknown tables and
standalone Runner ownership still require reviewed reconciliation. Optional
shared-workspace ownership and external artifact/session storage are separate
inventories and recovery gates. Production repository ports, backend selection,
point-of-effect fencing, key/backup recovery and installation acceptance are
still required before any live PostgreSQL activation.

## Isolated verification

`test_workflow_history_migration.py` uses a real SQLite inventory and the
disposable restricted-role PostgreSQL fixture. It exercises all 15 additional
tables, the CLI preview, scope and lineage rejection, exact target rows,
sticky holds, RLS, source-freeze guards and matching external abort authority.
`test_postgres_cutover_decisions.py` also exercises extending a confirmed
thawed v1 source to version 2. The legacy v4 suite remains selected.
