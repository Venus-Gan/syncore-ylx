const { chromium } = require('/home/system/DSHProjet/syncore-ylx/app/frontend/node_modules/@playwright/test');
const fs = require('fs');
const path = require('path');

(async () => {
  const root = '/home/system/DSHProjet/syncore-ylx';
  const restore = path.join(root, '.e2e-data/prod-actual-restore');
  const out = path.join(root, '.scratch/h2-expert-migration/e4-prod-actual');
  const token = fs.readFileSync(path.join(restore, 'local-api-token'), 'ascii').trim();
  const base = 'http://127.0.0.1:8766';
  const bootstrap = await (await fetch(base + '/api/workbench/bootstrap', {headers: {'x-syncore-token': token}})).json();
  const title = bootstrap.conversations.find(c => c.id === 'a52e9072b74c4366b5c9194d8a5132d8').title;
  const requests = [], responses = [], consoleErrors = [];
  const browser = await chromium.launch({headless: true});
  const context = await browser.newContext({viewport: {width: 1440, height: 1000}});
  const page = await context.newPage();
  page.on('request', r => requests.push(new URL(r.url()).pathname));
  page.on('response', r => { const u = new URL(r.url()); if (u.pathname.startsWith('/api/')) responses.push({path: u.pathname, status: r.status()}); });
  page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  const result = {base_url: base, title, checks: {}, requests, apiResponses: responses, consoleErrors};
  try {
    await page.goto(base, {waitUntil: 'networkidle', timeout: 60000});
    await page.getByLabel('会话消息').waitFor({timeout: 30000});
    const historyVisible = await page.getByText('你好啊，你有什么功能', {exact: true}).first().isVisible().catch(() => false);
    if (!historyVisible) {
      await page.locator('strong[title="' + title.replace(/"/g, '\\"') + '"]').first().click();
      await page.getByLabel('会话消息').waitFor({timeout: 30000});
    }
    await page.getByText('你好啊，你有什么功能', {exact: true}).first().waitFor({timeout: 30000});
    await page.waitForTimeout(1000);
    await page.screenshot({path: path.join(out, 'browser-workspace-prod.png'), fullPage: true});
    result.checks.workspace_history_visible = true;
    result.checks.workspace_messages = await page.getByLabel('会话消息').innerText();
    result.checks.profiles_request_absent = !requests.some(item => item.includes('/profiles'));
    result.checks.bootstrap_200 = responses.some(item => item.path.endsWith('/bootstrap') && item.status === 200);
    result.checks.profiles_404_if_called = responses.filter(item => item.path.includes('/profiles')).every(item => item.status === 404);
    result.checks.no_console_errors = consoleErrors.length === 0;
    if (!Object.values(result.checks).filter(v => typeof v === 'boolean').every(Boolean)) {
      throw new Error('browser boolean checks failed: ' + JSON.stringify(result.checks));
    }
  } catch (error) {
    result.error = error && error.stack ? error.stack : String(error);
    try { await page.screenshot({path: path.join(out, 'browser-workspace-prod-failure.png'), fullPage: true}); } catch {}
    throw error;
  } finally {
    result.requests = Array.from(new Set(requests)).sort();
    fs.writeFileSync(path.join(out, 'browser-evidence.json'), JSON.stringify(result, null, 2));
    await browser.close();
  }
  console.log(JSON.stringify({checks: result.checks, requests: result.requests, apiResponses: responses}, null, 2));
})();
