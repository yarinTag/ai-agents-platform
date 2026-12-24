# Sandboxed repository workspaces

Workflow steps that must **run or change code** get a fresh clone of one approved
GitHub repository inside a Docker sandbox. Steps that only summarize activity keep
using the API-only connector tools (`docs/connector-execution.md`) and never clone.

## Declaring a workspace step

### Deterministic scripts

Save a `type: script.run` step with a read-only repository workspace. The
`params.script` object requires `interpreter: bash|python` and a relative `path`.
It also accepts literal `args` and `success_exit_codes`, which defaults to `[0]`.
A script writes a UTF-8 JSON object to `$PLATFORM_OUTPUT_FILE`. The workflow
receives `{"exit_code": 0, "data": {…}}` after validation and container cleanup.
Downstream conditions can check `outputs.verify.exit_code` or fields under
`outputs.verify.data`. Include a nonzero status in `success_exit_codes` when that
observed exit is meant to choose a branch instead of failing the run.

Set `max_retries` (0–3), `retry_backoff_seconds` (0–60) or `allow_failure` on
a script step. A retry requires a validated unsuccessful exit and confirmed
workspace release. It opens a fresh sandbox with the original commit or
exact `git.clone` source receipt and the original pinned image, rechecking
current source grants. The script receives `PLATFORM_STEP_ATTEMPT` (1–4).
Later retry ordinals are included in the dependency-cache configuration key.
Cancellation prevents a fresh attempt during backoff. An optional script
failure permits independent branches after a confirmed exit and release;
malformed output, an uncertain sandbox exit or cleanup failure stops the run.
All five Docker retry scenarios passed on `1b586ca`, covering the original
single-workspace and checkout commit, a moved branch, optional and malformed
outputs, and source revocation during backoff.
[Required CI and runtime report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50362459235).

```yaml
steps:
  - key: verify
    type: script.run
    agent_id: release-verifier
    params:
      workspace:
        connector_id: github-main
        repository: acme/payments
        mode: read
      script:
        interpreter: python
        path: tools/check_release.py
        args: [--json]
        success_exit_codes: [0, 1]
```

The pinned sandbox image needs Python 3 and `sleep`, plus Bash for Bash steps.
The department must grant both `clone_repository` and `run_repository_script`
explicitly for the selected connector, with current policy allowing the repository.
The per-step container mounts the authorized checkout read-only, disables network
and ignores workflow secret injection. It accepts at most 24,000 bytes from a
regular output file in temporary storage. There is no model inference for a script
step. Repository and actor authority are checked before dispatch, while waiting
and before publishing the result. Live Docker acceptance remains a separate check.

### Agent workspace steps

```yaml
steps:
  - key: fix-lint
    name: Fix lint errors
    agent_id: backend-dev
    prompt: Run the linter and fix every reported error.
    params:
      workspace:
        connector_id: github-main      # a CONNECTED GitHub connector in this org
        repository: acme/payments      # must be on the connector's allowed_repos
        ref: main                      # optional branch or tag; default branch if omitted
        mode: write                    # read (default) or write
        pr_title: Fix lint errors      # optional; write mode only
```

A workspace step cannot also declare `mcp_servers` or a `channel_action`. Validation
happens when the workflow is saved and again before execution.

## Requirements (all fail closed)

| Requirement | Why |
|---|---|
| Direct API runtime provider (Anthropic/OpenAI/NVIDIA HTTP) | The Claude Code CLI runs its own shell on the host; it is refused for workspace steps. |
| Docker on a POSIX host | No temp-directory fallback exists. |
| `PLATFORM_SANDBOX_IMAGE=name@sha256:<digest>` | Only digest-pinned images run. The image must contain the toolchain and dependencies, because the container has no network. |
| Department grant `clone_repository` on the connector | Read access. A `*` grant covers it. |
| Department grant `open_pull_request` (write mode) | Must be listed **explicitly**; a `*` grant never covers repository writes. |
| Agent MCP restrictions, active initiator, budget | Same live checks as connector tools, rechecked before clone, push and PR creation. |

