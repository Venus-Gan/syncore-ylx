import {mkdir, rm, stat} from 'node:fs/promises';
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

test('creates, renames, switches, archives and permanently deletes a workspace without deleting its directory', async ({page, request}) => {
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const initial = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const initialName = initial.workspaces[0].name;
  const path = resolve('../../.archify/workbench-e2e/workspaces', 'workspace-' + Date.now());
  const name = 'E2E 工作区 ' + Date.now();

  // 原生目录选择器需要真实用户操作；API 创建仍覆盖后续浏览器管理流程。
  const created = await request.post('/api/workbench/workspaces', {data: {root_path: path, name}});
  expect(created.ok()).toBeTruthy();
  const workspace = await created.json();
  await page.reload();

  const scope = sidebar.getByLabel('工作区范围');
  await scope.selectOption(workspace.id);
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
  await expect(page.getByRole('menuitem', {name: /归档工作区/})).toBeEnabled();
  await page.keyboard.press('Escape');

  await scope.selectOption(initial.workspaces[0].id);
  await expect(scope.locator('option:checked')).toHaveText(initialName);

  // 切到全部工作区后，非当前工作区才有独立的更多操作入口。
  await scope.selectOption('__all__');
  await sidebar.getByRole('button', {name: '「' + renamed + '」更多操作'}).click();
  await page.getByRole('menuitem', {name: '归档工作区'}).click();
  await sidebar.getByRole('button', {name: '已归档'}).click();
  const archiveSection = sidebar.getByRole('region', {name: '已归档工作区'});
  const archivedRow = archiveSection.locator('.nav-archive-row').filter({hasText: renamed});
  await expect(archivedRow).toBeVisible();
  await archivedRow.getByRole('button', {name: '永久删除'}).click();
  const remove = page.getByRole('dialog', {name: '永久删除工作区'});
  await expect(remove.getByText('Agent Home')).toHaveCount(0);
  await remove.getByRole('button', {name: '永久删除'}).click();
  await expect(archivedRow).toHaveCount(0);

  const remaining = await request.get('/api/workbench/workspaces').then(response => response.json());
  expect(remaining.some((item: {id: string}) => item.id === workspace.id)).toBe(false);
  expect((await stat(path)).isDirectory()).toBe(true);
  await rm(path, {recursive: true, force: true});
});

test('renames a conversation, keeps the manual title after the first run, archives and permanently deletes it', async ({page}) => {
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
  await page.getByRole('menuitem', {name: '归档会话'}).click();
  await sidebar.getByRole('button', {name: '已归档'}).click();
  const archiveSection = sidebar.getByRole('region', {name: '已归档会话'});
  const archivedRow = archiveSection.locator('.nav-archive-row').filter({hasText: title});
  await expect(archivedRow).toBeVisible();
  await archivedRow.getByRole('button', {name: '永久删除'}).click();
  const dialog = page.getByRole('dialog', {name: '永久删除会话'});
  await dialog.getByRole('button', {name: '永久删除'}).click();
  await expect(archivedRow).toHaveCount(0);
  await sidebar.getByRole('button', {name: '返回会话列表'}).click();
  await expect(sidebar.getByText(title)).toHaveCount(0);
});

