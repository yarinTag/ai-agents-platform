const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.WORKFLOW_TRACE_PLAYWRIGHT_MODULE);
const { openContext } = require('./isolatedBrowserContext.cjs');

async function verify({ appOrigin, apiOrigin, token, agentId, agentName, liveId, otherId }) {
  const browser = await chromium.launch();
  try {
    const context = await openContext(browser, appOrigin, apiOrigin, token);
    const page = await context.newPage();
    page.setDefaultTimeout(15_000);
    await page.goto(appOrigin + '/agents');
    await page.getByRole('button', { name: /Chat$/ }).click().catch(async error => {
      throw new Error(error.message + '\n' + (await page.locator('body').innerText()).slice(0, 4000));
    });
    const drawer = page.getByRole('dialog');
    const chatPath = '/api/v1/chat/' + agentId + '/messages';
    const timeline = drawer.getByRole('region', { name: 'Runtime Events', exact: true });
    const live = drawer.getByRole('button', { name: 'Live trace', exact: true });
    const other = drawer.getByRole('button', { name: 'Other conversation', exact: true });

    async function select(button, conversation) {
      const [history] = await Promise.all([
        page.waitForResponse(response => {
          const url = new URL(response.url());
          return response.request().method() === 'GET' && url.pathname === chatPath
              && url.searchParams.get('conversation_id') === conversation;
        }),
        button.click(),
      ]);
      assert.equal(history.status(), 200);
      assert.equal((await history.json()).conversation.id, conversation);
    }
    async function release(stage) {
      const response = await fetch(apiOrigin + '/fixture-mini-chat/' + stage, {
        method: 'POST', headers: { Authorization: 'Bearer ' + token },
      });
      assert.equal(response.status, 204);
    }

    await select(live, liveId);
    await drawer.getByText('Live trace • ' + agentName, { exact: true }).waitFor();
    const input = drawer.getByPlaceholder('Message or dispatch task to ' + agentName + '... (Press Enter to send)');
    await input.fill('Read and edit notes.txt.');
    const [dispatched] = await Promise.all([
      page.waitForResponse(response => response.request().method() === 'POST'
          && new URL(response.url()).pathname === chatPath),
      input.press('Enter'),
    ]);
    assert.equal(dispatched.status(), 200);
    const taskId = (await dispatched.json()).task_id;
    assert.ok(taskId);
    await timeline.getByText('קורא את הקובץ.', { exact: true }).waitFor();
    await release('thinking');
    await timeline.getByRole('button', { name: 'More', exact: true }).click();
    await timeline.getByText('בודק את הקובץ', { exact: true }).waitFor();

    await select(other, otherId);
    await drawer.getByText('Other conversation • ' + agentName, { exact: true }).waitFor();
    await timeline.waitFor({ state: 'hidden' });
    await release('read');
    await select(live, liveId);
    await timeline.getByText('Read', { exact: true }).waitFor();
    assert.equal(await timeline.getByText('Read', { exact: true }).count(), 1);
    await timeline.getByText(/^Observed reasoning time · [\d,]+ ms$/).waitFor();
    await release('edit');
    await timeline.getByText('Edit', { exact: true }).waitFor();
    await timeline.locator('summary').filter({ hasText: /File changes/ }).click();
    await timeline.getByText('-מצב לפני', { exact: true }).waitFor();
    await timeline.getByText('+מצב אחרי', { exact: true }).waitFor();
    await release('finish');
    await drawer.getByText('הקובץ עודכן.', { exact: true }).first().waitFor();
    await timeline.getByText('Finished', { exact: true }).waitFor();
    assert.equal(await drawer.getByText('fixture-private-signature', { exact: false }).count(), 0);
  } finally {
    await browser.close();
  }
}

verify(JSON.parse(readFileSync(0, 'utf8'))).catch(error => {
  process.stderr.write(String(error.stack) + '\n');
  process.exitCode = 1;
});