## Lifecycle

1. The backend checks policy, refreshes a private object cache, then creates an isolated shallow checkout on the host: no
   tags or submodules, `core.symlinks=false`, hooks disabled, system/global git
   config ignored. The token goes only in that git process's environment
   (`GIT_CONFIG_*` extra header), never in a URL, `.git/config`, the model prompt or
   the container.
2. Git metadata uses `--separate-git-dir` outside the mount, and the worktree's `.git`
   pointer is deleted. Sandboxed code cannot change the config, hooks or remotes that
   the backend's git later uses.
3. A container starts with only the worktree mounted at `/workspace/repo`:
   `--network none`, `--cap-drop ALL`, `no-new-privileges`, read-only root, 512 MB
   `/tmp` tmpfs, 256 processes, 2 GB memory, 2 CPUs, non-root user, 1-hour lifetime.
4. The Direct API worker routes **every** local tool (Bash, Read, Write, Edit, Glob,
   Grep) through `docker exec`. The host filesystem is never read or written for the
   model. The worker's own cwd is an empty directory, not the checkout. Grep uses
   POSIX ERE syntax.
5. **Read mode:** changes are discarded.
   **Write mode:** after the step completes, the backend runs `git add --all`, rejects
   changes to `.github/workflows/`, `.github/actions/` or `.gitmodules`, caps the
   change at 200 files / 50,000 lines, commits as "AI Agents Platform", and pushes to a
   new `agent/<workflow>/<execution>-<step>` branch. The push uses
   `--force-with-lease=<branch>:` (an empty lease means the branch must not exist).
   It then opens a **draft** PR. No change means no PR.
6. The container and every workspace directory are removed when the step ends
   (success, failure, timeout or cancellation). The record is marked `RELEASED`, and a
   resumed task cannot reuse it.

## Workflow settings

Machine size, the network allowlist (via an egress proxy) and secrets come from the workflow's settings. See [workflow-settings.md](workflow-settings.md). That replaces the fixed 2 CPU / 2 GB and always-no-network defaults described above; with no allowlist, the container still has no network.

## Never done

- Push to the base branch, any existing branch, or force-push.
- Merge, approve or mark a PR ready. A human reviews and merges on GitHub. Enforce
  this with branch protection on the base branch.
- Clone for summary or reporting steps, the Playground, or the CLI runtime.

## Audit

`mcp_tool_calls` rows `call_repo_<sha256(task:operation)>` record `clone_repository`
(repository, ref, resolved commit) and `open_pull_request` (branch, base, commit,
changed files, PR URL). An operation already attempted for a task is not repeated
automatically. Git output is never surfaced because it can echo remote URLs.

## Known limits and residual risk

- Pushing a branch can trigger the repository's CI on that branch, with its secrets,
  before a human looks. Agent edits to workflow files are blocked, but existing CI
  still runs agent-modified code (tests, build scripts). Use CI that does not expose
  secrets to `agent/*` branches, or require approval for those runs.
- Each workspace step gets its own isolated checkout from a freshly refreshed object cache. Steps do not share a checkout yet.
- Step runtime is still capped at 300 seconds by the workflow step runner.
- The clone happens on the host. Keep host git current, because checkout-time git
  CVEs affect any clone of untrusted repositories.
- Processes a command leaves behind inside the container survive until the
  container is removed at step end.
- The visual step editor supports connector tools, read workspace, and code changes with a required draft PR. YAML/JSON editing remains available.

No tests, builds, application startup, Docker runs or live GitHub calls were
performed for this change.

## AI creation and required PR outcomes
Create with AI can now propose a typed repository workspace with required_outcome=pull_request. The chat lists workspace operations separately from GitHub activity tools. A PR request needs clone_repository and an explicit open_pull_request department grant; a wildcard grant does not authorize publishing. Existing workflow definitions and grants are not automatically migrated.

