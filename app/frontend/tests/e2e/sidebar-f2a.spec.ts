import {rm} from 'node:fs/promises';
import {resolve} from 'node:path';
import {expect, test} from './fixtures';

const STORAGE_KEY = 'syncore-nav-collapsed-workspaces-v1';

test('searches across real workspaces without mixing groups and restores collapse state', async ({page, request}) => {
  const stamp = Date.now();
  const firstTitle = '甲组研究记录 ' + stamp;
  const secondTitle = '乙组计划草案 ' + stamp;
  const workspaceName = '证据工作区 ' + stamp;
  const workspacePath = resolve('../../.archify/workbench-f0-f2/workspaces/f2a-' + stamp);

  const createdWorkspace = await request.post('/api/workbench/workspaces', {
    data: {root_path: workspacePath, name: workspaceName},
  });
  expect(createdWorkspace.ok()).toBeTruthy();
  const workspace = await createdWorkspace.json();
  const workspaces = await request.get('/api/workbench/workspaces').then(response => response.json());
  const first = workspaces.find((item: {id: string}) => item.id !== workspace.id);
  expect(first).toBeTruthy();

  for (const data of [
    {title: firstTitle, workspace_id: first.id},
    {title: secondTitle, workspace_id: workspace.id},
  ]) {
    expect((await request.post('/api/workbench/conversations', {data})).ok()).toBeTruthy();
  }

  await request.post('/api/workbench/workspaces/' + first.id + '/activate');
  await page.addInitScript(() => localStorage.setItem('syncore-theme', 'dark'));
  await page.goto('/');
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const scope = sidebar.getByLabel('工作区范围');
  await scope.selectOption('__all__');
  const search = sidebar.getByRole('searchbox', {name: '搜索工作区或会话'});
  await expect(search).toBeVisible();

  await search.fill(firstTitle);
  await expect(sidebar.getByText(firstTitle)).toBeVisible();
  await expect(sidebar.getByText(secondTitle)).toHaveCount(0);
  await expect(sidebar.getByRole('region', {name: workspaceName})).toHaveCount(0);
  await expect(sidebar.getByRole('status')).toHaveText('找到 1 条会话');

  await search.fill(workspaceName);
  await expect(sidebar.getByText(secondTitle)).toBeVisible();
  await expect(sidebar.getByText(firstTitle)).toHaveCount(0);

  await search.press('Escape');
  await expect(search).toHaveValue('');
  await expect(sidebar.getByText(firstTitle)).toBeVisible();

  const group = sidebar.getByRole('region', {name: workspaceName});
  const collapse = group.getByRole('button', {name: '折叠「' + workspaceName + '」'});
  await collapse.click();
  await expect(group.getByRole('button', {name: '展开「' + workspaceName + '」'})).toHaveAttribute('aria-expanded', 'false');
  await expect(group.getByText(secondTitle)).toHaveCount(0);
  const stored = await page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '[]'), STORAGE_KEY);
  expect(stored).toContain(workspace.id);

  await page.reload();
  const restored = page.getByRole('complementary', {name: '工作区与会话'});
  await restored.getByLabel('工作区范围').selectOption('__all__');
  const restoredGroup = restored.getByRole('region', {name: workspaceName});
  await expect(restoredGroup.getByRole('button', {name: '展开「' + workspaceName + '」'})).toHaveAttribute('aria-expanded', 'false');
  await expect(restoredGroup.getByText(secondTitle)).toHaveCount(0);

  await page.evaluate(key => localStorage.setItem(key, '{broken json'), STORAGE_KEY);
  await page.reload();
  const safeSidebar = page.getByRole('complementary', {name: '工作区与会话'});
  await safeSidebar.getByLabel('工作区范围').selectOption('__all__');
  const safeGroup = safeSidebar.getByRole('region', {name: workspaceName});
  await expect(safeGroup.getByRole('button', {name: '折叠「' + workspaceName + '」'})).toHaveAttribute('aria-expanded', 'true');
  await expect(safeGroup.getByText(secondTitle)).toBeVisible();

  await page.keyboard.press('Tab');
  const focusRing = await page.evaluate(() => {
    const active = document.activeElement as HTMLElement;
    const style = getComputedStyle(active);
    return {
      label: active.getAttribute('aria-label') ?? active.textContent?.trim() ?? '',
      outlineStyle: style.outlineStyle,
      outlineWidth: style.outlineWidth,
    };
  });
  expect(focusRing.label.length).toBeGreaterThan(0);
  expect(focusRing.outlineStyle).toBe('solid');
  expect(parseFloat(focusRing.outlineWidth)).toBeGreaterThanOrEqual(2);

  await request.post('/api/workbench/workspaces/' + first.id + '/activate');
  expect((await request.post('/api/workbench/workspaces/' + workspace.id + '/archive')).ok()).toBeTruthy();
  const cleanup = await request.delete('/api/workbench/workspaces/' + workspace.id + '?delete_agent_home=true');
  expect(cleanup.ok()).toBeTruthy();
  await rm(workspacePath, {recursive: true, force: true});
});