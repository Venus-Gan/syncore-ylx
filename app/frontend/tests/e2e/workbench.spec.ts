import {readFile} from 'node:fs/promises';
import {expect, test} from './fixtures';

test.beforeEach(async ({page, request}) => {
  const title = 'E2E ' + Date.now().toString();
  const response = await request.post('/api/workbench/conversations', {data: {title}});
  expect(response.ok()).toBeTruthy();
  await page.goto('/');
  await page.locator('.conversation-item', {hasText: title}).click();
  await expect(page.getByText('让想法')).toBeVisible();
});

test('streams a real fake-runtime response and restores it after refresh', async ({page}) => {
  test.setTimeout(90000);
  const input = page.getByPlaceholder(/描述一个任务/);
  await input.fill('你好，工作台');
  await input.press('Enter');
  await expect(page.getByText(/工作台已连接/)).toBeVisible({timeout: 30000});
  await expect(page.getByText('运行完成')).toBeVisible({timeout: 45000});
  await page.reload();
  await expect(page.getByText(/工作台已连接/)).toBeVisible({timeout: 15000});
});

test('keeps the settled process collapsed above the answer', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('heading', {name: '允许写入运行报告？'})).toBeVisible({timeout: 15000});
  await page.getByRole('button', {name: '批准继续'}).click();
  const settled = page.locator('details.run-trace.is-settled');
  await expect(settled).toBeVisible({timeout: 15000});
  expect(await settled.getAttribute('open')).toBeNull();
  await expect(page.getByLabel('本次运行用量')).toBeVisible();
});

test('renders a trusted A2UI table', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('展示运行指标表格');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('table', {name: 'Run telemetry'})).toBeVisible({timeout: 15000});
  await expect(page.getByRole('cell', {name: '模型推理'})).toBeVisible();
});

test('continues the same run after HITL approval and exposes an artifact', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('heading', {name: '允许写入运行报告？'})).toBeVisible({timeout: 15000});
  await expect(page.getByText('我准备在隔离工作区写入一份运行报告。', {exact: true})).toBeVisible();
  await expect(page.getByText('high', {exact: true})).toBeVisible();
  await expect(page.getByText('write_file', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: '批准继续'}).click();
  await expect(page.getByText(/审批已通过/)).toBeVisible({timeout: 15000});
  await page.getByRole('tab', {name: '产物'}).click();
  const artifact = page.getByRole('button', {name: /run-.*md/}).last();
  await expect(artifact).toBeVisible();
  await expect(artifact).toContainText('workspace');
  await expect(artifact).toContainText('text/markdown');
  const downloadPromise = page.waitForEvent('download');
  await artifact.click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^run-.*\.md$/);
  const downloadedPath = await download.path();
  expect(downloadedPath).not.toBeNull();
  if (downloadedPath) {
    expect(await readFile(downloadedPath, 'utf8')).toContain('Run 审批产物');
  }
});

test('shows real active and terminal run status in the sidebar', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const activeRow = sidebar.locator('.conversation-item[aria-current="true"]');
  await expect(activeRow.getByLabel('运行状态：待确认')).toBeVisible({timeout: 30000});
  await page.getByRole('button', {name: '批准继续'}).click();
  await expect(activeRow.getByLabel('运行状态：已完成')).toBeVisible({timeout: 30000});
});

test('persists the Workspace A2UI switch and stops rendering when disabled', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('展示运行指标表格');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('table', {name: 'Run telemetry'})).toBeVisible({timeout: 15000});

  const toggle = page.getByRole('switch', {name: '启用 A2UI 界面'});
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await expect(page.getByRole('table', {name: 'Run telemetry'})).toHaveCount(0);
  await expect(page.getByText(/历史界面不会渲染/)).toBeVisible();

  await page.reload();
  await expect(page.getByRole('switch', {name: '启用 A2UI 界面'})).toHaveAttribute('aria-checked', 'false');
  await page.getByRole('switch', {name: '启用 A2UI 界面'}).click();
  await expect(page.getByRole('switch', {name: '启用 A2UI 界面'})).toHaveAttribute('aria-checked', 'true');
});

test('switches themes', async ({page}) => {
  const rail = page.getByRole('navigation', {name: '一级导航'});
  const settingsNav = page.getByRole('complementary', {name: '设置导航'});

  await rail.getByRole('button', {name: '设置'}).click();
  await settingsNav.getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /明亮/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', {name: '返回对话'}).click();
  await expect(page.getByPlaceholder(/描述一个任务/)).toBeVisible();

  await rail.getByRole('button', {name: '设置'}).click();
  await settingsNav.getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /深色/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('cancels an active run without deleting its history', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('请持续执行一段较长的流式响应');
  await page.getByRole('button', {name: '发起运行'}).click();
  await page.getByRole('button', {name: '停止运行'}).click();
  await expect(page.locator('#workbench-inspector').getByText('已取消')).toBeVisible({timeout: 15000});
  await expect(page.getByRole('region', {name: '会话消息'}).getByText('请持续执行一段较长的流式响应')).toBeVisible();
});

test('shows the real provider failure and opens provider settings from the error action', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('模拟 Provider 401');
  await page.getByRole('button', {name: '发起运行'}).click();

  const notice = page.locator('.run-error-notice');
  await expect(notice).toBeVisible({timeout: 15000});
  await expect(notice).toContainText('运行错误详情');
  await expect(notice).not.toHaveText('');
  await notice.getByRole('button', {name: '检查模型服务配置'}).click();
  await expect(page).toHaveURL(/#\/settings\/providers$/);
  await expect(page.getByRole('heading', {name: '模型与供应商'})).toBeVisible();
});