Native step example (replace IDs with authorized values):
```yaml
key: create_pr
agent_id: <workflow-runner-id>
prompt_template: Locate the version manifest and make the requested version bump.
mcp_servers: []
params:
  required_outcome: pull_request
  workspace:
    connector_id: <github-connector-id>
    repository: <owner/repository>
    mode: write
    pr_title: Bump core plugin version
```

The backend edits in an isolated workspace and publishes a draft PR only after existing policy checks. A required PR step fails if there are no changes/no PR receipt; dependent success messages do not run. Workspace mode and pinned sandbox image are checked before any steps. Configure Docker and PLATFORM_SANDBOX_IMAGE=name@sha256:<verified-digest> on the backend before execution; this change does not install/start Docker, choose an unverified image digest or grant permissions. Configure the proxy image only if using the optional network allowlist.

Governed connector-only model steps now return a final completed/blocked envelope. Invalid or blocked outcomes fail instead of treating explanatory prose as task completion. This is separate from actual connector receipt validation. No historical results or previously sent notifications are rewritten or resent.

## Visual editing

### Branch selection and in-app PR diffs

The per-step and shared workspace editors request GitHub branches for their
selected connector, exact repository and workflow department. Suggestions
include up to 200 valid names that pass current workspace read policy. Branch
discovery requires repository-level workspace read authorization. Manual branch
or tag entry also supports refs outside the returned pages. An empty ref keeps
the workspace's default-branch behavior. Changing the connector or repository
clears the previously selected ref.

Run logs, the execution drawer and terminal approval subjects open authorized
GitHub patches in the dashboard. A completed audit or saved approval must record
both commit SHAs and the base branch. The service checks current and captured
capabilities, then compares GitHub's PR revisions with the recorded evidence
before reading patches. It checks the PR again after collection and discards
patches on any observed revision, update timestamp or file count change. Patches
may be missing for binary or large files. The dialog identifies partial results
and stale revisions. Existing GitHub links remain available for older evidence.

New repository-workspace draft publication receipts retain the bounded PR
creation revisions when GitHub confirms the exact draft number, repository,
pushed branch and head commit, and target base branch and commit. The same
audit ID can then open the pinned in-app diff with an eligible read grant.
Incomplete creation responses retain their existing publication receipt and
link without a pinned patch target.

