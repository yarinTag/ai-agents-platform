# GitHub automation

## Gemini PR reviews
.gemini/config.yaml enables automatic summaries and reviews for non-draft PRs.
There is no Claude review workflow or Claude credential requirement.
The Gemini GitHub App already includes this repository. Historical reviews in
Law-Firm-server PR16 were posted March 20, 2026; they do not prove current service
availability. Google sunset the consumer GitHub review service July 17, 2026.
Current setup requires the Google Cloud connection and its billing/Secret Manager
prerequisites. No review has yet verified this repository's activation.

## Required checks and execution boundaries
`workflows/ci.yml` runs on pull requests, main/master pushes, v-prefixed tag pushes and manual dispatch. Read-only GitHub permissions, disabled checkout credential persistence, job deadlines
and fail-fast:false preserve independent failure evidence. No production secrets, cloud
credentials, provider keys or live notification destinations are supplied. Python uses 3.11,
frozen uv.lock with the dev extra and --no-install-project. All backend tests use --noconftest
to avoid the shared default-database reset hook. Each matrix job has its own disposable runner.

Backend tests are selected explicitly after source review:
- core: workflow_revisions, workflow_origin, workflow_playground, direct_reasoning,
  direct_pricing, repo_cache (six test_*.py files).
- security: organization_provider_credentials, connector_execution_security, workflow_chat,
  workflow_pr_authoring (four files).
- runtime: execution_backends, claude_hosted, completion_validation, sandbox_diagnostics,
  direct_runtime, workflow_notification_modes (six files).

Real SQLite, local Git/files, FastAPI/JWT and local Unix HTTP contracts are used. Hosted SDK
contracts do not start the SDK or Docker or call a provider. Other unreviewed legacy suites
remain outside CI; this is not full-system or live integration coverage. JUnit artifacts have
unique per-suite names and 14-day retention, uploaded even on test failure.

Dashboard checks use Node22/npm ci, named lint/TypeScript/unit-test/build steps. All
`tests/*.test.mjs` files run, rather than only one named file. Build does not replace tsc.
Container build validates API/worker/dashboard images without login or publishing on PRs
and non-publishing manual runs. CI required aggregates Image plan, all backend suites,
dashboard and the applicable build checks; failures/cancellations/unexpected skips fail it.
Publish runs skip build-only checks because the gated publishing job builds each image once.
The image matrix is defined once in Image plan and shared by build/publish jobs.

## Immutable Actions and updates
All external uses references are pinned to full commit hashes with readable version comments.
Dependabot checks github-actions weekly and opens reviewable update PRs; no automatic merge.
Pinned commits were resolved from the upstream GitHub API. No untrusted PR text is interpolated
into shell or script source. The matrix test list is passed as environment data.

## Unified image publishing
ci.yml owns checking, building and publishing; images.yml is removed. A main/master or
v* tag push runs tests once and publishes only after CI required succeeds. Manual dispatch
builds without publishing by default; publish=true opts in only on main/master or v* refs.
Other refs cannot publish, even with that flag. PR code never runs in a packages:write job.
Only Publish image receives packages:write and GHCR login; read-only Container build
uses push:false and pr-* cache scopes. Publishing uses separate component cache scopes.
Images retain lowercase ghcr.io/<owner>/<repository>-<component> names, sha-<fullcommit>,
branch/tag tags and no implicit latest. Tests do not run twice on master anymore.
New PR runs cancel older runs for the same PR; publishing runs are not cancelled mid-push.
No deployment or automatic merge is configured.

## PR labeling
pr-labels.yml uses pull_request_target opened/reopened/synchronize/edited/ready_for_review.
It reads current metadata/files through GitHub API, never checks out or executes PR content.
Only it receives issues:write and pull-requests:write. Missing managed labels are created;
managed area/type labels are synchronized while unrelated labels remain. Areas: backend,
frontend, tests, docs, ci, infrastructure, dependencies. Types use conventional PR titles.
Renames consider old/new paths. Labels can run during merge conflicts; pull_request CI cannot.

## Merge enforcement limitation
The private repository's current plan returns HTTP403 for both branch protection and rulesets.
CI required is a reporting/publishing gate, not an enforceable merge restriction on this plan.
After upgrading, require CI required with an up-to-date branch and pull-request-only changes,
apply restrictions to administrators, prohibit force pushes/deletion, and configure appropriate
review requirements. Preserve existing rules when applying protection. Do not claim labels,
CODEOWNERS or an Actions workflow can substitute for server-enforced branch protection.

## Verification
CI hardening is verified on GitHub in the organization runtime PR. No local model calls,
application startup, Docker execution or local test/build/lint/typecheck is performed.

