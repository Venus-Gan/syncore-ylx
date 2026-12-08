import {mkdir, rm} from 'node:fs/promises';
import {resolve} from 'node:path';
import {expect, test} from './fixtures';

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
  const path = resolve('../../.archify/workbench-e2e/workspaces', 'workspace-' + Date.now());
  const name = 'E2E 工作区 ' + Date.now();

  await page.getByRole('button', {name: '新建工作区'}).click();
  const dialog = page.getByRole('dialog', {name: '新建工作区'});
  await dialog.getByLabel('绝对路径').fill(path);
  await dialog.getByLabel(/名称/).fill(name);
  await dialog.getByRole('button', {name: '创建'}).click();

  const scope = sidebar.getByLabel('工作区范围');
  await expect(scope.locator('option:checked')).toHaveText(name);
  await expect(page.getByText('这个工作区还没有对话')).toHaveCount(0);
  await expect(page.getByText('新的会话')).toBeVisible();

  await sidebar.getByRole('button', {name: '「' + name + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '重命名工作区'}).click();
  const rename = page.getByRole('dialog', {name: '重命名工作区'});
  const renamed = name + ' 已改';
  await rename.getByLabel('名称').fill(renamed);
  await rename.getByRole('button', {name: '保存'}).click();
  await expect(scope.locator('option:checked')).toHaveText(renamed);

  await sidebar.getByRole('button', {name: '「' + renamed + '」更多操作'}).click();
  await expect(page.getByRole('menuitem', {name: /删除工作区/})).toBeDisabled();
  await page.keyboard.press('Escape');

  await scope.selectOption(initial.workspaces[0].id);
  await expect(scope.locator('option:checked')).toHaveText(initialName);

  // 切到全部工作区后，非当前工作区才有独立的更多操作入口。
  await scope.selectOption('__all__');
  await sidebar.getByRole('button', {name: '「' + renamed + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '删除工作区…'}).click();
  const remove = page.getByRole('dialog', {name: '删除工作区'});
  await remove.getByLabel('输入「' + renamed + '」以确认').fill(renamed);
  await remove.getByRole('button', {name: '删除工作区'}).click();
  await expect(scope.locator('option', {hasText: renamed})).toHaveCount(0);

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
  const editor = page.getByLabel(/重命名「未命名探索」/).first();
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
  const beforeBind = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const originalConversation = beforeBind.snapshot.conversation;

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  const settings = page.getByRole('region', {name: '模型与密钥'});
  await expect(settings).toBeVisible();

  await settings.getByRole('button', {name: '添加自定义服务'}).click();
  await settings.getByLabel('显示名').fill('E2E Local Provider');
  await settings.getByLabel('Base URL').fill('http://127.0.0.1:9/v1');
  await settings.getByLabel('API Key').fill('sk-e2e-secret');
  await settings.getByLabel('手动添加模型 ID').fill('e2e-model');
  await settings.getByRole('button', {name: '添加', exact: true}).click();
  await settings.getByRole('button', {name: '保存'}).click();

  await expect(settings.getByText('E2E Local Provider')).toBeVisible();
  await expect(settings.getByText(/已保存密钥/)).toBeVisible();
  await expect(settings.getByText('sk-e2e-secret')).toHaveCount(0);

  await page.screenshot({path: output + '/provider-dark.png', fullPage: true, animations: 'disabled'});

  const providerList = await request.get('/api/workbench/providers').then(response => response.text());
  expect(providerList).not.toContain('sk-e2e-secret');

  await page.getByRole('button', {name: '返回对话'}).click();
  await expect(settings).toBeHidden();
  await page.locator('.model-picker-trigger').click();
  const picker = page.getByRole('dialog', {name: '选择模型'});
  await expect(picker).toBeVisible();
  await picker.getByRole('button', {name: /e2e-model/}).click();
  await expect(page.locator('.model-picker-trigger')).toContainText('e2e-model');
  const bound = await request.get('/api/workbench/bootstrap').then(response => response.json());
  expect(bound.snapshot.conversation.model).toBe('e2e-model');
  expect(bound.snapshot.profile.model).toBe('deepseek-chat');

  // 这会话是后续用例共享的当前会话，绑完模型后必须恢复，避免审批用例误走本地假 Provider。
  await request.patch('/api/workbench/conversations/' + originalConversation.id + '/model', {
    data: {
      provider_id: originalConversation.provider_id,
      model: originalConversation.model,
      thinking: originalConversation.thinking,
    },
  });

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /明亮/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '模型与供应商'}).click();
  await expect(settings).toBeVisible();
  await page.screenshot({path: output + '/provider-light.png', fullPage: true, animations: 'disabled'});
});