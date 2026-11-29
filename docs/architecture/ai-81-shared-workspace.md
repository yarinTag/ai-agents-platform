# AI-81 Shared GitHub workspace authoring contract

The version 1 declaration is an explicit opt-in to an execution-owned GitHub
workspace. It is stored in the existing workflow definition and revision
snapshot. JSON and YAML conversion preserve the declaration and role parameters.

```yaml
name: Edit, verify and publish
shared_workspace:
  version: 1
  connector_id: github-connector-id
  repository: owner/repository
  ref: main
steps:
  - key: edit
    agent_id: workflow-agent
    prompt_template: Apply the requested code change.
    params:
      execution_backend: claude_code
      shared_workspace: {role: edit}
  - key: verify
    agent_id: workflow-agent
    depends_on: [edit]
    prompt_template: Verify the changed files against the acceptance criteria.
    params:
      execution_backend: direct_api
      shared_workspace: {role: verify, source_step: edit}
  - key: publish
    agent_id: workflow-agent
    depends_on: [verify]
    params:
      shared_workspace: {role: publish}
```

The root object accepts only integer `version: 1`, `connector_id`, exact
`owner/repo` `repository`, and optional `ref` using existing repository-workspace
ref syntax. An omitted or null ref selects the repository default when the
future coordinator resolves it. A null declaration is invalid. Every verifier
is required and names the single editor as its source. It must depend on the
editor, and the single publisher must depend on all verifiers, transitively
through `depends_on` or `flow`. Required workspace roles cannot be conditional.
A failed check stops this publication path.
Submit a new run for revisions that require another edit. Existing retry policy
does not authorize reusing a verification receipt.

Participating edit and verify steps resolve the workflow backend default plus
the existing step override to `direct_api` or `claude_code`. Publish is a
deterministic server action with no step backend override. Legacy per-step
workspaces cannot mix with shared mode. Participating steps cannot combine their
roles with connector tools, channel actions, inline approval actions, legacy
required outcomes, or automatic reviewers.

A verifier can instead declare `command` inside its shared role, for example
`command: [python, -m, pytest, -p, "no:cacheprovider"]`. This is a
server-owned check with no execution-backend override. It runs saved argv in
the digest-pinned repository sandbox against a read-only disposable copy,
with a writable temporary directory and no network. The selected image must
already contain the test tools and dependencies. The receipt records the
observed process exit. Command stdout and stderr are not collected.

Workflow create and update check that the selected connector is connected and
belongs to the workflow organization, the exact repository is on its allowlist,
and the workflow department has active clone and explicit publish access.
Changing departments also rechecks the saved shared target. This is an
authoring availability check and supplies no execution authority.

| Error prefix | Meaning |
| --- | --- |
| `SHARED_WORKSPACE_SCHEMA` | Malformed declaration or role |
| `SHARED_WORKSPACE_CONFLICT` | Incompatible legacy workspace or step action |
| `SHARED_WORKSPACE_BACKEND` | Unsupported backend or a publish override |
| `SHARED_WORKSPACE_DAG` | Missing roles or ambiguous revision dependencies |
| `SHARED_WORKSPACE_TARGET` | Target unavailable to the workflow scope (HTTP 422) |
| `SHARED_WORKSPACE_PLAYGROUND` | Tool-free Playground admission denied (HTTP 422) |
| `SHARED_WORKSPACE_UNAVAILABLE` | Runtime admission denied until the owning lifecycle and publication gates exist |

## Execution authority required before enabling shared mode

- Prepare must bind current organization, department, initiator, workflow
  revision, exact connector and repository, and current GitHub credential to the
  pinned base commit. Capture the capability policy ceiling for the run and
  intersect it with current access at each later boundary.
- Edit and verify must recheck the active execution, exact step and attempt,
  agent and department access, repository and credential scope, lease or
  revision identity, and budget before exposing files or admitting agent
  activity. Revocation fences further activity and prevents publication.
- Publish must recheck the frozen and current explicit publication grant and
  required approval for the exact verified revision. External effects use a
  durable intent and separately recorded evidence for the push and Draft PR.
- Reconciliation must bind the original intent, head repository, branch,
  commit, and target base, use currently authorized read access, and require
  fresh publication authority for any further write. Ambiguity cannot advance
  the execution to success.

The engine accepts an explicitly injected `shared_workspace_controller` for
the same database. It requires the opt-in schema to be installed separately.
It captures the policy before dispatch, checks every shared role's repository
authority, and executes shared DAG stages in dependency order one step at a
time. It fences and releases the workspace on exit and requires a confirmed
Draft PR receipt for a completed run. The backend assembly supplies the
controller only for explicit pilot or drain mode with valid local
configuration. The default is off. See [pilot operation](ai-86-shared-workspace-pilot.md).

The injected path accepts Claude Code and Direct API for edit and verify,
and saved commands for deterministic verification. Direct API keeps model
inference in the existing platform worker and sends file tools to the isolated
repository container. It verifies the worker exit and container removal
before accepting the result. Pilot verification is still open. External
source workspace inputs remain outside shared mode.

An optional `approval_step` on the publisher names an independent DAG
approval barrier that depends on every verifier and feeds the publisher.
The saved checkpoint binds repository and connector, base branch/commit,
generation/digest and the exact passing verifier receipts. The owning host
retains the workspace while waiting. The same revision and a current
eligible approval quorum are required before each mutation. Rejection and
expiry allow the owning approval worker to release an idle workspace.

## Execution visibility (AI-85)

The scoped execution detail API projects optional `shared_workspace` evidence
after execution authorization. It shows the repository, lifecycle state,
pinned base, current generation and digest, latest receipt per verification
step, and the matching publication journal stage and canonical PR evidence.
The projection excludes host paths, attempt IDs, runtime credentials, private
file content and verifier log excerpts. The shared detail response suppresses
the legacy sandbox path. Evidence remains readable after checkout release.
The dashboard treats in-flight effects on ended runs as unknown and shows a
link only for a confirmed Draft PR.

An explicit activation update rechecks the saved target with current grants even when the definition is omitted. Revocation blocks activation with SHARED_WORKSPACE_TARGET. Deactivation remains available. The core backend CI suite exercises authoring via FastAPI and records changes in real SQLite revision history.
