const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.WORKFLOW_TRACE_PLAYWRIGHT_MODULE);
const { openContext } = require('./isolatedBrowserContext.cjs');

async function verifyAttemptEditor(browser, appOrigin, apiOrigin, token, workflowId, script = false) {
  const context = await openContext(browser, appOrigin, apiOrigin, token);
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    const route = appOrigin + '/workflows?' + new URLSearchParams({ edit: workflowId });
    await page.goto(route);
    await page.locator('button:not([disabled])').filter({ hasText: /^Save changes$/ }).waitFor();
    const settings = page.getByText('Step settings', { exact: true });
    await settings.first().click();
    await settings.nth(1).click();
    const retries = page.getByRole('combobox', { name: 'Maximum retries', exact: true });
    assert.equal(await retries.count(), 1);
    if (script) await page.getByText('Script retries require a confirmed unsuccessful exit and released sandbox. They reuse the exact source and image.').waitFor();
    const backoff = page.getByRole('spinbutton', { name: 'Delay between retries (seconds)', exact: true });
    assert.equal(await backoff.isEnabled(), false);
    await retries.click();
    await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText('2', { exact: true }).click();
    await backoff.fill('12');
    const allowFailure = page.getByRole('checkbox', { name: 'Allow failure', exact: true });
    await allowFailure.check();
    if (script) await page.getByText('A confirmed unsuccessful exit can be optional after sandbox release. Required dependents are skipped.').waitFor();
    await page.locator('button:not([disabled])').filter({ hasText: /^Save changes$/ }).waitFor();
    await page.getByText('Advanced · YAML', { exact: true }).click();
    const yaml = await page.getByRole('textbox', { name: 'Workflow YAML' }).inputValue();
    assert.match(yaml, /max_retries: 2/);
    assert.match(yaml, /retry_backoff_seconds: 12/);
    assert.match(yaml, /allow_failure: true/);
    if (script) assert.match(yaml, /type: script\.run/);
    const saved = page.waitForResponse(response => response.request().method() === 'PUT'
      && new URL(response.url()).pathname === '/api/v1/workflows/' + workflowId);
    await page.getByRole('button', { name: 'Save changes', exact: true }).click();
    assert.equal((await saved).status(), 200);
    await page.goto(route);
    await settings.first().click();
    await backoff.waitFor();
    assert.equal(await backoff.inputValue(), '12');
    assert.equal(await allowFailure.isChecked(), true);
  } finally {
    await context.close();
  }
}

