const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require(process.env.WORKFLOW_TRACE_PLAYWRIGHT_MODULE);
const { openContext } = require('./isolatedBrowserContext.cjs');

const options = page => page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option');

async function selectWorkflow(page, name) {
  const field = page.getByRole('combobox', { name: 'Workflow', exact: true });
  await field.click();
  await options(page).getByText(name, { exact: true }).click();
}

async function verifyScores(page) {
  for (const [revision, mean] of [[2, '64'], [3, '82']]) {
    const row = page.getByRole('row').filter({ has: page.getByRole('cell', { name: mean, exact: true }) });
    await row.waitFor();
    const values = await row.getByRole('cell').allTextContents();
    assert.deepEqual(values.slice(2), [String(revision), mean, '1', '0', '0']);
  }
}

async function verify({ appOrigin, apiOrigin, workflowId, managerToken, memberToken }) {
  const browser = await chromium.launch();
  const listPath = appOrigin + '/workflows';
  const evaluationPath = listPath + '?tab=evaluations';
  const workflowPath = `/api/v1/workflows/${workflowId}`;
  const workflowName = 'Evaluation acceptance';
  const revisedName = workflowName + ' revised';

  async function api(method, path, payload) {
    const response = await fetch(apiOrigin + path, { method, body: JSON.stringify(payload), headers: {
      Authorization: 'Bearer ' + managerToken, 'Content-Type': 'application/json',
    } });
    assert.ok(response.ok, `${method} ${path} returned ${response.status}`);
    return response.json();
  }

  try {
    const manager = await openContext(browser, appOrigin, apiOrigin, managerToken);
    const page = await manager.newPage();
    page.setDefaultTimeout(15_000);
    await page.goto(listPath);
    await page.getByRole('button', { name: 'Actions for workflow ' + workflowName, exact: true }).click();
    await page.locator('.ant-dropdown:not(.ant-dropdown-hidden)').getByText('Settings', { exact: true }).click();
    const settings = page.getByRole('dialog');
    await settings.getByRole('checkbox', { name: 'Enable an evaluation rubric', exact: true }).check();
    await settings.getByRole('combobox', { name: 'Output steps shared with the judge' }).click();
    await options(page).getByText('deliver', { exact: true }).click();
    await settings.getByRole('textbox', { name: 'Scoring instructions', exact: true }).fill('Check the result.');
    const save = settings.locator('button').filter({ hasText: /^Save settings$/ });
    assert.ok(await save.isEnabled(), (await settings.innerText()).slice(0, 1200));
    const [saved] = await Promise.all([
      page.waitForResponse(response => response.request().method() === 'PUT'
        && new URL(response.url()).pathname === workflowPath + '/settings'),
      save.click(),
    ]);
    assert.equal((await saved.json()).revision, 2);

    const original = await api('POST', workflowPath + '/execute?use_queue=false', {});
    assert.equal(original.status, 'COMPLETED');
    const revised = await api('PUT', workflowPath, { name: revisedName, expected_revision: 2 });
    assert.equal(revised.revision, 3);
    const following = await api('POST', workflowPath + '/execute?use_queue=false', {});
    assert.equal(following.status, 'COMPLETED');
    assert.notEqual(following.id, original.id);

    await page.goto(evaluationPath);
    await selectWorkflow(page, revisedName);
    const revisions = page.getByRole('combobox', { name: 'Revisions to evaluate', exact: true });
    for (const revision of [2, 3]) {
      await revisions.click();
      await options(page).getByText(`Revision ${revision} (1)`, { exact: true }).click();
    }
    const evaluate = page.getByRole('button', { name: 'Evaluate sample', exact: true });
    await evaluate.click();
    await page.getByText('Scored 2, already recorded 0, failed 0, ineligible 0.', { exact: true }).waitFor();
    await verifyScores(page);
    await evaluate.click();
    await page.getByText('Scored 0, already recorded 2, failed 0, ineligible 0.', { exact: true }).waitFor();
    await manager.close();

    const member = await openContext(browser, appOrigin, apiOrigin, memberToken);
    const reader = await member.newPage();
    reader.setDefaultTimeout(15_000);
    await reader.goto(evaluationPath);
    await selectWorkflow(reader, revisedName);
    await verifyScores(reader);
    assert.equal(await reader.getByRole('button', { name: 'Evaluate sample', exact: true }).count(), 0);
  } finally {
    await browser.close();
  }
}

verify(JSON.parse(readFileSync(0, 'utf8'))).catch(error => {
  process.stderr.write(String(error.stack) + '\n');
  process.exitCode = 1;
});
