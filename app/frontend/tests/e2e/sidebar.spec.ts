import {mkdir} from 'node:fs/promises';
import {expect, test} from './fixtures';

const output = '../../.archify/workbench-after';

test.beforeEach(async ({page}) => {
  await page.addInitScript(() => {
    if (!localStorage.getItem('syncore-theme')) localStorage.setItem('syncore-theme', 'dark');
  });
  await page.goto('/');
  await expect(page.getByRole('complementary', {name: '工作区与会话'})).toBeVisible();
});

test('groups the sidebar by workspace and keeps the active item marked', async ({page, request}) => {
  await mkdir(output, {recursive: true});
  const workspaces = await (await request.get('/api/workbench/workspaces')).json();
  expect(workspaces.length).toBeGreaterThan(0);
  const title = 'Sidebar ' + Date.now().toString();
  const created = await request.post('/api/workbench/conversations', {
    data: {title, workspace_id: workspaces[0].id},
  });
  expect(created.ok()).toBeTruthy();

  await page.reload();
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const scope = sidebar.getByLabel('工作区范围');
  await scope.selectOption('__all__');
  await expect(scope.locator('option:checked')).toHaveText('全部工作区');
  const item = sidebar.locator('.conversation-item', {hasText: title});
  await item.click();
  await expect(item).toHaveAttribute('aria-current', 'true');
  const workspacePath = sidebar
    .locator('.workspace-group', {hasText: workspaces[0].name})
    .locator('.workspace-path');
  await expect(workspacePath).toHaveAttribute('title', workspaces[0].root_path);
  await expect(workspacePath).toHaveText(/workspace$/);

  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.screenshot({path: output + '/desktop-dark.png', fullPage: true, animations: 'disabled'});
  await sidebar.screenshot({path: output + '/sidebar-dark.png', animations: 'disabled'});

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /明亮/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', {name: '返回对话'}).click();
  await expect(sidebar).toBeVisible();
  await page.screenshot({path: output + '/desktop-light.png', fullPage: true, animations: 'disabled'});
  await sidebar.screenshot({path: output + '/sidebar-light.png', animations: 'disabled'});
});

test('creates a conversation in the active workspace and follows the renamed title', async ({page, request}) => {
  const before = await (await request.get('/api/workbench/conversations')).json();
  const active = await (await request.get('/api/workbench/bootstrap')).json();
  const workspaceId = active.snapshot.conversation.workspace_id;

  await page.getByRole('button', {name: '新建对话'}).first().click();
  const created = page
    .getByRole('complementary', {name: '工作区与会话'})
    .locator('.conversation-item', {hasText: '未命名探索'})
    .first();
  await expect(created).toHaveAttribute('aria-current', 'true');
  const after = await (await request.get('/api/workbench/conversations')).json();
  const fresh = after.find((item: {id: string}) => !before.some((old: {id: string}) => old.id === item.id));
  expect(fresh.workspace_id).toBe(workspaceId);

  const message = '左栏标题同步 ' + Date.now().toString();
  await page.getByPlaceholder(/描述一个任务/).fill(message);
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.locator('.conversation-item', {hasText: message})).toHaveAttribute('aria-current', 'true');
  await expect(page.getByRole('button', {name: /未命名探索/})).toHaveCount(0);
});