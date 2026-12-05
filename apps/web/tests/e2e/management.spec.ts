import {mkdir, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {expect, test} from '@playwright/test';

const output = '../../.archify/workbench-after';

test.beforeEach(async ({page}) => {
  await page.addInitScript(() => {
    if (!localStorage.getItem('syncore-theme')) localStorage.setItem('syncore-theme', 'dark');
  });
  await page.goto('/');
  await expect(page.getByRole('complementary', {name: '工作区与会话'})).toBeVisible();
});

test('creates, renames, switches and deletes a workspace without deleting its directory', async ({page}) => {
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const initial = await page.request.get('/api/workbench/bootstrap').then(response => response.json());
  const initialName = initial.workspaces[0].name;
  const path = join(tmpdir(), 'syncore-e2e-workspace-' + Date.now());
  const name = 'E2E 工作区 ' + Date.now();

  await page.getByRole('button', {name: '新建工作区'}).click();
  const dialog = page.getByRole('dialog', {name: '新建工作区'});
  await dialog.getByLabel('绝对路径').fill(path);
  await dialog.getByLabel(/名称/).fill(name);
  await dialog.getByRole('button', {name: '创建'}).click();

  await expect(sidebar.getByText(name)).toBeVisible();
  await expect(sidebar.getByRole('button', {name, exact: true})).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByText('这个工作区还没有对话')).toHaveCount(0);
  await expect(page.getByText('新的会话')).toBeVisible();

  await sidebar.getByRole('button', {name: '「' + name + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '重命名工作区'}).click();
  const rename = page.getByRole('dialog', {name: '重命名工作区'});
  const renamed = name + ' 已改';
  await rename.getByLabel('名称').fill(renamed);
  await rename.getByRole('button', {name: '保存'}).click();
  await expect(sidebar.getByText(renamed)).toBeVisible();

  await sidebar.getByRole('button', {name: '「' + renamed + '」更多操作'}).click();
  await expect(page.getByRole('menuitem', {name: /删除工作区/})).toBeDisabled();
  await page.keyboard.press('Escape');

  await sidebar.getByRole('button', {name: initialName, exact: true}).click();
  await expect(sidebar.getByRole('button', {name: initialName, exact: true})).toHaveAttribute('aria-pressed', 'true');

  await sidebar.getByRole('button', {name: '「' + renamed + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '删除工作区…'}).click();
  const remove = page.getByRole('dialog', {name: '删除工作区'});
  await remove.getByLabel('输入「' + renamed + '」以确认').fill(renamed);
  await remove.getByRole('button', {name: '删除工作区'}).click();
  await expect(sidebar.getByText(renamed)).toHaveCount(0);

  await rm(path, {recursive: true, force: true});
});

test('renames a conversation, keeps the manual title after the first run, and deletes it', async ({page}) => {
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  await page.getByRole('button', {name: '新建对话'}).first().click();
  const created = sidebar.locator('.conversation-item', {hasText: '未命名探索'}).first();
  await expect(created).toHaveAttribute('aria-current', 'true');

  await sidebar.getByRole('button', {name: '「未命名探索」更多操作'}).first().click();
  await page.getByRole('menuitem', {name: '重命名', exact: true}).click();
  const title = '手动标题 ' + Date.now();
  const editor = page.getByLabel('会话标题');
  await editor.fill(title);
  await page.getByRole('button', {name: '保存'}).click();
  await expect(sidebar.getByText(title)).toBeVisible();

  await page.getByPlaceholder(/描述一个任务/).fill('这条消息不应覆盖手动标题');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByText('运行完成')).toBeVisible({timeout: 15000});
  await expect(sidebar.getByText(title)).toBeVisible();
  await expect(sidebar.getByText('这条消息不应覆盖手动标题')).toHaveCount(0);

  await sidebar.getByRole('button', {name: '「' + title + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '删除会话…'}).click();
  const dialog = page.getByRole('dialog', {name: '删除会话'});
  await dialog.getByRole('button', {name: '删除会话'}).click();
  await expect(sidebar.getByText(title)).toHaveCount(0);
});

test('configures a local provider with write-only credential and binds a model', async ({page, request}) => {
  await mkdir(output, {recursive: true});
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  await sidebar.getByRole('button', {name: '模型与密钥'}).click();
  const drawer = page.getByRole('dialog', {name: '模型与密钥'});
  await expect(drawer).toBeVisible();

  await drawer.getByRole('button', {name: '添加自定义服务'}).click();
  await drawer.getByLabel('显示名').fill('E2E Local Provider');
  await drawer.getByLabel('Base URL').fill('http://127.0.0.1:9/v1');
  await drawer.getByLabel('API Key').fill('sk-e2e-secret');
  await drawer.getByLabel('手动添加模型 ID').fill('e2e-model');
  await drawer.getByRole('button', {name: '添加', exact: true}).click();
  await drawer.getByRole('button', {name: '保存'}).click();

  await expect(drawer.getByText('E2E Local Provider')).toBeVisible();
  await expect(drawer.getByText(/已保存密钥/)).toBeVisible();
  await expect(drawer.getByText('sk-e2e-secret')).toHaveCount(0);

  await page.screenshot({path: output + '/provider-dark.png', fullPage: true, animations: 'disabled'});

  const providerList = await request.get('/api/workbench/providers').then(response => response.text());
  expect(providerList).not.toContain('sk-e2e-secret');

  await drawer.getByRole('button', {name: '关闭模型与密钥'}).click();
  await expect(drawer).toBeHidden();
  await page.locator('.model-picker-trigger').click();
  const picker = page.getByRole('dialog', {name: '选择模型'});
  await expect(picker).toBeVisible();
  await picker.getByRole('button', {name: /e2e-model/}).click();
  await expect(page.locator('.model-picker-trigger')).toContainText('e2e-model');
  const bound = await request.get('/api/workbench/bootstrap').then(response => response.json());
  expect(bound.snapshot.conversation.model).toBe('e2e-model');
  expect(bound.snapshot.profile.model).toBe('deepseek-chat');

  await page.getByRole('button', {name: '切换到明亮主题'}).click();
  await sidebar.getByRole('button', {name: '模型与密钥'}).click();
  await expect(page.getByRole('dialog', {name: '模型与密钥'})).toBeVisible();
  await page.screenshot({path: output + '/provider-light.png', fullPage: true, animations: 'disabled'});
});