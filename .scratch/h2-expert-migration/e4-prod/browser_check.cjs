const { chromium } = require('/home/system/DSHProjet/syncore-ylx/app/frontend/node_modules/@playwright/test');
const fs = require('fs');
const path = require('path');

(async () => {
  const root = '/home/system/DSHProjet/syncore-ylx';
  const restore = path.join(root, '.e2e-data/prod-migration-copy/restore');
  const out = path.join(root, '.scratch/h2-expert-migration/e4-prod');
  const token = fs.readFileSync(path.join(restore, 'local-api-token'), 'ascii').trim();
  const bootstrap = await (await fetch('http://127.0.0.1:8766/api/workbench/bootstrap', {
    headers: {'x-syncore-token': token},
  })).json();
  const defaultTitle = bootstrap.conversations.find(c => c.id === 'conversation-default').title;
  const expertTitle = bootstrap.conversations.find(c => c.id === 'conversation-expert').title;
  const requests = [];
  const responses = [];
  const consoleErrors = [];
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  page.on('request', request => requests.push(new URL(request.url()).pathname));
  page.on('response', response => {
    const url = new URL(response.url());
    if (url.pathname.startsWith('/api/')) responses.push({ path: url.pathname, status: response.status() });
  });
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  const result = { base_url: 'http://127.0.0.1:5175', defaultTitle, expertTitle, checks: {}, requests, apiResponses: responses, consoleErrors };
  try {
    await page.goto('http://127.0.0.1:5175', { waitUntil: 'networkidle', timeout: 60000 });
    await page.getByLabel('会话消息').waitFor({ timeout: 30000 });
    if (!(await page.getByText('历史消息', { exact: true }).first().isVisible().catch(() => false))) {
      await page.locator('strong[title="' + defaultTitle.replace(/"/g, '\\"') + '"]').first().click();
      await page.getByLabel('会话消息').waitFor({ timeout: 30000 });
    }
    await page.getByText('历史消息', { exact: true }).first().waitFor({ timeout: 30000 });
    await page.getByText('RESTORE-PROD-E4-OK', { exact: true }).first().waitFor({ timeout: 30000 });
    await page.screenshot({ path: path.join(out, 'browser-workspace.png'), fullPage: true });
    result.checks.workspace_history_visible = true;
    result.checks.workspace_messages = await page.getByLabel('会话消息').innerText();

    await page.locator('strong[title="' + expertTitle.replace(/"/g, '\\"') + '"]').first().click();
    await page.getByText('历史消息', { exact: true }).first().waitFor({ timeout: 30000 });
    await page.getByText('REAL-E4-EXPERT', { exact: false }).first().waitFor({ timeout: 30000 });
    await page.getByText('专家 · E4 测试', { exact: false }).first().waitFor({ timeout: 30000 });
    await page.waitForTimeout(1000);
    const activeExpertTitle = await page.locator('.conversation-item.is-active strong').innerText();
    result.checks.expert_active_row = activeExpertTitle === expertTitle;
    await page.screenshot({ path: path.join(out, 'browser-expert.png'), fullPage: true });
    result.checks.expert_history_visible = true;
    result.checks.expert_name_visible = true;
    result.checks.expert_messages = await page.getByLabel('会话消息').innerText();
    result.checks.profiles_request_absent = !requests.some(item => item.includes('/profiles'));
    result.checks.experts_request_ok = responses.some(item => item.path.endsWith('/experts') && item.status === 200);
    result.checks.no_console_errors = consoleErrors.length === 0;
    if (!Object.values(result.checks).filter(v => typeof v === 'boolean').every(Boolean)) {
      throw new Error('browser boolean checks failed: ' + JSON.stringify(result.checks));
    }
  } catch (error) {
    result.error = error && error.stack ? error.stack : String(error);
    try { await page.screenshot({ path: path.join(out, 'browser-failure.png'), fullPage: true }); } catch {}
    throw error;
  } finally {
    result.requests = Array.from(new Set(requests)).sort();
    fs.writeFileSync(path.join(out, 'browser-evidence.json'), JSON.stringify(result, null, 2));
    await browser.close();
  }
  console.log(JSON.stringify({checks: result.checks, requests: result.requests, apiResponses: responses}, null, 2));
})();
