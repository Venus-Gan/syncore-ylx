import {mkdir} from 'node:fs/promises';
import {expect, test} from './fixtures';

const output = '../../.archify/workbench-after';

test.beforeEach(async ({page, request}) => {
  const title = 'M1 ' + Date.now().toString();
  const created = await request.post('/api/workbench/conversations', {data: {title}});
  expect(created.ok()).toBeTruthy();
  await page.addInitScript(() => {
    if (!localStorage.getItem('syncore-theme')) localStorage.setItem('syncore-theme', 'dark');
  });
  await page.goto('/');
  await page.locator('.conversation-item', {hasText: title}).click();
  await expect(page.getByText('让想法')).toBeVisible();
});

test('renders workspace dialogs through a body portal and settings full-screen at required widths', async ({page, request}) => {
  await mkdir(output, {recursive: true});
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const workspace = bootstrap.workspaces.find((item: {id: string}) => item.id === bootstrap.current_workspace_id);
  expect(workspace).toBeTruthy();
  for (const width of [1024, 1200, 1440]) {
    await page.setViewportSize({width, height: 900});
    await page.getByRole('button', {name: '「' + workspace.name + '」更多操作'}).click();
    await page.getByRole('menuitem', {name: '重命名工作区'}).click();
    const dialog = page.getByRole('dialog', {name: '重命名工作区'});
    await expect(dialog).toBeVisible();
    const box = await dialog.boundingBox();
    expect(box).not.toBeNull();
    if (box) {
      expect(box.x).toBeGreaterThan(238);
      expect(Math.abs(box.x + box.width / 2 - width / 2)).toBeLessThan(3);
    }
    expect(await dialog.evaluate(element => element.closest('.navigation-panel') === null)).toBe(true);
    if (width === 1440) {
      await page.screenshot({path: output + '/dialog-dark.png', fullPage: true, animations: 'disabled'});
    }
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
    const settingsPage = page.locator('.settings-page');
    await expect(settingsPage).toBeVisible();
    await expect(page.getByRole('heading', {name: '模型与供应商'})).toBeVisible();
    const settingsBox = await settingsPage.boundingBox();
    expect(settingsBox).not.toBeNull();
    if (settingsBox) {
      expect(settingsBox.x).toBeLessThanOrEqual(60);
      expect(settingsBox.width).toBeGreaterThanOrEqual(width - 60);
    }
    expect(await settingsPage.evaluate(element => element.closest('.navigation-panel') === null)).toBe(true);
    if (width === 1440) {
      await page.screenshot({path: output + '/settings-dark.png', fullPage: true, animations: 'disabled'});
    }
    await page.getByRole('button', {name: '返回对话'}).click();
    await expect(page.getByRole('heading', {name: '模型与供应商'})).toHaveCount(0);
  }
});

test('resizes, resets, collapses and persists the three-pane layout', async ({page}) => {
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const separator = page.getByRole('separator', {name: '调整左栏宽度'});
  await expect(separator).toHaveAttribute('aria-valuenow', '238');

  await separator.focus();
  await page.keyboard.press('ArrowRight');
  await expect(separator).not.toHaveAttribute('aria-valuenow', '238');
  const resized = await page.evaluate(() =>
    JSON.parse(localStorage.getItem('syncore-workbench-layout') ?? '{}'),
  );
  expect(resized.left).toBe(254);

  await separator.dblclick();
  await expect(separator).toHaveAttribute('aria-valuenow', '238');

  const box = await separator.boundingBox();
  expect(box).not.toBeNull();
  if (box) {
    await page.mouse.move(box.x + box.width / 2, box.y + 120);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 40, box.y + 120);
    await page.mouse.up();
  }
  await expect(separator).toHaveAttribute('aria-valuenow', '278');

  await separator.dblclick();
  await expect(separator).toHaveAttribute('aria-valuenow', '238');

  await page.getByRole('button', {name: '收起左栏'}).click();
  await expect(sidebar).toBeHidden();
  await expect(page.getByRole('button', {name: '展开左栏'})).toHaveAttribute('aria-pressed', 'false');
  await page.reload();
  await expect(page.getByRole('button', {name: '展开左栏'})).toBeVisible();
  await expect(sidebar).toBeHidden();
  await page.getByRole('button', {name: '展开左栏'}).click();
  await expect(sidebar).toBeVisible();

  const inspector = page.locator('.inspector-panel');
  await page.setViewportSize({width: 1024, height: 900});
  await page.getByRole('button', {name: '收起右栏'}).click();
  await expect(inspector).toBeHidden();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await expect(page.getByRole('button', {name: '展开右栏'})).toBeVisible();
  await page.getByRole('button', {name: '展开右栏'}).click();
  await expect(inspector).toBeVisible();
});

