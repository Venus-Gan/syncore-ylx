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

    await expect(page.getByText(name, {exact: true})).toBeVisible();
    await expect(page.getByRole('status')).toContainText('Expert 已创建');
    const experts = await request.get('/api/workbench/experts').then(response => response.json());
    expertId = experts.find((item: {name: string}) => item.name === name).id;

    await page.getByText(name, {exact: true}).click();
    await page.getByRole('button', {name: '新建直属会话'}).click();

    const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
    await expect(sidebar.getByText('专家 · ' + name)).toBeVisible();
    await expect(page.locator('.stage-ruler')).toContainText('CONVERSATION');

    await page.goto('/#/settings/experts');
    await page.getByText(name, {exact: true}).click();
    await page.getByRole('button', {name: '归档'}).click();
    await expect(page.getByRole('status')).toContainText('Expert 已归档');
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