## Master Actions synchronization
Master now owns the hardened workflow baseline and runs 11 backend files available there.
This branch preserves all 16 contracts because its five feature-specific files are present.
The November5 master synchronization includes the merged frontend tests from PR #24
and the unified ci.yml publishing path. This PR retains its 16 backend contract files;
images.yml stays deleted. Feature-specific Anthropic Message Threads documentation is
preserved alongside master frontend-test guidance. Syncing master does not merge this PR.


The security matrix now additionally selects test_access_policy.py, test_access_lab_setup.py and
test_skill_connections.py (19 backend files total on this branch). They use actual temporary SQLite,
FastAPI/JWT, Markdown/JSON inputs and private filesystem fixtures, without application lifespan,
provider calls or live messages. Existing current-identity fixtures are aligned with DB-backed scope.
No CI dispatch or local test/build/typecheck/lint was performed in this task.


Security CI additionally runs test_workflow_pr_approvals.py: pure PR projection/configuration and real temporary SQLite/FastAPI approval ownership/roles/expiry/write-grant contracts. No provider network or model calls. Local execution remains restricted.


The backend matrix adds suite=api, running run_api_audit.py in a disposable source snapshot with the no-network/no-child-process guard and runtime disabled. Its reviewed HTTP selection uses temporary SQLite/real FastAPI/JWT and produces JUnit/summary artifacts under RUNNER_TEMP. Existing core/security/runtime suites are unchanged. The existing backend aggregate includes the new matrix member, so API failures fail CI required.

AI-28 adds signed Telegram and Slack webhook ingress contracts to the isolated API suite. Tests use temporary SQLite and exercise persisted deduplication and retry state without contacting a provider.

AI-46 security CI also selects test_channel_ingress_api.py for verified ingress, channel trigger and approval callback contracts on temporary SQLite/FastAPI, without sending live provider actions.

Security CI includes the real SQLite/FastAPI relevance admission, deduplication and capacity contracts.

Telegram-only acceptance CI additionally selects test_telegram_acceptance.py and
test_telegram_trigger_acceptance.py. Actual temporary SQLite/FastAPI and the real
workflow engine verify negative actors/scopes, rejection/expiry, restart fencing,
concurrent callbacks, preview, deterministic trigger dispatch, bot/unlinked exclusion,
capacity and post-reservation policy checks. No Telegram credentials or model calls.

Security CI additionally selects test_approval_modes.py: actual SQLite/FastAPI/engine
checkpoint mode compatibility, authority and protected-write fencing without live
Telegram, model credentials or application lifespan.


Security CI selects test_scoped_ingress_claim.py to ensure exact-event claims and scoped maintenance/consumer processing never advance unrelated pending work. These contracts use actual temporary SQLite/FastAPI with no provider or model calls.


## PostgreSQL acceptance CI
PostgreSQL persistence contracts is a required CI job, using an isolated postgres:17 service and disposable runner_ci NOSUPERUSER/NOBYPASSRLS role with namespace-creation rights only in its test database. It installs the locked postgres extra and runs runner/configuration/execution migration suites with --noconftest. RUNNER_TEST_REQUIRE_RLS=1 forbids missing DSN/dependency or privileged-role evidence. Empty/skipped JUnit evidence fails; CI required includes this job. No production credentials, migrations, provider calls or application workers.


## PostgreSQL operation-intent journal
The required PostgreSQL job also selects test_runner_postgres_operations.py; no skip or privileged-role acceptance is allowed.

AI-55/56 additionally selects test_runner_postgres_cleanup.py in the same required
PostgreSQL job. It uses the existing real disposable server and restricted role for
cleanup intent/revocation atomicity, tenant RLS, concurrency and uncertainty contracts.
Existing skip rejection and CI required aggregation apply to the new file.

AI-56 PostgreSQL CI also runs test_runner_kubernetes_cleanup.py against a real
disposable kind cluster named ai56-cleanup. kind v0.31.0 is verified by its pinned
SHA-256; the Kubernetes 1.35 node image uses the release-published immutable digest.
RUNNER_TEST_REQUIRE_KUBERNETES=1, explicit temporary kubeconfig and disposable
cluster acknowledgement fail closed. Test Jobs are suspended and run no agent
image. Existing no-skip/JUnit aggregation covers these cases. Always-run teardown
deletes only the named CI cluster. No production kubeconfig or provider credentials
are used, and this API acceptance does not certify Kata/Cilium isolation.

The core backend suite runs AI-81 shared workspace definition tests and HTTP authoring regressions using the real FastAPI router and SQLite revision history.

Backend core CI runs the shared-workspace real Git, SQLite, POSIX run lock, revision-bound approval and reconciliation admission suites alongside authoring. It requires no live provider or Docker socket.

The required Hosted Claude SDK and CLI job builds the existing hosted Dockerfile from a digest-pinned Python image and runs the production bundled CLI version check with networking disabled. It uses no deployment or provider credentials and publishes no image.
