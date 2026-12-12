const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.WORKFLOW_TRACE_PLAYWRIGHT_MODULE);

async function verify({ appOrigin, apiOrigin, path, gateUrl, token, stopWorkflowId }) {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext();
    await context.addInitScript(({ appOrigin, token }) => {
      if (location.origin !== appOrigin) return;
      localStorage.setItem('agents_platform_auth_token', token);
      localStorage.setItem('i18n_locale', 'en');
    }, { appOrigin, token });
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin === appOrigin) return route.continue();
      if (url.origin === 'http://localhost:8000' && url.pathname.startsWith('/api/v1/')) {
        return route.continue({ url: apiOrigin + url.pathname + url.search });
      }
      return route.abort();
    });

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
    assert.equal(await reasoning.count(), 1);
    assert.equal(await timeline.getByText('בודק את הקובץ', { exact: true }).count(), 1);

    const refreshedStream = stream();
    await page.reload();
    await refreshedStream;
    await screen().waitFor();
    await timeline.getByText('Read', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 1);
    assert.equal(await reasoning.count(), 1);
    await timeline.locator('.ant-space').filter({ has: reasoningTag })
      .getByRole('button', { name: 'More', exact: true }).click();
    await timeline.getByText('בודק את הקובץ', { exact: true }).waitFor();

    await release('edit');
    await timeline.getByText('Edit', { exact: true }).waitFor();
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
    assert.equal(await timeline.getByText('Edit', { exact: true }).count(), 1);
    assert.equal(await page.getByText('fixture-private-signature', { exact: false }).count(), 0);

    await release('history');
    await page.reload();
    await step.click();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 0);
    await timeline.getByRole('button', { name: 'Show earlier events', exact: true }).click();
    await timeline.getByText('Archive checkpoint 55', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Archive checkpoint 56', { exact: true }).count(), 1);
    await timeline.getByRole('button', { name: 'Older events', exact: true }).click();
    await timeline.getByText('Read', { exact: true }).waitFor();
    await timeline.getByText('Edit', { exact: true }).waitFor();
    await timeline.locator('summary').filter({ hasText: /File changes/ }).click();
    await added.waitFor();
    await timeline.getByRole('button', { name: 'Newer events', exact: true }).click();
    await timeline.getByText('Archive checkpoint 55', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 0);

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
    await graph.getByText('CANCELLED', { exact: true }).first().waitFor();
    assert.equal(await graph.getByText('CANCELLED', { exact: true }).count(), 2);
    assert.deepEqual(errors, []);
    process.stdout.write('Verified workflow history, queued cancellation, and rerun in Chromium.\n');
  } finally {
    await browser.close();
  }
}

verify(JSON.parse(readFileSync(0, 'utf8'))).catch(error => {
  process.stderr.write(String(error.stack) + '\n');
  process.exitCode = 1;
});
