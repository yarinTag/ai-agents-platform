# AI-58 / AI-65 artifact lineage and quarantine

Status: inactive source slice, 2026-11-27. Source review only. The user explicitly
declined tests/build/typecheck/runtime verification. Prior artifact acceptance
evidence does not verify this change.

## Authority and input capture

`PostgresArtifactAccess(journal, source_authorize, manage_authorize)` requires
current PostgreSQL policy validators holding locks until transaction completion.
`source_authorize(cursor, attempt_row, source) -> True` must check the current
initiator, active user/agent, department and exact resource/version/classification/
intended use. `manage_authorize(cursor, actor_id, organization_id, action) -> True`
must check current personal authority for `share_artifact` or `quarantine_artifact`.
Exactly True permits; errors deny. No production adapter is supplied. SQLite or
cached authority is forbidden; these callbacks are not client permission flags.

Trusted admission/input preparation must capture every consumed input, including
prompts, repository data, memory, summaries, embeddings and transcripts. Workers
cannot attest their own lineage. No HTTP/model tool, input broker or workflow
wiring is added here. Later-discovered inputs require a fresh input plan/attempt;
this contract cannot incrementally widen the inputs of a running attempt.

`bind_inputs(org, attempt, token, epoch, *, sources, parents, audience=None)` locks
installation SHARE then attempt UPDATE and checks current lease/epoch/revocation.
Sources are at most 64 canonical deduplicated descriptors with exactly resource_id,
version, classification and intended_use: nonempty control-free strings up to 200
characters. Source identity denotes a trusted registry resource, never a credential
or arbitrary network destination. Policy must interpret and authorize every field.
Parents are at most 64 unique SHA256 IDs of promoted, currently readable artifacts
in the same tenant/installation. Missing, pending, expired, quarantined or damaged
parents deny. Transitive sources/ancestors are inherited, bounded to 64 sources and
256 ancestors; limits reject rather than truncate.

Audience defaults to the initiator alone. An explicit audience contains 1–64 unique
identities including the initiator. Widening requires current share authority and
must remain a subset of every parent's audience. Agent/project membership alone
never grants access. Mixed-source access intersects every current source grant.

The immutable receipt stores the plan input_sha256, direct parents and access
envelope. This binds the existing plan, not independent proof that input capture
was complete. Exact retries are idempotent; changed receipts conflict. Binding
after any output manifest exists is forbidden. ARTIFACT_INPUTS_BOUND history and
receipt commit together under the attempt lock.

## Artifact service integration

`PostgresArtifacts(..., access=service)` requires the same journal instance.
New manifests hash access={schema_version:1,audience,sources,ancestors} with all
other metadata. Descriptive provenance cannot override authority. Commit/promote/
read recheck current source access, ancestor presence/integrity/retention and
quarantine. Checks repeat after blob I/O and head-lock waits. Derivatives do not
extend ancestor retention. Source revocation blocks derived consumption even if
audience and agent/domain membership remain unchanged.

Unbound outputs and legacy manifests without access remain creator-private.
This supports input-free/offline storage only; it does not certify complete input
tracking. Omitting the service cannot commit bound-input output or consume shared/
source-bearing data. Creator-private reads still check quarantine and ancestors.
Old manifest IDs, heads, receipts and history are never rewritten.

## Quarantine and schema

`quarantine(org, installation, snapshot, actor_id, *, reason)` checks current
management authority and records a sticky block. Reason is a categorical uppercase
code of at most 64 characters. Installation UPDATE serializes with artifact SHARE:
an already-running read may finish before quarantine commits; subsequent operations
observe it. Already-returned bytes and dispatched external actions cannot be recalled.

The root and all descendants whose immutable ancestry contains it are blocked for
read/promotion/output commit. No descendant rewrite/fan-out race is needed. Exact
retries preserve the first actor/reason/time and history is written once. No
unquarantine, automatic head rollback or executable restore is supplied. Reviewed
base recovery requires a separate authorized operation. Denials say Artifact
unavailable without content, blocked IDs or counts; no list/search/export/download/
stream endpoint is introduced.

Explicit artifact initialization now creates five tables. New tables:

| Table | Columns/constraints |
| --- | --- |
| agent_artifact_inputs | organization_id/attempt_id composite PK and attempt FK; inputs_json |
| agent_artifact_quarantine | organization_id/snapshot_id composite PK; installation_id, actor_id, reason, created_at; composite tenant installation/manifest FKs |

Both ENABLE/FORCE RLS with transaction-local app.current_org_id. Existing manifest,
head and promotion schemas remain intact. No startup migration, delete cascade or
secret metadata. Immutability is enforced by the service, not against DB admins.

## Verification and remaining gates

Unexecuted test_artifact_access.py uses real temporary PostgreSQL schemas/files and
transactional test authority tables: private creators, explicit audience/source
intersection, mixed-source inheritance/revocation, parent audience restrictions,
immutable/early binding, validator omission, transitive quarantine, pending parents,
tenant RLS, management revocation and strict descriptors. Required PostgreSQL CI
selects it; no run is claimed.

Remaining: production resource/policy adapters, mandatory broker input tracking,
memory/log/export authorization, operational UI/reviewed-base recovery, concurrency
acceptance and safe context assembly. Stored opaque untrusted bytes are data, never
system instructions/hooks/config. This does not prove absence of prompt injection,
complete AI-57/58/65, or complete the AI-50 Epic.
# Exact planned-base input continuation

`PostgresArtifacts.read_base(org, attempt, token, epoch)` delegates to
storage.artifact_base. Unlike read_current (head inspection), it selects only
the exact promotion version in immutable RunnerPlan.base_version. Base0 means
no inherited artifact even if the environment now has a head. A missing version
rejects without substituting latest state. Scope/manifest/epochs must match
organization, installation, agent, environment and domain; head ownership is
held with SHARE while reading. Only opaque-data/untrusted content is returned.

Positive bases require an immutable input receipt bound before consumption,
containing the snapshot and matching the plan input_sha256. The transactional
source validator is mandatory. Current access/retention/quarantine checks cover
both the selected manifest and the entire inherited input set before/after
verified blob I/O; current ownership/lifetime is checked again before return.
This returns opaque bytes and provenance to a trusted input broker, not restored
files, instructions, executable config or home. It does not prove the complete
assembled input digest, upload/staging isolation or Ready. No schema/startup or
runtime wiring was added. Real PostgreSQL/filesystem source cases are selected
in CI but not executed under current authorization.