async function verify({ appOrigin, apiOrigin, path, gateUrl, token, stopWorkflowId, retryWorkflowId, scriptRetryWorkflowId, authorToken }) {
  const browser = await chromium.launch();
  try {
    const context = await openContext(browser, appOrigin, apiOrigin, token);

    const page = await context.newPage();
    page.setDefaultTimeout(10_000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const graph = page.locator('.ant-card-small').filter({ has: page.getByText('Run graph', { exact: true }) });
    const step = page.locator('[id^="workflow-log-"]');
    const stepPanel = page.locator('.ant-collapse-item').filter({ has: step });
    const timeline = stepPanel.locator('details').filter({ has: page.locator('summary').filter({ hasText: /^Runtime Events \(/ }) });
    const stream = () => page.waitForResponse(response => response.url().includes('/stream') && response.ok());
    const screen = () => page.getByText('קורא את הקובץ.', { exact: true });
    async function release(stage) {
      const response = await fetch(gateUrl + '/' + stage, { method: 'POST', headers: { Authorization: 'Bearer ' + token } });
      assert.equal(response.status, 204);
    }

    await page.goto(appOrigin + path);
    await screen().waitFor();
    await graph.getByText('RUNNING', { exact: true }).waitFor();
    await release('thinking');
    await timeline.getByRole('button', { name: 'More', exact: true }).click();
    await timeline.getByText('בודק את הקובץ', { exact: true }).waitFor();
    const reasoningTag = page.locator('.ant-tag').filter({ hasText: /^Reasoning$/ });
    const reasoning = timeline.locator(reasoningTag);
    await reasoning.locator('.anticon-loading').waitFor();

    await release('read');
    await timeline.getByText('Read', { exact: true }).waitFor();
    await reasoning.locator('.anticon-loading').waitFor({ state: 'hidden' });
    const reasoningTime = timeline.getByText(/^Observed reasoning time · [\d,]+ ms$/);
    await reasoningTime.waitFor();
    const recordedTime = await reasoningTime.textContent();
    assert.equal(await timeline.locator('.anticon-file-text[aria-hidden="true"]').count(), 1);
    assert.equal(await reasoning.count(), 1);
    assert.equal(await timeline.getByText('בודק את הקובץ', { exact: true }).count(), 1);

    const refreshedStream = stream();
    await page.reload();
    await refreshedStream;
    await screen().waitFor();
    await timeline.getByText('Read', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 1);
    assert.equal(await reasoning.count(), 1);
    assert.equal(await reasoningTime.textContent(), recordedTime);
    await timeline.locator('.ant-space').filter({ has: reasoningTag })
      .getByRole('button', { name: 'More', exact: true }).click();
    await timeline.getByText('בודק את הקובץ', { exact: true }).waitFor();

    await release('edit');
    await timeline.getByText('Edit', { exact: true }).waitFor();
    assert.equal(await timeline.locator('.anticon-edit[aria-hidden="true"]').count(), 1);
    await timeline.locator('summary').filter({ hasText: /File changes/ }).click();
    const added = timeline.getByText('+מצב אחרי', { exact: true });
    const removed = timeline.getByText('-מצב לפני', { exact: true });
    await added.waitFor();
    await removed.waitFor();
    const addedBackground = await added.evaluate(line => line.parentElement.style.background);
    const removedBackground = await removed.evaluate(line => line.parentElement.style.background);
    assert.ok(addedBackground && removedBackground && addedBackground !== removedBackground);
    await graph.getByText('RUNNING', { exact: true }).waitFor();

    await release('finish');
    await graph.getByText('COMPLETED', { exact: true }).waitFor();
    if (!await stepPanel.getByText('הקובץ עודכן.', { exact: true }).first().isVisible()) await step.click();
    await stepPanel.getByText('הקובץ עודכן.', { exact: true }).first().waitFor();
    const highlighted = stepPanel.locator('.runtime-markdown pre code.language-python:visible').first();
    await highlighted.waitFor();
    const builtin = highlighted.locator('.hljs-built_in');
    const string = highlighted.locator('.hljs-string');
    assert.equal(await builtin.textContent(), 'print');
    assert.equal(await string.textContent(), '"hello"');
    assert.notEqual(await builtin.evaluate(token => getComputedStyle(token).color),
      await string.evaluate(token => getComputedStyle(token).color));
    assert.equal(await timeline.getByText('Edit', { exact: true }).count(), 1);
    assert.equal(await page.getByText('fixture-private-signature', { exact: false }).count(), 0);

    await release('history');
    await page.reload();
    await step.click();
    await highlighted.waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 0);
    await timeline.getByRole('button', { name: 'Show earlier events', exact: true }).click();
    await timeline.getByText('Archive checkpoint 55', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Archive checkpoint 56', { exact: true }).count(), 1);
    await timeline.getByRole('button', { name: 'Older events', exact: true }).click();
    await timeline.getByText('Read', { exact: true }).waitFor();
    await timeline.getByText('Edit', { exact: true }).waitFor();
    await timeline.getByRole('button', { name: 'Browse saved output', exact: true }).click();
    await timeline.getByText('Page 1', { exact: true }).waitFor();
    const nextPage = timeline.getByRole('button', { name: 'Next page', exact: true });
    for (let pageNumber = 2; pageNumber <= 5; pageNumber++) {
      await nextPage.click();
      await timeline.getByText(`Page ${pageNumber}`, { exact: true }).waitFor();
    }
    assert.ok(await nextPage.isDisabled());
    await timeline.getByText('browser-output-final-page', { exact: false }).waitFor();
    assert.equal(await timeline.getByText('fixture-private-password', { exact: false }).count(), 0);
    await timeline.getByRole('button', { name: 'Previous page', exact: true }).click();
    await timeline.getByText('Page 4', { exact: true }).waitFor();
    await timeline.locator('summary').filter({ hasText: /File changes/ }).click();
    await added.waitFor();
    await timeline.getByRole('button', { name: 'Newer events', exact: true }).click();
    await timeline.getByText('Archive checkpoint 55', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 0);
    await release('replace-history');
    await timeline.getByRole('button', { name: 'Older events', exact: true }).click();
    await timeline.getByText('The saved event history changed. Refresh before opening earlier events again.').waitFor();
    assert.equal(await timeline.getByText('Archive checkpoint 55', { exact: true }).count(), 0);
    const historyReload = page.waitForResponse(response => response.ok()
      && new URL(response.url()).pathname === '/api/v1/workflows/executions/' + new URL(page.url()).searchParams.get('execution'));
    await timeline.getByRole('button', { name: 'Refresh', exact: true }).click();
    await historyReload;
    await timeline.getByRole('button', { name: 'Show earlier events', exact: true }).click();
    await timeline.getByText('Archive replacement 55', { exact: true }).waitFor();

    await page.goto(appOrigin + '/workflows?tab=executions');
    const queued = page.getByRole('row').filter({ has: page.getByText('row-cancel', { exact: true }) });
    await queued.getByRole('button', { name: 'Cancel queued run', exact: true }).click();
    await page.getByRole('button', { name: 'OK', exact: true }).click();
    await queued.getByText('CANCELLED', { exact: true }).waitFor();
    await queued.getByRole('button', { name: 'Rerun on this server', exact: true }).click();
    await page.getByRole('button', { name: 'OK', exact: true }).click();
    await page.waitForURL(url => url.pathname === '/workflows/atlas_engineering_workflow/logs'
      && url.searchParams.has('execution') && url.searchParams.get('execution') !== 'row-cancel');
    await page.getByText('COMPLETED', { exact: true }).first().waitFor();

    const live = await fetch(`${apiOrigin}/api/v1/workflows/${stopWorkflowId}/execute?use_queue=false&background=true`, {
      method: 'POST', headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' }, body: '{}',
    });
    assert.equal(live.status, 200);
    const { id: liveId } = await live.json();
    const activeLogs = `/workflows/${stopWorkflowId}/logs?${new URLSearchParams({ execution: liveId })}`;
    await page.goto(appOrigin + activeLogs);
    await page.getByText('Waiting for stop.', { exact: true }).waitFor();
    await release('capture-stop?' + new URLSearchParams({ execution_id: liveId }));
    await page.goto(appOrigin + '/workflows?tab=executions');
    const activeRow = page.getByRole('row').filter({ has: page.getByText(liveId, { exact: true }) });
    await activeRow.getByRole('button', { name: 'Stop run', exact: true }).click();
    await page.getByRole('button', { name: 'OK', exact: true }).click();
    await activeRow.getByText(/^(CANCELLING|CANCELLED)$/).waitFor();
    await page.goto(appOrigin + activeLogs);
    const cancelledSteps = graph.getByText('CANCELLED', { exact: true });
    await cancelledSteps.nth(1).waitFor();
    assert.equal(await cancelledSteps.count(), 2);
    assert.deepEqual(errors, []);
    await context.close();
    await verifyAttemptEditor(browser, appOrigin, apiOrigin, authorToken, retryWorkflowId);
    await verifyAttemptEditor(browser, appOrigin, apiOrigin, authorToken, scriptRetryWorkflowId, true);
    process.stdout.write('Verified workflow history, run controls, and retry authoring in Chromium.\n');
  } finally {
    await browser.close();
  }
}

verify(JSON.parse(readFileSync(0, 'utf8'))).catch(error => {
  process.stderr.write(String(error.stack) + '\n');
  process.exitCode = 1;
});
