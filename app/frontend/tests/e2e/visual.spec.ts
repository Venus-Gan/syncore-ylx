import {mkdir} from 'node:fs/promises';
import {expect, test} from './fixtures';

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
    await page.locator('.conversation-item', {hasText: title}).click();
    await expect(page.getByText('让想法')).toBeVisible();
  };

  await createConversation();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.screenshot({path: output + '/desktop-dark.png', fullPage: true, animations: 'disabled'});
  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /明亮/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', {name: '返回对话'}).click();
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

});