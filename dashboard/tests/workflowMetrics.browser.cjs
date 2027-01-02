const assert = require('node:assert/strict');
const { requestTarget } = require('./isolatedBrowserContext.cjs');
const { chromium } = require(process.env.WORKFLOW_PLAYWRIGHT_MODULE || 'playwright');

const origin = 'http://127.0.0.1:4178';
const rubric = 'a'.repeat(64);
const revisions = [2, 1].map(workflow_revision => ({ workflow_revision, rubric_sha256: rubric, eligible_runs: 1 }));
const groups = revisions.map((revision, index) => ({ ...revision, provider: 'direct_anthropic', model: 'fixture-judge',
  mean_score: [82, 64][index], scored: 1, failed: 0, running: 0 }));
const incompleteCost = { status: 'unavailable', complete: false, cost_usd: null, known_cost_usd: 0.000039 };
const failedRun = { id: 'interrupted-run', workflow_id: 'quality', status: 'FAILED', trigger_type: 'MANUAL',
  total_input_tokens: 12, total_output_tokens: 5, total_cost_usd: 0.000039, cost_summary: incompleteCost,
  created_at: '2026-12-12T10:00:00Z' };
const labels = {
  en: { impact: 'PR impact', evaluateTab: 'Online evaluation', window: 'Publication window', month: '30 days',
    revisions: 'Revisions to evaluate', choose1: 'Revision 1 (1)', choose2: 'Revision 2 (1)', button: 'Evaluate sample',
    result: 'Scored 2, already recorded 0, failed 0, ineligible 0.', history: 'Execution History & Queue (1)',
    partialCost: 'Price unavailable · Known subtotal $0.000039' },
  he: { impact: 'השפעה על בקשות מיזוג', evaluateTab: 'הערכת ריצות', window: 'טווח פרסום', month: '30 ימים',
    revisions: 'גרסאות להערכה', choose1: 'גרסה 1 (1)', choose2: 'גרסה 2 (1)', button: 'הערכת מדגם',
    result: 'דורגו 2, כבר תועדו 0, נכשלו 0, לא היו כשירות 0.', history: 'היסטוריית הרצות ותור (1)',
    partialCost: 'מחיר לא זמין · עלות חלקית ידועה $0.000039' },
};