test('configures a local provider with write-only credential and binds a model', async ({page, request}) => {
  await mkdir(output, {recursive: true});
  const beforeBind = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const originalConversation = beforeBind.snapshot.conversation;

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  const settings = page.getByRole('region', {name: '模型与密钥'});
  await expect(settings).toBeVisible();

  await settings.getByRole('button', {name: '添加 Provider'}).click();
  await expect(settings.getByLabel('服务模板')).toBeVisible();
  await expect(settings.getByRole('button', {name: /自定义服务/})).toBeVisible();
  await expect(settings.getByRole('button', {name: /DeepSeek/})).toBeVisible();
  await settings.getByLabel('显示名').fill('E2E Local Provider');
  await settings.getByLabel('Base URL').fill('http://127.0.0.1:9/v1');
  await settings.getByLabel('API Key').fill('sk-e2e-secret');
  await settings.getByLabel('手动添加模型 ID').fill('e2e-model');
  await settings.getByRole('button', {name: '添加', exact: true}).click();
  await settings.getByRole('button', {name: '保存'}).click();

  await expect(settings.locator('.provider-save-success')).toContainText('已保存 E2E Local Provider，可返回对话并选择模型');
  await expect(settings.getByRole('button', {name: '返回对话并选择模型'})).toBeVisible();
  await expect(settings.getByText('E2E Local Provider', {exact: true})).toBeVisible();
  await expect(settings.locator('.provider-card-meta').filter({hasText: '已保存密钥'})).toBeVisible();
  await expect(settings.getByText('sk-e2e-secret')).toHaveCount(0);

  await page.screenshot({path: output + '/provider-dark.png', fullPage: true, animations: 'disabled'});

  const providerList = await request.get('/api/workbench/providers').then(response => response.text());
  expect(providerList).not.toContain('sk-e2e-secret');

  await page.getByRole('button', {name: '返回对话', exact: true}).click();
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

test('edits ordinary Workspace runtime config through settings', async ({page, request}) => {
  // 共享 E2E 后端会跨用例保留 Run；先结算活动 Run，避免把其他用例的运行状态当成配置冲突。
  const conversations = await request.get('/api/workbench/conversations').then(response => response.json());
  for (const conversation of conversations) {
    if (!conversation.active_run_status) continue;
    const snapshot = await request.get('/api/workbench/conversations/' + conversation.id + '/snapshot')
      .then(response => response.json());
    if (!snapshot.active_run_id) continue;
    await request.post('/api/workbench/runs/' + snapshot.active_run_id + '/cancel');
    await expect.poll(async () => (
      await request.get('/api/workbench/runs/' + snapshot.active_run_id)
    ).json()).toMatchObject({status: 'cancelled'});
  }
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const workspaceId = bootstrap.current_workspace_id;
  const configPath = '/api/workbench/workspaces/' + workspaceId + '/runtime-config';
  const original = await request.get(configPath).then(response => response.json());
  const nextPrompt = 'E2E Workspace 提示词 ' + Date.now();

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '工作区运行配置'}).click();
  const panel = page.getByRole('region', {name: 'Workspace 运行配置'});
  await expect(panel).toBeVisible();
  await panel.getByLabel('Workspace 提示词').fill(nextPrompt);
  await panel.getByRole('button', {name: '保存运行配置'}).click();
  await expect(panel.getByRole('status')).toContainText('已保存');

  const updated = await request.get(configPath).then(response => response.json());
  expect(updated.prompt).toBe(nextPrompt);
  expect(updated.runtime_revision).toBe(original.runtime_revision + 1);

  const restored = await request.patch(configPath, {
    data: {prompt: original.prompt, expected_revision: updated.runtime_revision},
  });
  expect(restored.ok()).toBeTruthy();
});

test('deletes an idle provider, clears the current selection and preserves conversation history', async ({page, request}) => {
  const created = await request.post('/api/workbench/providers', {
    data: {
      name: 'E2E Delete Provider',
      protocol: 'openai-chat',
      base_url: 'http://127.0.0.1:9/v1',
      credential: 'sk-e2e-delete',
      models: [{id: 'delete-model', display_name: 'delete-model'}],
    },
  });
  expect(created.ok()).toBeTruthy();
  const provider = await created.json();
  const providerId = provider.id;
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const conversation = bootstrap.snapshot.conversation;
  const selected = await request.patch('/api/workbench/conversations/' + conversation.id + '/model', {
    data: {provider_id: providerId, model: 'delete-model'},
  });
  expect(selected.ok()).toBeTruthy();
  const run = await request.post('/api/workbench/conversations/' + conversation.id + '/runs', {
    data: {message: '保留这段历史', operation_id: 'delete-provider-history-0001'},
  });
  expect(run.ok()).toBeTruthy();
  const runId = (await run.json()).run.id;
  await expect.poll(async () => (await (await request.get('/api/workbench/runs/' + runId)).json()).status).toBe('succeeded');

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  const settings = page.getByRole('region', {name: '模型与密钥'});
  const card = settings.locator('li.provider-card').filter({hasText: 'E2E Delete Provider'});
  await card.getByRole('button', {name: '删除'}).click();
  await expect(card).toHaveCount(0);
  await expect(settings.getByRole('alert')).toHaveCount(0);

  await page.getByRole('button', {name: '返回对话', exact: true}).click();
  await expect(page.locator('.model-picker-trigger')).not.toContainText('E2E Delete Provider');
  const afterDelete = await request.get('/api/workbench/bootstrap').then(response => response.json());
  expect(afterDelete.snapshot.conversation.provider_id).toBeNull();
  expect(afterDelete.snapshot.conversation.model).toBeNull();
  await page.reload();
  await expect(page.getByRole('region', {name: '会话消息'}).getByText('保留这段历史')).toBeVisible();
});
