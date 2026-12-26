const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.WORKFLOW_TRACE_PLAYWRIGHT_MODULE);
const { openContext } = require('./isolatedBrowserContext.cjs');

async function verify({ appOrigin, apiOrigin, workflowId, sharedWorkflowId, token, memberToken }) {
  const browser = await chromium.launch();
  const editPath = appOrigin + '/workflows?' + new URLSearchParams({ edit: workflowId });
  const branchesPath = '/api/v1/mcp/connectors/atlas_github/repos/owner/repository/branches';
  const diffPath = '/api/v1/workflows/executions/evidence_exec/pr-diff';
  const match = (response, path) => new URL(response.url()).pathname === path;
  async function change(operation) {
    const response = await fetch(apiOrigin + '/fixture-repository/' + operation, {
      method: 'POST', headers: { Authorization: 'Bearer ' + token },
    });
    assert.equal(response.status, 204);
  }

  async function selectBranch(page, branch, workflow) {
    await branch.waitFor();
    const [response] = await Promise.all([
      page.waitForResponse(response => match(response, branchesPath)), branch.click(),
    ]).catch(async error => {
      throw new Error(workflow + ': ' + error.message + '\n' + (await page.locator('body').innerText()).slice(0, 3500));
    });
    assert.equal(response.status(), 200);
    assert.deepEqual((await response.json()).branches, ['main', 'stable']);
    await branch.fill('');
    await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText('stable', { exact: true }).click();
    assert.equal(await branch.inputValue(), 'stable');
    const saved = page.waitForResponse(response => response.request().method() === 'PUT'
      && match(response, '/api/v1/workflows/' + workflow));
    await page.getByRole('button', { name: 'Save changes', exact: true }).click();
    assert.equal((await saved).status(), 200);
  }

  try {
    const author = await openContext(browser, appOrigin, apiOrigin, token);
    const page = await author.newPage();
    page.setDefaultTimeout(15_000);
    await page.goto(editPath);
    await page.locator('button:not([disabled])').filter({ hasText: /^Save changes$/ }).waitFor();
    await page.getByText('Step settings', { exact: true }).click();
    const branch = page.getByRole('combobox', { name: 'Base branch or tag (empty = default branch)' });
    await selectBranch(page, branch, workflowId);
    await page.goto(editPath);
    await page.getByText('Step settings', { exact: true }).click();
    await branch.waitFor();
    assert.equal(await branch.inputValue(), 'stable');
    const sharedPath = appOrigin + '/workflows?' + new URLSearchParams({ edit: sharedWorkflowId });
    await page.goto(sharedPath);
    await page.locator('button:not([disabled])').filter({ hasText: /^Save changes$/ }).waitFor();
    await page.getByText('Workflow skills and workspace', { exact: true }).click();
    await selectBranch(page, page.getByRole('combobox', { name: 'Base branch (optional)', exact: true }), sharedWorkflowId);
    await author.close();

    const hebrew = await openContext(browser, appOrigin, apiOrigin, token, 'he');
    const translated = await hebrew.newPage();
    await translated.goto(sharedPath);
    await translated.getByText('מיומנויות וסביבת העבודה של התהליך', { exact: true }).click();
    const sharedBranch = translated.getByRole('combobox', { name: 'ענף בסיס (אופציונלי)', exact: true });
    await sharedBranch.waitFor();
    assert.equal(await sharedBranch.inputValue(), 'stable');
    assert.equal(await translated.locator('html').getAttribute('dir'), 'rtl');
    await hebrew.close();

    const reader = await openContext(browser, appOrigin, apiOrigin, memberToken);
    const logs = await reader.newPage();
    logs.setDefaultTimeout(15_000);
    await logs.goto(appOrigin + '/workflows/evidence_wf/logs?execution=evidence_exec');
    await logs.locator('#workflow-log-evidence_step').click();
    const published = logs.getByRole('region', { name: 'Recorded PR evidence', exact: true })
      .filter({ has: logs.getByText('call_repo_browser_draft', { exact: true }) });
    const open = published.getByRole('button', { name: 'View diff here', exact: true });
    const first = logs.waitForResponse(response => match(response, diffPath));
    await open.click();
    const diff = await first;
    assert.equal(diff.status(), 200);
    assert.equal(new URL(diff.url()).searchParams.get('audit_id'), 'call_repo_browser_draft');
    const modal = logs.getByRole('dialog', { name: 'Pull request changes' });
    await modal.getByText('src/file.py', { exact: true }).click();
    for (const [line, color] of [['-old', 'rgba(248, 81, 73, 0.18)'], ['+new', 'rgba(46, 160, 67, 0.18)']]) {
      const item = modal.getByText(line, { exact: true });
      await item.waitFor();
      assert.equal(await item.evaluate(node => getComputedStyle(node.parentElement).backgroundColor), color);
    }
    await modal.getByText('Patch unavailable', { exact: false }).waitFor();
    await modal.getByRole('button', { name: 'Close' }).click();
    await change('change');
    const changed = logs.waitForResponse(response => match(response, diffPath));
    await open.click();
    assert.equal((await changed).status(), 409);
    await modal.getByText('The pull request changed since this evidence was recorded.').waitFor();
    assert.equal(await modal.getByText('+new', { exact: true }).count(), 0);
    await modal.getByRole('button', { name: 'Close' }).click();
    await change('revoke');
    const denied = logs.waitForResponse(response => match(response, diffPath));
    await open.click();
    assert.equal((await denied).status(), 404);
    await modal.getByText('The recorded diff is unavailable.').waitFor();
    assert.equal(await modal.getByText('+new', { exact: true }).count(), 0);
  } finally {
    await browser.close();
  }
}

verify(JSON.parse(readFileSync(0, 'utf8'))).catch(error => {
  process.stderr.write(String(error.stack) + '\n');
  process.exitCode = 1;
});
