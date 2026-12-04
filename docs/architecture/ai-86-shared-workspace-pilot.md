# AI-86 and AI-89 shared workspace pilot

## Current evidence

The feature has a source implementation. The default server mode is `off`.
The CI suites cover isolated HTTP, SQLite, and Git contracts and an offline
Docker check of the official SDK wheel and bundled native CLI. No deployment,
pilot schema installation, inference, or GitHub mutation was performed for this pilot. A live acceptance record is required
before treating the feature as production-ready.

## Ticket acceptance status

The entries below identify source or CI evidence and the acceptance proof still needed for a live pilot.

| Ticket | Source evidence | Acceptance proof still required |
| --- | --- | --- |
| AI-81 | Workflow schema, editor/verify/publish dependency checks, scoped authoring, contract cases | Covered in backend core CI via real HTTP, SQLite history, and preflight contract tests |
| AI-82 | Run owner, checkout and writer journal, ownership and recovery cases | Demonstrate concurrent isolated checkouts, exact editor identity, cancellation and cleanup on the owning Linux host |
| AI-83 | Raw pinned base, canonical tree capture, checked verifier copies and receipt generations | Demonstrate actual verifier process exit, frozen-content equality and no effect from modifications to the verifier copy |
| AI-84 | Raw Git commit builder, approval binding, push/PR journal and scoped reconciliation | Compare a real Draft PR head tree with checked bytes; exercise lost responses and prove they yield no repeated mutations |
| AI-85 | Visual and YAML fields, detail projection and recovery controls, English/Hebrew strings | Typecheck and render both locales; exercise authorization and display of actual recorded states |
| AI-86 | Opt-in assembly, installer and operator recovery procedure | Exercise the release matrix below and record the exact host/image/schema configuration and observed outcomes |
| AI-87 | Bundled SDK/CLI pin, session-init evidence, credential broker and exact Docker exit checks | Observe the CLI launched by the SDK in Docker and a brokered model request with usage |
| AI-88 | Generation-bound editor/verifier mounts and runtime dispatch for both engines | Exercise mixed per-step execution and show failed or revoked tasks cannot progress to publication |
| AI-89 | Pilot acceptance procedure | Capture one end-to-end disposable GitHub run and its fault/recovery evidence through normal entry points |

Leave the pilot off until the live checks are authorized and their results are recorded. The hosted image check uses no provider credentials and does not start an inference session.

## Authorized deployment procedure

Use a native Linux server and its local Docker daemon. The database and
workspace root belong to the same installation, on storage available to that
server. Assign a stable host ID that is unique among servers which may claim
work in the installation. Prepare an existing canonical absolute directory
owned by the application UID and mode 0700. Use the same directory and host
ID when restarting the server, including while an approval is waiting.

After configuration and backup approval, run the installer from the project
root against the intended existing SQLite file. No application imports or
startup are needed by the installer.

```sh
python3 poc/install_shared_workspace.py /absolute/path/to/platform.db --apply
python3 poc/install_shared_workspace.py /absolute/path/to/platform.db
```

The first command applies the opt-in tables. The second uses SQLite read-only
mode and checks the layout. Application startup only checks the installed
layout. A malformed configuration disables shared workspace admission and
logs the reason, while ordinary workflows use their existing runtime.

Set the following environment variables on the owning server only.

| Variable | Value |
| --- | --- |
| `PLATFORM_SHARED_WORKSPACE_MODE` | `pilot` admits new runs and approved continuations, `drain` admits approved continuations only, `off` is the default |
| `PLATFORM_SHARED_WORKSPACE_HOST_ID` | Stable server identifier, up to 64 ASCII letters, digits, periods, underscores and hyphens, starting with a letter or digit |
| `PLATFORM_SHARED_WORKSPACE_ROOT` | Existing canonical absolute private directory |
| `DOCKER_HOST` | Explicit local Unix socket, for example `unix:///var/run/docker.sock`. Leave `DOCKER_CONTEXT` unset. |
| `PLATFORM_ENABLE_CLAUDE_SDK` | `true` for Claude Code pilot steps |
| `PLATFORM_CLAUDE_SDK_IMAGE` | Preloaded digest-pinned hosted image containing the pinned Agent SDK and bundled Claude Code CLI |
| `PLATFORM_SANDBOX_IMAGE` | Preloaded digest-pinned image containing the configured verification tools or Direct API repository tools |

Keep the pilot on a disposable GitHub repository and use a scoped connector
and enabled agents. Grant clone and explicit Draft PR publication. Grant
`list_pull_requests` for the publisher only where PR reconciliation is
required. Configure the organization's Anthropic credential, permitted model
and explicit pricing using the existing hosted configuration. Enable
independent approval when policy requires it.

## Acceptance evidence

| Scenario | Evidence to retain |
| --- | --- |
| Claude Code edits and a deterministic command verifies the revision | Hosted SDK init event with SDK/CLI/image identities; broker usage; succeeded edit; pinned base; frozen digest; check exit code 0; canonical Draft PR and exact head SHA |
| Different backend on another eligible step | Persisted per-step engine selection, verified Direct API tool isolation, identical frozen revision identity through verification |
| Failed check or stale approval | No outbound dispatch journal transition; specific check/approval failure; cleanup or explicit hold |
| Revoked connector, agent or provider access | Failure at the next governed boundary and no new outbound mutation after denial |
| Duplicate worker, cross-tenant access and two concurrent runs | One owner per execution, no cross-run files or evidence, one remote branch and Draft PR per successful run |
| Cancellation, termination timeout and restart | Exact worker cleanup or durably fenced ownership; no observed background writer after release |
| Push response or PR-create response lost | In-flight evidence retained; read reconciliation proves the exact head/PR or retains the uncertainty; no redispatch |
| Existing per-step workspace | Existing checkout and publication behavior through its unchanged entry points |
| Workflow builder and logs | Saved and reopened role/target/backend/approval configuration, scoped receipt projection, expected English and Hebrew render |

Capture the exact checked file manifest and compare it to the GitHub commit
tree. A PR URL, a successful model result, or a branch name alone cannot
establish that the tested content was published.

## Stop and recovery

Set mode to `drain` and restart the owning server to stop admitting new
shared work while retaining approval continuations and rejected/expired
approval cleanup. Record any already-running attempt before restart. If its
worker cannot be independently proven stopped, retain its fence and files
until operator reconciliation. Set mode to `off` after the drain if no
controller is needed. The durable rows remain available to scoped run logs.

For an uncertain push or PR, preserve the journal and observe GitHub using
the exact stored repository, branch, commit and publication marker. A
personal department manager can select **Check GitHub outcome** in the logs
of a failed or cancelled execution on the owning server. The operation
records the actor and independently verifies the remote state. A confirmed
push after a failed run remains push evidence and does not dispatch a PR.
For an interrupted host run, a personal department manager can select
**Recover interrupted workspace** in Workflow Logs or call
`POST /api/v1/workflows/executions/{execution_id}/shared-workspace/recover`
on the owning server. The operation acquires the run-wide owner lock
without waiting, checks the durable owner, and marks an interrupted
`RUNNING` execution failed before retiring its journaled resources. An
active owner, wrong host, or unresolved Docker creation returns conflict.
The action also works for a durable admission that failed before a checkout
was created. The completion timestamp suppresses the action after recovery.
Missing remote evidence is never permission to retry
the mutation. Do not remove private checkout or lock directories while
a worker or an outstanding container creation may still own them.