async function verify(browser, { locale, width, role }) {
  const context = await browser.newContext({ viewport: { width, height: 900 } });
  const profile = { user: { id: 'tester', username: 'tester', full_name: 'Fixture user', role, organization_id: 'atlas' },
    organization: { id: 'atlas', name: 'Fixture organization' },
    departments: ['Engineering', 'Finance'].map(name => ({ id: name.toLowerCase(), name, department_role: 'MEMBER' })) };
  await context.addInitScript(({ profile, locale, origin }) => {
    if (location.origin !== origin) return;
    localStorage.setItem('agents_platform_auth_token', 'browser-fixture');
    localStorage.setItem('agents_platform_auth_session', JSON.stringify(profile));
    localStorage.setItem('i18n_locale', locale);
  }, { profile, locale, origin });
  const requests = [];
  let scored = role === 'MEMBER';
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const target = requestTarget(url, origin);
    if (target === 'dashboard') return route.continue();
    if (target !== 'api') return route.abort();
    const httpHeaders = { 'access-control-allow-origin': origin, 'access-control-allow-headers': '*',
      'access-control-allow-methods': 'GET, POST, OPTIONS' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: httpHeaders });
    const dept = request.headers()['x-department-id'] || 'all';
    let json = [];
    if (url.pathname === '/api/v1/auth/me') json = profile;
    if (url.pathname === '/api/v1/runtimes/') json = { setup_completed: true, providers: [] };
    if (url.pathname === '/api/v1/capabilities') json = { capabilities: { workflows: { state: 'READY', reason: null } } };
    if (url.pathname === '/api/v1/workflows/') json = [{ id: 'quality', name: 'Quality workflow', description: '',
      department_id: dept, is_active: true, definition_json: '{"steps":[]}', revision: 2, created_at: '2026-12-12T10:00:00Z' }];
    if (url.pathname === '/api/v1/workflows/executions') json = [failedRun];
    if (url.pathname === '/api/v1/workflows/executions/interrupted-run') json = { ...failedRun,
      step_runs: [{ id: 'stream-step', step_key: 'stream', status: 'FAILED', cost_summary: incompleteCost }] };
    if (url.pathname === '/api/v1/workflows/executions/interrupted-run/approval') json = null;
    if (url.pathname === '/api/v1/workflows/metrics/impact') {
      const window = url.searchParams.get('window');
      requests.push({ dept, window });
      json = { window, workflows: [{ workflow_id: dept, name: `${dept} release metric`, pull_requests: 5, merged: 3,
        reverted: 1, open: 1, closed: 0, unobserved: 1, review_comments_observed: 7,
        pull_requests_with_observations: 4, average_time_to_merge_seconds: 5400 }] };
    }
    if (url.pathname === '/api/v1/workflows/quality/online-evaluations') {
      if (request.method() === 'POST') {
        requests.push({ dept, evaluation: request.postDataJSON() });
        scored = true;
        json = { scored: 2, existing: 0, failed: 0, ineligible: 0 };
      } else json = { revisions, groups: scored ? groups : [] };
    }
    return route.fulfill({ status: 200, headers: httpHeaders, json });
  });

  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  const exceptions = [];
  page.on('pageerror', error => exceptions.push(error.message));
  const text = labels[locale];
  await page.goto(origin + '/workflows');
  async function openTab(name) {
    if (width >= 600) return page.getByRole('tab').filter({ hasText: name }).click();
    await page.locator('.ant-tabs-nav-more').click();
    await page.locator('.ant-tabs-dropdown:not(.ant-tabs-dropdown-hidden)').getByText(name, { exact: true }).click();
  }
  try {
    await openTab(text.impact);
    assert.equal(new URL(page.url()).searchParams.get('tab'), 'impact');
    const impact = page.getByRole('row').filter({ hasText: 'engineering release metric' });
    await impact.waitFor();
    assert.deepEqual(await impact.getByRole('cell').allTextContents(), ['engineering release metric', '5', '3', '1', '1', '0', '1', '7', '1.5']);
    await page.getByRole('combobox', { name: text.window }).click();
    const updatedWindow = page.waitForResponse(response => response.url().includes('/metrics/impact?window=30d'));
    await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText(text.month, { exact: true }).click();
    await updatedWindow;
    assert.ok(requests.some(item => item.dept === 'engineering' && item.window === '30d'));

    if (role === 'ORG_ADMIN') {
      await page.getByRole('combobox', { name: 'Department', exact: true }).click();
      await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText(/Finance/).click();
      await page.getByRole('row').filter({ hasText: 'finance release metric' }).waitFor({ timeout: 3500 });
      assert.equal(await impact.count(), 0);
      assert.ok(requests.some(item => item.dept === 'finance'));
    }
    await openTab(text.evaluateTab);
    assert.equal(new URL(page.url()).searchParams.get('tab'), 'evaluations');
    const button = page.getByRole('button', { name: text.button });
    if (role === 'ORG_ADMIN') {
      await button.waitFor();
      assert.equal(await button.isEnabled(), false);
      const select = page.getByRole('combobox', { name: text.revisions });
      await select.click();
      await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText(text.choose1, { exact: true }).click();
      await select.click();
      await page.locator('.ant-select-dropdown:not(.ant-select-dropdown-hidden)').getByText(text.choose2, { exact: true }).click();
      await button.click();
      await page.getByText(text.result).waitFor();
      assert.deepEqual(requests.find(item => item.evaluation), { dept: 'finance', evaluation: { revisions: [1, 2], sample_size: 1 } });
    }
    for (const score of [82, 64]) await page.getByRole('cell', { name: String(score), exact: true }).waitFor();
    if (role === 'MEMBER') assert.equal(await button.count(), 0);
    await openTab(text.history);
    const interrupted = page.getByRole('row').filter({ hasText: 'interrupted-run' });
    await interrupted.getByText(text.partialCost, { exact: true }).waitFor();
    if (role === 'ORG_ADMIN') {
      await interrupted.getByRole('button', { name: 'Inspect' }).click();
      const drawer = page.getByRole('dialog');
      await drawer.getByText(`Cost: ${text.partialCost}`, { exact: true }).waitFor();
    }
    assert.equal(await page.locator('html').getAttribute('dir'), locale === 'he' ? 'rtl' : 'ltr');
    assert.deepEqual(exceptions, []);
    console.log(JSON.stringify({ locale, width, role, browser: browser.version(), requests, passed: true }));
  } catch (error) {
    console.error(JSON.stringify({ locale, width, role, requests, exceptions }));
    throw error;
  } finally {
    await context.close();
  }
}

(async () => {
  const browser = await chromium.launch();
  try {
    await verify(browser, { locale: 'en', width: 1440, role: 'ORG_ADMIN' });
    await verify(browser, { locale: 'he', width: 390, role: 'MEMBER' });
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