Branch suggestions use GitHub App `Contents: read`. The PR viewer uses
`Pull requests: read`. [GitHub branch API](https://docs.github.com/en/rest/branches/branches#list-branches)
and [GitHub PR files API](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files).
Open Workflows → Edit → Visual Step & Skill Builder. Under Step execution choose Read files or Code changes → draft PR, then select the authorized GitHub connector and repository, optional base branch/tag and optional draft PR title. Write mode sets params.required_outcome=pull_request and removes incompatible per-step connector/channel scopes. The MCP selector is disabled for workspace steps. Save Changes uses the existing optimistic workflow revision contract; no run is started by the editor.

The editor shares one department-authorized catalog fetch across all step controls. Missing explicit workspace permissions disable unavailable mode choices; failed permission reads do not invent repository options. Sandbox setup warnings are configuration-only (Docker binary and pinned image syntax); no daemon, container, provider or token permissions are tested by viewing this form. Actual run-time checks remain mandatory. AI preview shows the same setup warning. No existing workflow, grant or host environment was automatically modified during implementation.

## Shared repository object cache
Repository workspaces automatically reuse a persistent backend-only Git object cache. The first run initializes an entry; later workflows in the same organization using the same connector/repository reuse downloaded objects. Every run resolves and fetches the current requested remote branch/tag using current credentials. A cache hit never bypasses permissions or allows an unavailable/deleted ref to run from stale content.

The default location is `repo_cache` beside the SQLite database (normally `poc/data/repo_cache`). Optional backend environment settings:

| Setting | Default | Meaning |
| --- | --- | --- |
| PLATFORM_REPO_CACHE_DIR | Database-adjacent repo_cache | Persistent host cache directory |
| PLATFORM_REPO_CACHE_TTL_SECONDS | 604800 | Seven idle days before lazy expiry |
| PLATFORM_REPO_CACHE_MAX_ENTRIES | 8 | Retained entries per tenant; active entries can temporarily exceed this |
| PLATFORM_REPO_CACHE_MAX_ENTRY_BYTES | 536870912 | 512MiB retained-entry threshold; larger entries are discarded after checkout |

Retention runs on cache use, not a timer. Fetch-time disk usage is not capped by these retention settings. The cache may contain private source objects, so keep its directory private to the backend user and on persistent storage if it should survive container/server replacement. The normal database-adjacent location is already covered by the repository's data-directory ignore rule.

A per-entry cross-process lock serializes refresh/materialization. Each run receives independent object files and Git metadata, without hard links, alternates or shared working directories. The container only sees its worktree. Cache eviction does not invalidate active runs, and run edits/commits never enter the cache. Each step's clone_repository audit receipt and retained workspace JSON expose hit/refreshed/retained/commit/base_branch; hit reports an existing entry, not a measured download saving. Workspace cleanup removes run-owned files while cached objects remain. No live cache warming or workflow execution was performed during implementation.

## Sandbox startup failures
The UI previously hid all Docker run errors behind a generic startup sentence. New failures now include a fixed diagnostic category, Docker exit code and a short correlation reference. The classifier distinguishes image access, architecture, workspace mounts, resources, storage, daemon and registry failures; it never returns raw stderr, secrets or private paths. Unknown failures remain explicit rather than guessing a cause. Server warnings use the same sanitized reference. Historical execution records are unchanged; no automatic retry is introduced. Source diagnostics do not establish that Docker/image startup succeeds.

## GitHub App installation credentials

Choose **GitHub App** in the connector settings and enter exact `owner/name`
repositories. The connector API stores `github_auth_mode: app` and
the selected repositories in `allowed_repos`. The server reads
`PLATFORM_GITHUB_APP_PRIVATE_PROFILES` as a JSON object keyed by organization
ID, with a nested profile per connector ID. Each profile contains a numeric
`app_id`, numeric `installation_id`, the RSA private PEM string in
`private_key`, and `repositories` mapping canonical `owner/name` strings
to numeric GitHub repository IDs. The secret belongs in deployment
configuration. The default `pat` mode continues to use the connector PAT.

The platform signs an RS256 JWT and requests an installation token from
`api.github.com` for a single numeric repository ID and only the
permissions needed by the operation. It checks the returned repository,
permissions and lifetime before dispatch. Tokens use an opaque format and
expire within one hour. A selected App mode requires a valid profile and a
confirmed token. [GitHub token documentation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)

| Operation | Requested App permissions |
| --- | --- |
| Governed checkout or remote ref read | Contents read |
| Commit, release, issue and PR activity | Contents, Issues or Pull requests read, according to the requested activity |
| PR review evidence | Pull requests, Contents, Administration, Commit statuses and Checks read |
| PR comment, review or draft publication | Pull requests write, after the platform's existing checks |
| Governed push or human-approved merge | Contents write, after the platform's existing checks |

The platform rechecks credential ownership and workflow authority around
issuance. Read clients keep a token in memory within the authorized action.
Checkout mints after acquiring the cache lock and supplies its token only to
network Git commands. App private keys stay outside workers and sandboxes.
GitHub App webhook signing is configured independently.
Live GitHub App issuance and provider actions require deployment verification.

## Multi-repository checkout steps

A deterministic `git.clone` step accepts `params.repos` with one to eight
sources. Each GitHub source specifies `alias`, `connector_id`, and
`repository` in `owner/name` form. Optional `ref` selects an exact branch or
tag. `depth` defaults to 1 and accepts 1–128. Set `single_branch: false` to
include up to 32 advertised branch heads in the host fetch. `sparse_paths`
selects literal files and directories for materialization. [Git fetch reference](https://git-scm.com/docs/git-fetch)

The engine authorizes every declared repository before work starts. Up to
four checkouts run in parallel. A successful step records a JSON receipt
under `repositories`, keyed by alias and containing the repository name,
requested ref, resolved branch and commit. Temporary source trees are
removed after the step. Git metadata and credentials stay outside the
sandbox. Selected symlinks, undeclared Git links, ambiguous paths and
oversized trees fail the step. Sparse materialization includes only the
selected paths.

A dependent `script.run` step can use
`checkout_sources: {step: checkout, repository: app}` in place of its
single-repository `workspace`. The script path is relative to that alias.
The backend rechecks both steps and materializes the saved commits in
`/workspace/<alias>`. The mount is read-only and the script receives its
usual `PLATFORM_OUTPUT_FILE`. Its container has no network or workflow
secrets. Cleanup uses the existing container receipt.

GitHub checkout requires a POSIX host for the object cache. Script
execution requires Docker.

### Governed submodules

Set `submodules: true` on the parent and map each selected Git link path to
a separate entry in `params.repos` through `submodule_paths`. For example, use
`submodule_paths: {"vendor/library": library}` to bind `vendor/library` to
the declared `library` alias. Each child uses its own configured connector
and repository permissions. The child takes its exact commit from the parent
tree. Nested bindings are allowed and must form a forest within the eight-source
limit. A child alias has one parent and no separate branch or tag.

The server uses the workflow's declared destinations. Remote URLs and commands
in `.gitmodules` have no role in checkout. An undeclared selected link,
overlapping path, missing binding, cycle or changed commit aborts the checkout.
Receipts preserve the path and commit of each link and verify it on replay.
Scripts address a top-level repository alias and see the children at their
declared relative paths. [Git submodule reference](https://git-scm.com/docs/gitsubmodules)

### GitLab project snapshots

Set `PLATFORM_WORKFLOW_GITLAB_CHECKOUTS=1` to admit GitLab sources. Set
`PLATFORM_GITLAB_CHECKOUT_PROFILES` to a JSON object keyed by organization ID,
then connector ID. Each profile has `connection` with root HTTPS `server`
and explicit `ca_pem`, and `projects` keyed by decimal project ID. A project
entry contains the canonical `repository` namespace and a `token` authorized
to read it. List the exact namespaces in the connector's `allowed_repos`.
Deployment credentials stay on the host.

Use `provider: gitlab`, `project_id`, the full `repository` namespace and an
explicit `ref` in the source. GitLab supplies an API snapshot of one pinned
tree using depth 1. `sparse_paths` selects the blobs retrieved from that tree.
GitLab and GitHub sources can share one checkout step. The department must
explicitly grant `clone_repository` and, for script consumers,
`run_repository_script`. Each operation also applies the captured and
current capability policies.

The server verifies the numeric project and namespace, resolves the ref to a
commit, checks the bounded tree and verifies each selected blob against its
Git object ID. Consumer receipts bind the commit to the configured connector,
project, origin and CA. During replay the provider must resolve the same
commit. A changed origin or CA invalidates the receipt.
[GitLab repository API](https://docs.gitlab.com/api/repositories/)

### Encrypted dependency cache

Set the host's `PLATFORM_REPO_DEPS_CACHE_KEY` to base64-encoded 32 random
bytes. Opt in on a `script.run` step with
`dependency_cache: {kind: npm}` or `dependency_cache: {kind: python}` under
`params.script`. The default lockfile is `package-lock.json` for npm and
`requirements.txt` for Python. Set `lockfile` to an ordinary relative
path for a different lockfile in the script's selected repository.

The script receives `PLATFORM_DEPENDENCIES_DIR` under
`/tmp/platform-dependencies/` and `PLATFORM_DEPENDENCY_CACHE_HIT` as
`0` or `1`. npm uses the `node_modules` directory and receives a
`NODE_PATH` pointing to it. Python uses `.venv`. Create virtual environments
with `python -m venv --copies` so the archived interpreter is a regular file,
and install the locked wheels using the pinned image's compatible interpreter.
The environment can run its own interpreter and load native modules after
restore. The script owns dependency installation
on a miss and can use packages available in its pinned image or checked
out sources. The script container runs without network or workflow secrets.
Every `script.run` sandbox has a distinct owner-private 512 MiB executable
tmpfs at `/tmp/platform-dependencies`. The ordinary 512 MiB `/tmp` remains
noexec. Both mounts use nosuid and nodev; the container's configured memory
and CPU limits still apply. Other repository workspace modes receive only
their original scratch mount.

Ordinary repository workflows allocate a temporary tracking directory for the
execution and use the governed step-specific containers for actual work.
When no explicit legacy source workspace is supplied, the execution skips
the extra idle Docker container and daemon probe. The step's image, workspace
receipts, limits and cleanup requirements continue to govern execution.

The cache is scoped to the organization, department, workflow revision and
step, with the saved source commits, image digest, script configuration,
host architecture and lockfile SHA-256 in the identity. Records use
AES-256-GCM. Entries expire seven days after publication. Publication prunes
expired entries and keeps up to eight per workflow. A cache hit restores a
private copy and skips re-exporting it. Script changes to that copy last only
for that run.
The host hashes the selected lockfile through the owned checkout. The container
rechecks the digest on its read-only mount before restoring the archive and
before launching repository code. The check runs within those operations.
Each archive is limited to 128 MiB and 25,000 entries. Ciphertext is stored
beside the platform database under `repo_dependency_cache/`. The host authenticates
the archive before sending any bytes. The container prefetches the bounded pipe
into a four-block queue (256 KiB per block) while extracting earlier bytes.
It exposes the dependency directory after EOF, format, path and link validation
and waits for the input reader to settle before executing the script. Publication
requires a successful task receipt, confirmed container cleanup and current
authority. [Authenticated encryption reference](https://cryptography.io/en/stable/hazmat/primitives/aead/)

The Docker CI benchmark installs a pinned Python application dependency set
into a virtual environment. The JUnit report compares three runs with caching
disabled and three cold/warm cache pairs. It records checkout and policy,
container start, installation, script execution, cache preparation and export,
cleanup, publication and total workflow time. Installation is included in the
script duration. A cold cache run also includes publishing the initial archive.
The npm Docker check vendors tarballs pinned by the dashboard lockfile and
performs `npm ci --offline --ignore-scripts` in a writable prefix whose
`node_modules` directory is the cache target. A second run resolves the same
packages through `NODE_PATH`. A changed lockfile forces an installation.
The native-dependency trial uses a pinned better-sqlite3 source package and
the pinned Node image's toolchain and headers. It compiles inside the
networkless sandbox, removes compiler intermediates, queries SQLite through
the installed binding, and verifies the same binary digest on warm runs.
This measures repeated native-build workloads alongside the offline
dashboard and small package trials.
Periodic script authorization now reads the current task, workflow revision,
personal initiator, connector grants, department budget and capability layers
within one fresh read-only SQLite transaction. Reusing row mappings and
transaction-local memoization reduces repeated connection and policy-read
overhead. The view is closed before external I/O, and the next periodic check
opens a new source-authorized transaction. Missing operation metadata is denied.
A paired Windows Python 3.14 SQLite microbenchmark with three alternating
five-check samples measured median 818.63 ms with independent reads and
25.55 ms with the shared transaction (96.88% reduction in the authorization
path). This excludes Docker execution and dependency extraction.
The dashboard Docker benchmark compares both authorization strategies on
the same cache entry.

The npm benchmark records each run's checkout and policy, container start,
cache preparation, script, publication and cleanup times where applicable.
For warm runs, it also measures when the host has handed the archive to the
Docker CLI pipe. Input transfer and extraction can overlap. In a paired
dashboard trial (CI run 49176620821), changing the Linux pipe from 64 KiB to
256 KiB moved the median input boundary from 2.80 s to 2.75 s, while the full
workflow went from 5.04 s to 5.15 s. The default pipe is used.
The dashboard benchmark also alternates the prefetch reader and sequential
input against the exact same cached archive on the same Docker host.
In runtime CI run 50252319340 the median dashboard warm run fell from
6.41 s with sequential input to 5.90 s with prefetch (7.99%). The median
archive-input boundary fell from 3.78 s to 2.76 s (27.1%), and the median
uncached run took 8.71 s. The prefetched warm run reduced that uncached time
by 32.30%. The encrypted entry was 77.2 MB.
[Paired runtime CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50252319340)

A subsequent same-host dashboard trial used identical sources, image and
script with independently scoped gzip level-1 and level-6 archives. Three
alternating warm samples and one cold sample per level gave:

| Compression | Encrypted archive | Cold workflow | Median warm workflow | Median archive input |
| --- | ---: | ---: | ---: | ---: |
| Level 1 | 78.65 MB | 12.82 s | 4.66 s | 2.31 s |
| Level 6 | 68.17 MB | 17.96 s | 4.54 s | 2.04 s |

Level 6 reduced archive size by 13.3% and median warm workflow time by
2.54%, while the cold archive export increased from 5.00 s to 10.22 s.
Level 1 remains the default to keep initial publication fast.
[Compression runtime CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/50366274698)

The runtime CI report for commit `b818838` measured these median total
workflow times across three runs per mode. The baseline disables dependency
caching. The npm baseline uses the vendored, offline tarballs.

| Fixture | Cache disabled | Warm cache | Time reduction |
| --- | ---: | ---: | ---: |
| Python virtual environment | 2.76 s | 1.97 s | 28.52% |
| Small npm lockfile | 1.39 s | 1.24 s | 11.27% |
| Dashboard npm lockfile | 5.49 s | 4.21 s | 23.41% |

Warm dashboard runs reached the archive input boundary in about 2.25 s.
That interval includes host-side preparation, Docker transfer, and any waiting
for the extracting process.
[Runtime CI report](https://github.com/yarinTag/ai-agents-platform/actions/runs/49216985272)

The executable dependency mount acceptance at commit `33ba13a` measured
three uncached and three warm samples per fixture. The Python case executed
its copied virtual-environment interpreter. The native case compiled
better-sqlite3 from its locked source with the pinned Node image, verified
the private mount and loaded the same cached native binding to query SQLite.

| Fixture | Cache disabled | Warm cache | Time reduction |
| --- | ---: | ---: | ---: |
| Python virtual environment | 3.19 s | 2.15 s | 32.49% |
| Small npm lockfile | 1.49 s | 1.33 s | 11.22% |
| Dashboard npm lockfile | 4.97 s | 3.72 s | 25.04% |
| Native npm build | 66.64 s | 1.89 s | 97.16% |

The native build exceeds the 70–90% repeated-workflow target. The lighter
fixtures have a smaller installation cost and remain below that target;
performance depends on the dependency set and the fixed workflow overhead.
The native encrypted entry was 4.81 MB, with a cold cached run of 67.38 s.
[Runtime and native-cache CI reports](https://github.com/yarinTag/ai-agents-platform/actions/runs/50256562979)


A local Windows archive-only experiment used the installed dashboard npm
dependency tree and the same cache-worker gzip archive of 58,309,225
bytes. Three alternating restore samples compared the existing sequential
decompressor with an experimental bounded expanded-byte prefetcher. Median
extraction was 9.636 s versus 9.402 s (2.43% reduction), with one expanded-byte
sample taking 11.407 s. No expanded-byte prefetch change was adopted on this
evidence. This host filesystem microbenchmark excludes Docker transport,
authorization, checkout and script execution.
