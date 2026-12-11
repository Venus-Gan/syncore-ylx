import {expect, test} from './fixtures';

test('设置页可创建 Expert 并打开新的直属会话', async ({page, request}) => {
  const name = 'E2E CRUD 专家 ' + Date.now();
  let expertId = '';
  try {
    await page.goto('/#/settings/experts');
    await page.getByRole('button', {name: '新建 Expert'}).click();
    await page.getByLabel('Expert 名称').fill(name);
    await page.getByLabel('Expert 描述').fill('端到端创建');
    await page.getByLabel('Expert 提示词').fill('你是端到端测试专家。');
    await page.getByRole('button', {name: '创建 Expert'}).click();

    await expect(page.locator('.expert-card', {hasText: name})).toBeVisible();
    await expect(page.locator('.runtime-save-success')).toContainText('Expert 已创建');
    const experts = await request.get('/api/workbench/experts').then(response => response.json());
    expertId = experts.find((item: {name: string}) => item.name === name).id;

    await page.locator('.expert-card', {hasText: name}).locator('.expert-card-main').click();
    await page.getByRole('button', {name: '新建直属会话'}).click();

    const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
    await expect(sidebar.getByText('专家 · ' + name)).toBeVisible();
    await expect(page.locator('.stage-ruler')).toContainText('CONVERSATION');

    await page.goto('/#/settings/experts');
    await page.locator('.expert-card', {hasText: name}).locator('.expert-card-main').click();
    await page.getByRole('button', {name: '归档', exact: true}).click();
    await expect(page.locator('.runtime-save-success')).toContainText('Expert 已归档');
    const card = page.locator('.expert-card', {hasText: name});
    await expect(card).toContainText('已归档');
    await expect(page.getByRole('button', {name: '新建直属会话'})).toBeDisabled();
  } finally {
    if (expertId) {
      // 先恢复 Expert，才能归档并删除测试产生的直属会话；最后重新归档。
      await request.post('/api/workbench/experts/' + expertId + '/unarchive');
      const conversations = await request
        .get('/api/workbench/conversations?expert_owner_id=' + expertId)
        .then(response => response.json());
      for (const conversation of conversations) {
        const archived = await request.post('/api/workbench/conversations/' + conversation.id + '/archive');
        if (!archived.ok()) throw new Error('E2E 清理会话归档失败: ' + archived.status());
        const deleted = await request.delete('/api/workbench/conversations/' + conversation.id);
        if (!deleted.ok()) throw new Error('E2E 清理会话删除失败: ' + deleted.status());
      }
      await request.post('/api/workbench/experts/' + expertId + '/archive');
    }
  }
});

test('检查器计划页可选择参与者并写入 next_composition', async ({page, request}) => {
  const name = 'E2E 参与者专家 ' + Date.now();
  let expertId = '';
  let instanceId = '';
  let conversationId = '';
  try {
    const created = await request.post('/api/workbench/experts', {
      data: {name, prompt: '你是组合草稿端到端专家。'},
    });
    expect(created.ok()).toBeTruthy();
    expertId = (await created.json()).id;

    const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
    const workspaceId = bootstrap.current_workspace_id as string;
    const added = await request.post('/api/workbench/workspace-experts', {
      data: {workspace_id: workspaceId, expert_id: expertId},
    });
    expect(added.ok()).toBeTruthy();
    instanceId = (await added.json()).id;

    const title = 'E2E 组合会话 ' + Date.now();
    const conversation = await request.post('/api/workbench/conversations', {
      data: {title, workspace_id: workspaceId},
    });
    expect(conversation.ok()).toBeTruthy();
    conversationId = (await conversation.json()).id;

    await page.goto('/#/');
    const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
    await sidebar.getByText(title).click();
    await page.getByRole('tab', {name: /计划/}).click();
    await page.getByRole('button', {name: '调整参与者'}).click();
    await page.getByRole('checkbox', {name: '参与者 ' + name}).check();

    await expect.poll(async () => {
      const snapshot = await request
        .get('/api/workbench/conversations/' + conversationId + '/snapshot')
        .then(response => response.json());
      return snapshot.conversation.next_composition?.primary_workspace_expert_id;
    }).toBe(instanceId);
    await expect(page.getByRole('list', {name: '参与者摘要'})).toContainText(name);
  } finally {
    if (conversationId) {
      await request.post('/api/workbench/conversations/' + conversationId + '/archive');
      await request.delete('/api/workbench/conversations/' + conversationId);
    }
    if (instanceId) {
      await request.post('/api/workbench/workspace-experts/' + instanceId + '/archive');
      await request.delete('/api/workbench/workspace-experts/' + instanceId);
    }
    if (expertId) {
      await request.post('/api/workbench/experts/' + expertId + '/archive');
    }
  }
});

test('设置页可添加、同步并归档 WorkspaceExpert', async ({page, request}) => {
  const name = 'E2E Workspace 专家 ' + Date.now();
  let expertId = '';
  try {
    const created = await request.post('/api/workbench/experts', {
      data: {name, prompt: '你是工作区实例端到端专家。'},
    });
    expect(created.ok()).toBeTruthy();
    expertId = (await created.json()).id;

    await page.goto('/#/settings/experts');
    const selector = page.getByLabel('加入工作区的 Expert');
    await expect(selector).toBeEnabled();
    await selector.selectOption(expertId);
    await page.getByRole('button', {name: '加入当前工作区'}).click();
    await expect(page.locator('.runtime-save-success')).toContainText('专家实例已加入当前 Workspace');

    const row = page.locator('.workspace-expert-row', {hasText: name});
    await expect(row).toContainText('Expert revision 1');

    const updated = await request.patch('/api/workbench/experts/' + expertId, {
      data: {prompt: '更新后的工作区实例提示词。'},
    });
    expect(updated.ok()).toBeTruthy();
    const revision = (await updated.json()).runtime_revision as number;
    await row.getByRole('button', {name: '同步 revision'}).click();
    await expect(page.locator('.runtime-save-success')).toContainText('实例已显式同步到 Expert 最新 revision');
    await expect(row).toContainText('Expert revision ' + revision);

    await row.getByRole('button', {name: '归档实例'}).click();
    await expect(page.locator('.runtime-save-success')).toContainText('实例已归档');
    await expect(page.getByText(name + ' · 已归档实例')).toBeVisible();
  } finally {
    if (expertId) {
      const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
      const workspaceId = bootstrap.current_workspace_id as string;
      const archived = await request
        .get('/api/workbench/workspace-experts?workspace_id=' + encodeURIComponent(workspaceId) + '&archived=true')
        .then(response => response.json()) as Array<{expert_id: string; id: string}>;
      for (const instance of archived) {
        if (instance.expert_id === expertId) {
          await request.delete('/api/workbench/workspace-experts/' + instance.id);
        }
      }
      await request.post('/api/workbench/experts/' + expertId + '/archive');
    }
  }
});