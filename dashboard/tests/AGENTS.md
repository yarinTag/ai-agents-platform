# Dashboard logic tests

The shared Chromium request classifier routes /api/v1/ on both the preview
origin and the development API origin to the test backend. Navigation and
assets stay on preview. Unrelated origins remain blocked. The metrics journey
uses the same classifier. See isolatedBrowserContext.test.mjs.

The Workflow Logs Chromium test loads redacted tool output from historical events and exercises forward and backward paging.
It verifies actual computed syntax colors in assistant Markdown at completion
and the same code fence after page reload.
It checks the finalized observed reasoning duration survives reload and the
Read/Edit cards render their distinct decorative icons.
The authoring journey exercises both ordinary Direct and read-only script
retry controls, including localized script-specific help and saved YAML.

`toolTimeline.test.mjs` checks exact IDs for interleaved same-name tools,
attachment of connector evidence, and partial or ambiguous history.

`runtimeMarkdown.test.mjs` renders real React markup to exercise GitHub-flavored
Markdown, right-to-left text, credential-free links, raw HTML rejection,
image alt text, scoped footnotes and literal structured output detection.
It checks labeled syntax tokens, escaped highlighted markup, unknown and
unlabeled languages, and the per-fence and per-message highlight budgets.

`taskTraceFrames.test.mjs` verifies cursor continuity across hidden events,
task identity checks, reset and denial handling, split UTF-8 and CRLF,
and cancellation while a stream read is pending.

Role cases additionally cover undefined legacy params and verify-to-edit transitions.

sharedWorkspaceDefinition.test.mjs covers saved-role reselection, verifier and
approval field retention, role transitions, explicit backend preservation when
removing a role or disabling shared mode, input immutability and legacy no-ops.
The existing Dashboard CI test glob selects these cases. No local runtime checks
were executed for this AI-85 change.

## Runner and boundaries
Run with Node22 and locked npm dependencies: npm test from dashboard.
The script uses Node's built-in test runner and native TypeScript stripping; tests import
real .ts modules directly. No new test framework, browser shim, HTTP server, API credentials,
model inference or external API calls are required. AxiosError values are real error objects
used to check presentation logic; they are not network transports. Fixtures are plain inputs,
not replacement database/API implementations. Runtime verification remains GitHub-only.

## Coverage map
- workflowDefinitions: root/middle/last deletion, fan-in/fan-out dependency reconnection,
  deduplication, legacy step IDs, no self-dependencies, flow-edge cleanup, unknown-field
  preservation, missing IDs and invalid JSON/steps.
- workflowSettingsRules: secret name length/format/reserved environment names, UTF-8 byte
  boundaries, Secrets Manager ARN validation, host allowlist normalization/exact validation,
  model-default roundtrips, memory/time presentation and secret-safe API error projection.
- workflowCosts: unavailable/partial/free/no-usage/reported/estimated prices, explicit zero,
  sub-micro-dollar display, reference estimates and unknown-event parsing.
- mcpResources: exact provider/ID selection, array/legacy channel IDs, malformed values,
  stable deduplication and no fabricated destinations or input mutation.
- workflowSkills: shared/legacy skill promotion, stable ordering, first-selection metadata
  precedence and immutable-input handling.
- requestCache: pending request sharing, retry, force refresh, invalidation, bounded eviction,
  organization-key separation, late success/rejection races and synchronous loader errors.
- resourceLoading: success-empty versus failure, no state overwrite on failure, containment of
  application errors and independent partial resource loading.
- modelPresentation: context-window boundaries, tier/case fallback and unique grouped catalog.
- pixelCoordinates: scaled grid projection with zoom and positive/negative pan.
- pixelAgentActivity: active/inactive statuses, agent fallback, completion transitions,
  missing prerequisites, idempotent delivery and walk/wait/return animation lifecycle.

Each *.test.mjs is auto-discovered by both npm test and master CI's frontend test glob.
Tests are split by responsibility and kept under 500 lines. They assert user-facing
contracts and edge cases; passing does not establish DOM behavior, hook lifecycle, browser
rendering, live integration connectivity or complete application coverage.

`workflowMetrics.browser.cjs` runs separately from the unit suite. It uses a
local dashboard build and isolated Playwright API responses to verify Impact and
Evaluation in Chromium. The scenarios cover desktop English as an organization
administrator and narrow Hebrew as a member. See the [browser verification guide](../../../docs/governed-workflow-browser-verification.md#workflow-metrics).
The browser check also verifies localized known subtotals for interrupted runs
in execution history and the desktop inspection drawer.

`workflowTrace.browser.cjs` drives the built Workflow Logs page against a
disposable real API. It waits for the live reasoning summary, reloads during a
running step, checks the recovered `Read` event and colored `Edit` diff, and
observes DAG completion. It then reloads with more than 500 persisted events and
verifies that navigating older pages recovers the Read and Edit diff without
overlapping the recent window. The case also cancels a queued run from a table
row, opens the fresh rerun's logs and stops a live worker from the history
table before waiting for both cancelled DAG nodes. Required Dashboard checks
execute the harness after the production build. See the
[browser verification guide](../../../docs/governed-workflow-browser-verification.md#workflow-trace-replay).
The same harness opens the saved step editor as an administrator, verifies that
the approval step has no retry controls, saves the Direct step's retry and
optional-failure options through YAML conversion, and checks the reopened draft.
The event replay also replaces a saved event between page requests and checks
that Chromium refreshes before reopening with the new snapshot.
`workflowEvaluation.browser.cjs` saves a rubric as a department manager and
compares two real run revisions against the isolated FastAPI and Direct worker
fixture. It checks stored scores, repeat-safe sampling and the member's read-only
comparison view. The Chromium cases share the same loopback routing helper.
The repository browser case selects and saves authorized branches in individual
and shared workspaces, verifies their persisted values on reload in English
and Hebrew, and reads the published draft's PR diff through the
execution's exact publication audit ID. Changed revisions and revoked grants must show
the appropriate error without displaying old patches.
`miniChatTrace.browser.cjs` opens the real Agents Roster drawer, submits a
message to the selected session and verifies live reasoning, tool activity and
diffs. It switches to another conversation during the run and verifies its
empty trace before reopening the original and checking replay and completion.

## Determinism
Use explicit expected outputs, frozen/serialized inputs to check non-mutation, deferred
Promises for races and direct scene ticks for animation. No arbitrary sleeps or wall-clock
TTL assumptions. Cache tests clear shared state after every case. No production state is read.


pluginsFlowModel.test.mjs covers cross-plugin incoming references, cycles, deduplication,
self/unknown target exclusion, empty packages, immutable inputs, and the absence of fabricated
Core lifecycle/preview edges. Added for CI; not executed locally. This does not verify graph
layout, panning, zoom, selection or browser accessibility.


The audited pluginsFlowModel cases now use typed evidence-backed connections and reject
legacy/reference-only edges. pluginGraphModel.test.mjs adds strict package/search filters,
cross-package direction, conditional flags, opt-in references, evidence aggregation and
self/unknown/wrong-owner exclusion. These pure contracts do not replace DOM event/scroll
verification. Added but not run under the local runtime restriction.


accessPermissions.test.mjs covers admin membership independence, account/membership rank caps,
operator-versus-manager flags, read-only members and fail-closed unassigned/unknown roles. It is
included by the existing *.test.mjs CI glob; not executed locally. No DOM/session/stream correctness
claim is inferred from the pure helper cases.