test('keeps the three-pane reading surface usable at 1024, 1200 and 1440', async ({page}) => {
  await mkdir(output, {recursive: true});
  for (const width of [1024, 1200, 1440]) {
    await page.setViewportSize({width, height: 900});
    const stage = await page.locator('.conversation-stage').boundingBox();
    const sidebar = await page.locator('.navigation-panel').boundingBox();
    const inspector = await page.locator('.inspector-panel').boundingBox();
    expect(stage).not.toBeNull();
    expect(sidebar).not.toBeNull();
    expect(inspector).not.toBeNull();
    if (stage && sidebar && inspector) {
      // 一级导轨占 56px；1024 宽度下主阅读区仍保留 420px 以上可用宽度。
      expect(stage.width).toBeGreaterThanOrEqual(420);
      expect(sidebar.x + sidebar.width).toBeLessThanOrEqual(stage.x + 1);
      expect(stage.x + stage.width).toBeLessThanOrEqual(inspector.x + 1);
      expect(Math.round(inspector.x + inspector.width)).toBeLessThanOrEqual(width);
    }
    await page.screenshot({path: output + '/layout-' + width + '.png', fullPage: true, animations: 'disabled'});
  }
});

test('recovers received content after an SSE interruption', async ({page}) => {
  let attempts = 0;
  await page.route('**/api/workbench/runs/*/events*', async route => {
    attempts += 1;
    if (attempts === 1) await route.abort('failed');
    else await route.continue();
  });
  await page.getByPlaceholder(/描述一个任务/).fill('你好，工作台');
  await page.getByRole('button', {name: '发起运行'}).click();

  await expect(page.getByText(/工作台已连接/)).toBeVisible({timeout: 15000});
  await expect(page.getByText('运行完成')).toBeVisible({timeout: 15000});
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBeGreaterThanOrEqual(2);
});

test('aligns conversation roles and exposes copy and context controls', async ({page}) => {
  await mkdir(output, {recursive: true});
  await page.getByPlaceholder(/描述一个任务/).fill('你好，工作台');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByText(/工作台已连接/)).toBeVisible({timeout: 15000});
  await expect(page.getByText('运行完成')).toBeVisible({timeout: 15000});

  const stage = await page.locator('.conversation-stage').boundingBox();
  const user = await page.locator('.message-group-user').last().boundingBox();
  const assistant = await page.locator('.message-group-assistant').last().boundingBox();
  expect(stage).not.toBeNull();
  expect(user).not.toBeNull();
  expect(assistant).not.toBeNull();
  if (stage && user && assistant) {
    const middle = stage.x + stage.width / 2;
    expect(user.x + user.width).toBeGreaterThan(middle);
    expect(assistant.x).toBeLessThan(middle);
  }

  await expect(page.getByRole('button', {name: '复制消息'}).first()).toBeAttached();
  await expect(page.getByText('上下文用量', {exact: true})).toBeVisible();
  await expect(page.getByText('未知', {exact: true})).toBeVisible();
  await page.screenshot({path: output + '/conversation-dark.png', fullPage: true, animations: 'disabled'});
});