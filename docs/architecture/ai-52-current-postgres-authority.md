# AI-52 / AI-55 current PostgreSQL authority adapters

Status: opt-in source implementation, 2026-11-27. Source review only. Tests,
imports/build/typecheck, migrations and application/provider execution were not
performed under the user's explicit restriction. No active backend was changed.

## Boundary

Earlier PostgreSQL configuration/archive stores accepted mandatory authorization
callbacks but did not supply their production identity/resource implementation.
This slice supplies personal current-role and resource validators on the exact
cursor already used by those stores. It does not supply authentication, approve
an archived effect, activate an archive as live execution authority or switch the
platform from SQLite. A trusted entry point must authenticate the actor ID first;
caller-provided role/service/admin assertions are never accepted as authority.

No schema/table/HTTP/enum changes. Configuration v1 remains separate from v2/v3/v4
archives. Configuration edits can affect only the explicitly selected inactive
PostgreSQL configuration namespace; they do not edit live SQLite or release holds.

## Personal current identity

`postgres_identity.load_actor(cursor, organization_id, user_id,
selected_department=None)` requires the existing transaction-local tenant context
to match, then locks current organization, user, departments and memberships for
sharing. User must exist in this tenant, have status ACTIVE and a recognized role.
Roles use the existing governance RANK: MEMBER1, OPERATOR2, MANAGER3, ORG_ADMIN4.
Non-admin effective department rank is the minimum of current account/membership
rank. Inactive/missing users, missing membership, unknown roles, empty/foreign
identity and unrecognized selected departments deny. No API-key/dev service or
implicit administrator fallback is supplied by this personal service.

The frozen PostgresActor carries organization/user/role, immutable department
mapping and selected department. `allows(department_id=None, level=1)` and
`require` follow existing department identity semantics: organization-wide writes
require admin; organization-wide reads require admin or some current membership.
An explicit selected department cannot authorize another department. An actor is
valid only inside the transaction retaining its locks; never cache it as authority.

The outer store must already validate its schema signature, trusted namespace and
tenant transaction. These callbacks cannot turn an arbitrary cursor into a trusted
data source. No connection, environment credential or SQLite fallback is opened.

## Shared policy validation and configuration operations

`PostgresPolicyView(cursor, org)` is a private cursor-bound adapter for the existing
`governance.validation.validate_document`. It locks exact tenant users, workflow,
agent, department, connector and grant rows. It never selects global/public-schema
fallback objects. A table unavailable in that profile returns no resource; e.g.
v1 cannot invent agent selector authority from an unmigrated SQLite agent.
Connector JSON uses strict duplicate-key/nonfinite rejection before interpreting
configured resources. Connector credentials are never projected by this adapter.

SQLite and PostgreSQL now share the pure `github_default_access(row, department,
connector)` mapper extracted from department_permissions.py. The SQLite query and
mapping semantics are retained. PostgreSQL inheritance requires a connected
same-tenant GitHub connector and valid configured default tools. An explicit
inactive override suppresses inheritance. This preserves the existing default
contract; it does not introduce a new connector/tool grant or public Git fallback.

`PostgresAuthorizedConfiguration(connect, namespace)` wraps the configuration v1
store without user-supplied validators or actor labels:

- `get_workflow(org,id,*,actor_id,selected_department=None)` checks current read
  rank1 for its department. The internal configuration row is not a public DTO.
- `update_workflow(org,id,expected_revision,changes,*,actor_id,
  selected_department=None)` requires current rank2 for the old department and
  any proposed new department; the latter must exist in this organization. An
  organization-wide target requires admin. Effective updates retain base CAS/
  immutable revision semantics. Identity/grants are rechecked even for no-ops.
  Recorded actor_id/actor_label both use the revalidated supplied personal ID;
  no stale JWT label or caller-chosen attribution is stored.
- `save_policy(org,scope_type,scope_id,document,expected_revision,*,actor_id,
  selected_department=None)` uses the existing validator unchanged. Organization
  policy requires current personal admin. Department managers must have rank3 and
  may only append restrictions, never remove/change prior rules/defaults or add
  allows. Exact implemented capability/resource/connector/selector and branch
  constraints remain the same; role checks do not replace policy validation.
- `capture_policies` explicitly denies: configuration-only state is not an
  admitted execution authority. The low-level store's private snapshot API remains
  for its existing source contract, not a live runtime registration.

## Archive metadata validators

`PostgresArchiveAuthority(org,user_id,selected_department=None)` retains identity
selectors only, never role snapshots or open connections. Its bound methods fit
existing `validator=` arguments on PostgreSQL history views. Every invocation
loads current identity, re-reads/locks current resources on the same cursor and
raises a content-free denial. It cannot authorize by historical approver,
initiator, task assignment or model-provided fields.

| Callback | Current checks |
| --- | --- |
| agent | Existing same-tenant agent and current department read access |
| task | Current agent/project access for task and parent/root lineage, plus all discovered workflow origins |
| execution | Current workflow and recorded execution departments, plus step agents and surviving step-task resources |
| frozen_context | Personal admin plus execution checks; this is private inspection only |
| ingress | Current connector access; non-admin needs an active current department grant in an allowed selected scope |
| budget | Current department and surviving execution/task resource access, preserving archived budget holds |
| conversation | Current agent/project and linked task/workflow access |

