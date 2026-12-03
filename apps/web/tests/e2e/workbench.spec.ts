import {expect, test} from '@playwright/test';

test.beforeEach(async ({page, request}) => {
  const title = 'E2E ' + Date.now().toString();
  const response = await request.post('/api/workbench/conversations', {data: {title}});
  expect(response.ok()).toBeTruthy();
  await page.goto('/');
  await page.getByRole('button', {name: new RegExp(title)}).click();
  await expect(page.getByText('让想法')).toBeVisible();
});

test('streams a real fake-runtime response and restores it after refresh', async ({page}) => {
  const input = page.getByPlaceholder(/描述一个任务/);
  await input.fill('你好，工作台');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByText(/工作台已连接/)).toBeVisible({timeout: 15000});
  await expect(page.getByText('运行完成')).toBeVisible();
  await page.reload();
  await expect(page.getByText(/工作台已连接/)).toBeVisible();
});

test('renders a trusted A2UI table', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('展示运行指标表格');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('table', {name: 'Run telemetry'})).toBeVisible({timeout: 15000});
  await expect(page.getByRole('cell', {name: '模型推理'})).toBeVisible();
});

test('continues the same run after HITL approval and exposes an artifact', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('heading', {name: '允许写入运行报告？'})).toBeVisible({timeout: 15000});
  await expect(page.getByText('我准备在隔离工作区写入一份运行报告。', {exact: true})).toBeVisible();
  await page.getByRole('button', {name: '批准继续'}).click();
  await expect(page.getByText(/审批已通过/)).toBeVisible({timeout: 15000});
  await expect(page.getByRole('link', {name: /run-.*md/}).last()).toBeVisible();
});

test('switches themes and remains usable on a mobile viewport', async ({page}) => {
  const lightToggle = page.getByRole('button', {name: '切换到明亮主题'});
  if (await lightToggle.count()) await lightToggle.click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.setViewportSize({width: 390, height: 844});
  await expect(page.getByPlaceholder(/描述一个任务/)).toBeVisible();
  await page.getByRole('button', {name: '切换到深色主题'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('cancels an active run without deleting its history', async ({page}) => {
  await page.getByPlaceholder(/描述一个任务/).fill('请持续执行一段较长的流式响应');
  await page.getByRole('button', {name: '发起运行'}).click();
  await page.getByRole('button', {name: '停止运行'}).click();
  await expect(page.getByText('已取消')).toBeVisible({timeout: 15000});
  await expect(page.getByRole('region', {name: '会话消息'}).getByText('请持续执行一段较长的流式响应')).toBeVisible();
});
