# Governed workflow browser verification (AI-47)

Use an isolated checkout and a disposable organization/database, or the approved
Access Lab environment. Obtain role credentials from its private credential
file. Use only the approved test connector, channel, and repository for any
provider action. Record provider-less journeys separately from connected tests.
Never attach tokens, chat contents, credentials, or raw ingress payloads.

## Role and department journeys

| Account | Browser actions | Expected result |
| --- | --- | --- |
| Organization administrator | Open Organization, inspect department capabilities, then open MCP Hub and Workflows. Switch Engineering to Finance. | Department lists, grants, connector references, execution history and approvals reflect the selection. A bookmarked run from another organization is inaccessible. |
| Department manager | Open a pending gate and review its evidence. Inspect channel trigger setup and preview a matching and nonmatching sample. | In-scope current roles can act. The preview shows the matched parameters or no match and creates no execution. A stale gate shows a conflict and preserves the next gate. |
| Department operator | Open Workflows, inspect catalog and logs, then try the manager actions. | In-scope operation is visible. Editing trigger policies and managing workflow decisions require the applicable authority. |
| Department member | Open Create with AI and confirm an eligible proposal. Try a blocked tool/resource combination and a direct manager deep link. | Eligible workflows are saved inactive. Unavailable resources have setup guidance. Approval mutation and activation are unavailable to this role. |
| Unassigned and inactive accounts | Attempt to open a bookmarked workflow and an approvals link. Repeat with a session issued before revocation. | No scoped data or action is exposed. The UI handles the server response without an uncaught error. |

## Channel and approval journeys

1. In Create with AI, review a plan with parallel predecessors, an approval node
   and a downstream action. Check that the preview shows every dependency and
   points to the specific unavailable resource when one is rejected.
2. Revoke an exact test grant after generating the proposal, then click Create.
   Verify that the updated validation appears in the preview, the proposal is
   no longer ready, and no workflow is created.
3. In identity linking, issue a test challenge and follow the provider's
   confirmation path. Verify the browser status and that only the intended
   organization and account expose the link.
4. In Workflows → Approvals, open Pending and History. Open the same execution
   through Workflow Logs → Run approvals and check that the list is scoped.
   For a multi-PR test execution, verify that the next pending round appears
   after the first decision and that the prior row retains its original PR and
   receipt. A repeated decision against the prior ID must leave the next
   approval pending.
5. With a live approved test destination, verify that the Telegram card
   acknowledges the decision and removes action buttons while processing. A
   subsequent card identifies only the next PR. Record Slack journeys only for
   functionality supported and configured in the test environment.

## Browser, locale and evidence

Repeat the core journeys in Chromium and Firefox at desktop and narrow widths
(for example 1440×900 and 390×844). Repeat preview, approval, and department
switching in English and Hebrew. Check RTL layout, keyboard focus/activation,
readable wrapped resource IDs, and that PR links and SHAs stay LTR. Record
the commit, browser, viewport, locale, role, department, expected and observed
result, and console exceptions. A browser pass requires actual observations;
API and unit checks provide separate evidence.

Status: partial Chrome role/access/approval journeys were executed on 2026-11-21;
see [observations and remaining coverage](governed-workflow-chrome-acceptance-2026-11-21.md).
Firefox was explicitly deferred by the user. This does not close the full AI-47
matrix, remaining localization/keyboard coverage or provider-trigger journeys.


## Chrome acceptance update — 2026-11-23
Additional Chrome trigger, proposal/revocation, identity and sequential/PR-round observations: [2026-11-23 record](governed-workflow-chrome-acceptance-2026-11-23.md). Remaining Hebrew labels and live combined acceptance are still open.

## Workflow metrics

The isolated browser check passed in Chromium 147 at 1440 pixels in English
with an organization administrator and at 390 pixels in Hebrew with a member.
It checks the 30-day Impact selection, the displayed merge duration, and that
switching from Engineering to Finance keeps the Impact tab open and fetches
Finance rows. It also checks submitting two Evaluation revisions, displaying
both scores, and keeping the member's view read-only.
The browser check shows an unavailable total and a known subtotal for an
interrupted run in English and Hebrew. It also checks the step subtotal in the
desktop execution inspector.

Run the [browser check](../poc/dashboard/tests/workflowMetrics.browser.cjs)
against the dashboard build. It intercepts API calls with disposable data.
From the repository root, build and start the preview in one terminal.

```powershell
npm --prefix poc/dashboard run build
npm --prefix poc/dashboard exec -- vite preview --host 127.0.0.1 --port 4178 --strictPort
```

In a second terminal, install the browser harness under the ignored test cache
and run both scenarios.

```powershell
npm install --prefix .pytest_cache/metrics-browser --no-save --no-package-lock playwright@1.59.1
npm --prefix .pytest_cache/metrics-browser exec -- playwright install chromium
$env:WORKFLOW_PLAYWRIGHT_MODULE = (Resolve-Path .pytest_cache/metrics-browser/node_modules/playwright).Path
node poc/dashboard/tests/workflowMetrics.browser.cjs
```

## Workflow trace replay

Required Dashboard checks run this case against the production build.

Use the preview and installed Chromium above with
[the trace acceptance test](../poc/tests/test_workflow_trace_browser.py). It uses
the built Workflow Logs route, a temporary FastAPI/SQLite instance and a real
Direct worker. Only the model responses come from a loopback fixture. A response
remains open until Chromium sees the live preview. The browser reloads between
the `Read` and `Edit` calls, sees one recovered `Read` event, opens the colored
diff before completion and observes the DAG transition to `COMPLETED`.
It verifies provider-observed reasoning duration after settlement, its stable
value following reload, and the Read and Edit tool icons.
At completion it checks different computed syntax colors in a labeled Python
code fence. The rendered code remains visible after page reload.
The terminal fixture then extends the saved history beyond 500 events. After
reloading, the browser checks the recent window boundary and navigates older and
newer pages to recover the original tool calls and diff.
The fixture then replaces an event within the opened history. Chromium must
show the stale-history message and refresh execution detail before the
replacement is visible through a newly opened page.
The browser also stops a separate active Direct workflow from its history row
while the fixture's SSE response is held open. Both the running node and its
unadmitted successor show `CANCELLED` after the worker and sandbox are gone.
An administrator then edits retry settings on a Direct API step, checks the
generated YAML, saves the next revision and reloads it in the visual builder.
The same journey edits a `script.run` step that consumes an exact checkout,
checks its confirmed-exit help and verifies the saved script and source reference.

Run from the repository root in the isolated Python test environment.

```powershell
$env:WORKFLOW_TRACE_DASHBOARD_ORIGIN = 'http://127.0.0.1:4178'
$env:WORKFLOW_TRACE_PLAYWRIGHT_MODULE = (Resolve-Path .pytest_cache/metrics-browser/node_modules/playwright).Path
$env:PLATFORM_DEV_MODE = '1'
$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('wf-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$env:PLATFORM_WORKSPACE_ROOTS = $tempRoot
python -m pytest --noconftest --basetemp $tempRoot -p no:cacheprovider -q poc/tests/test_workflow_trace_browser.py
```

## Online evaluation

With the same preview and Playwright installation, run
`poc/tests/test_workflow_evaluation_browser.py` using the command above. A manager
saves a rubric, dispatches two revisions through the isolated API and requests
both scores from the Evaluation tab. A member can read both cohorts. The Python
fixture checks the scores and the two settled judge requests in temporary SQLite.