Task ancestry is bounded to 256 distinct IDs and execution/step inspection to
1000 records; exceeding a bound denies rather than truncating scope checks.
Missing historical step agents/tasks allow admin metadata inspection only;
non-admin cannot prove current permission and is denied. Task/conversation direct
resources still must exist. Current workflow/agent department moves can therefore
remove read access even when the user previously initiated/approved that run.

Metadata outputs and sticky replay holds remain owned by existing archive views.
No prompt/report/message/session/token export, content-search API, decision,
dispatch, artifact-source permission or identity-confirmation path is added.
Artifact source lineage, frozen tool ceilings, budget reservation and live effect
authorization remain separate gates; these read/configuration checks grant none.

`PostgresAuthorizedHistory(connect, namespace)` is the v4 personal entry wrapper.
It exposes get_agent/get_task/get_execution/approval_history/load_frozen_context/
get_ingress_event/get_hosted_request/get_conversation with explicit actor_id and
optional selected_department (plus limit for approval_history). It binds the
correct authority callback itself and accepts no caller validator, preventing
private frozen-context inspection from accidentally using the less privileged
metadata callback. Inherited archive mutation/dispatch/current-capture methods
still deny. Earlier low-level callback APIs remain internal compatibility ports.

## Lock order and writer requirements

The shared configuration workflow updater now locks organization SHARE before
workflow UPDATE, matching policy writers' organization UPDATE before policy/
resource locks. This avoids the previous workflow-first versus organization-first
inversion when the new current validators inspect resource selectors. Policy
writers serialize new/missing policy rows with the existing organization lock.

Current identity/resource SHARE locks last until outer transaction completion.
Already-authorized reads may finish before a competing revocation commits;
subsequent calls reload authority. Governed PostgreSQL writers for future user/
membership/grant insertion must take the same organization-first lock, including
first inactive overrides, to fence absent-row races. They are not activated here.
Privileged direct SQL can bypass application lock protocols and is not certified.
This slice does not promise distributed fencing or recall already-returned data.

## Verification and remaining work

The v5 history reader exposes a manager-scoped period budget projection using
the existing settled-versus-booked accounting and verifying the migrated paid
request holds. This is a read port for archived evidence; live PostgreSQL
reservation and effect authority still require production integration.

Unexecuted test_postgres_current_authority.py uses real SQLite migration sources
and restricted disposable PostgreSQL, with no mock DB/identity/provider. Source
cases cover current role/membership downgrade, no-op denial, cross-department moves,
selected scope, manager restriction-only edits, exact resource/user selectors,
GitHub inheritance/inactive override, service/foreign identity denial, suspended
admin, immutable actor mapping, actual membership-lock wait before revocation,
archive resource moves, connector revocation, budget metadata and duplicate JSON.
The lock test uses the store transaction rather than the migration's advisory lock
so it observes the actual membership lock. Required CI selects the file; no run.

Remaining: current live capability/frozen ceilings and artifact-source adapters;
governed writers for all authority records; one complete production repository
backend; approved cutover/restore/key custody; broker point-of-effect fencing and
real infrastructure/security/model acceptance. No card or Epic completion is
claimed by these source-only adapters.
## Native current-policy capture continuation

`PostgresPolicyView.capture_capability_policies(organization_id, department_id)`
delegates to postgres_policy_capture on the same transaction cursor. The shared
governance.store.capture recognizes that explicit port; existing SQLite capture
is unchanged, without SQL placeholder translation or connection emulation.
Autocommit connections reject because policy locks must survive all reads until
the enclosing transaction exits.

Capture requires the view tenant to match app.current_org_id and current owned
organization/department rows. SHARE locks on organization, department and policy
rows retain the two current policy ceilings until transaction exit. Governed
policy writers already take organization UPDATE before writes; that parent mutex
also serializes the absence/first insertion case. This is a cooperating writer
contract, not general predicate locking against arbitrary SQL. UTC captured_at
comes from clock_timestamp(); strict duplicate-free JSON and existing PolicyDocument
validation apply. Missing policies retain existing virtual revision0/default
semantics. No change to current/frozen rule time or allow/deny/approval algebra.
The lock-conflict behavior follows PostgreSQL's
[row-lock contract](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS).

Caller lock order must be organization/policy scope before installation→attempt→
effect. This port must not be attached directly as an after-attempt-lock callback
without an ordered outer authority transaction. It captures metadata only: no
personal execution grant, full PostgreSQL policy-evaluator adapter, current budget/
reservation gate, credential broker, cutover or runtime wiring. Existing
PostgresAuthorizedConfiguration.capture_policies still rejects execution capture.
GitLab is not registered as an implemented capability and cannot be made executable
through imported configuration or an allow-all callback.

Unexecuted real PostgreSQL source cases cover current capture/revisions, UTC clock,
virtual policy, cross-scope/ambiguous JSON denial and a concurrent first policy
writer blocked on the parent mutex. Required CI configuration selects them, but
no test/import/database/runtime execution was performed.
