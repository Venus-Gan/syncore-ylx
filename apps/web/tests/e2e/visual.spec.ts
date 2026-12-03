import {mkdir} from 'node:fs/promises';
import {expect, test} from '@playwright/test';

const output = '../../.archify/workbench';

test('capture the P0 visual evidence matrix', async ({page, request}) => {
  await mkdir(output, {recursive: true});
  await page.addInitScript(() => {
    if (!localStorage.getItem('syncore-theme')) localStorage.setItem('syncore-theme', 'dark');
  });
  const createConversation = async () => {
    const title = 'Visual ' + Date.now().toString();
    const response = await request.post('/api/workbench/conversations', {data: {title}});
    expect(response.ok()).toBeTruthy();
    await page.goto('/');
    await page.getByRole('button', {name: new RegExp(title)}).click();
    await expect(page.getByText('让想法')).toBeVisible();
  };

  await createConversation();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.screenshot({path: output + '/desktop-dark.png', fullPage: true, animations: 'disabled'});
  await page.getByRole('button', {name: '切换到明亮主题'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.screenshot({path: output + '/desktop-light.png', fullPage: true, animations: 'disabled'});

  await page.getByPlaceholder(/描述一个任务/).fill('展示运行指标表格');
  await page.getByRole('button', {name: '发起运行'}).click();
  const table = page.getByRole('table', {name: 'Run telemetry'});
  await expect(table).toBeVisible({timeout: 15000});
  await expect(page.getByText('让想法')).toHaveCount(0);
  await table.scrollIntoViewIfNeeded();
  await page.screenshot({path: output + '/a2ui-light.png', fullPage: true, animations: 'disabled'});

  await createConversation();
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  const approval = page.getByRole('heading', {name: '允许写入运行报告？'});
  await expect(approval).toBeVisible({timeout: 15000});
  await approval.scrollIntoViewIfNeeded();
  await page.screenshot({path: output + '/hitl-light.png', fullPage: true, animations: 'disabled'});

  await createConversation();
  await page.setViewportSize({width: 390, height: 844});
  await expect(page.getByRole('button', {name: '打开会话导航'})).toBeVisible();
  await page.screenshot({path: output + '/mobile-light.png', fullPage: true, animations: 'disabled'});
});
