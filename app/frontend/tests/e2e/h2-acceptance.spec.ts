import {mkdirSync} from 'node:fs';
import {join} from 'node:path';
import type {APIRequestContext, Page} from '@playwright/test';
import {expect, test as base} from './fixtures';

type H2Fixtures = {
  browserErrors: string[];
  profileRequests: string[];
  pristineWorkspace: string;
};

const test = base.extend<H2Fixtures>({
  browserErrors: async ({page}, use) => {
    const errors: string[] = [];
    page.on('console', message => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', error => errors.push(error.message));
    await use(errors);
    expect(errors, '浏览器 console/page error 必须为 0').toEqual([]);
  },
  profileRequests: async ({page}, use) => {
    const requests: string[] = [];
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (path.includes('/profiles')) requests.push(path);
    });
    await use(requests);
    expect(requests, '前端不得再请求旧 /profiles').toEqual([]);
  },
  // 验收用例会为隔离创建临时 Workspace；结束后恢复原当前 Workspace，
  // 避免影响同一次全量 Playwright 中依赖默认工作区的既有用例。
  pristineWorkspace: [async ({request}, use) => {
    const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
    const original = bootstrap.current_workspace_id as string;
    await use(original);
    if (original) await request.post('/api/workbench/workspaces/' + original + '/activate');
  }, {auto: true}],
});

const INPUT = /描述一个任务/;

function stamp() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

async function createExpert(request: APIRequestContext, name: string) {
  const response = await request.post('/api/workbench/experts', {
    data: {name, prompt: '你是 H2 验收专家。'},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{id: string; name: string}>;
}

async function createWorkspace(request: APIRequestContext, name: string, suffix: string) {
  const root = join(process.env.SYNCore_E2E_WORKSPACE_DIR!, 'h2-' + suffix);
  mkdirSync(root, {recursive: true});
  const response = await request.post('/api/workbench/workspaces', {
    data: {name, root_path: root},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{id: string; name: string; root_path: string}>;
}

async function freshWorkspace(request: APIRequestContext, label: string) {
  const suffix = label + '-' + stamp();
  const workspace = await createWorkspace(request, 'H2 隔离工作区 ' + suffix, suffix);
  const activated = await request.post('/api/workbench/workspaces/' + workspace.id + '/activate');
  expect(activated.ok(), await activated.text()).toBeTruthy();
  return workspace;
}

async function createConversation(request: APIRequestContext, title: string, workspaceId: string) {
  const response = await request.post('/api/workbench/conversations', {
    data: {title, workspace_id: workspaceId},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{id: string; title: string}>;
}

async function createInstance(request: APIRequestContext, workspaceId: string, expertId: string) {
  const response = await request.post('/api/workbench/workspace-experts', {
    data: {workspace_id: workspaceId, expert_id: expertId},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{id: string; runtime_home: string}>;
}

async function snapshot(request: APIRequestContext, conversationId: string) {
  const response = await request.get('/api/workbench/conversations/' + conversationId + '/snapshot');
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{
    conversation: {
      id: string;
      title: string;
      participants: Array<{workspace_expert_id: string; workspace_expert_archived_at: string | null}>;
      next_composition: {primary_workspace_expert_id: string | null} | null;
    };
    messages: Array<{role: string; content: string}>;
    runs: Array<{id: string; status: string}>;
  }>;
}

async function waitForSettledRuns(
  request: APIRequestContext,
  conversationId: string,
  expected: number,
) {
  await expect.poll(async () => {
    const current = await snapshot(request, conversationId);
    return current.runs.filter(run => ['succeeded', 'failed', 'cancelled', 'interrupted'].includes(run.status)).length;
  }, {timeout: 30000}).toBeGreaterThanOrEqual(expected);
  return snapshot(request, conversationId);
}

async function openConversation(page: Page, title: string) {
  await page.goto('/');
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  await sidebar.locator('.conversation-item', {hasText: title}).first().click();
  await expect(page.locator('.stage-ruler')).toContainText('CONVERSATION');
}

async function sendPrompt(page: Page, text: string) {
  const input = page.getByPlaceholder(INPUT);
  await input.fill(text);
  await page.getByRole('button', {name: '发起运行'}).click();
}

async function runSnapshot(request: APIRequestContext, runId: string) {
  const response = await request.get('/api/workbench/runs/' + runId);
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{
    id: string;
    status: string;
    attempts: Array<{
      attempt_no: number;
      execution_snapshot_id: string;
      snapshot: {scope_kind: string; scope_id: string; model: string} | null;
    }>;
  }>;
}

test('普通 Workspace 无参与者可运行且只产生 Workspace 快照', async ({page, request}) => {
  test.setTimeout(60000);
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const workspaceId = bootstrap.current_workspace_id as string;
  const conversation = bootstrap.snapshot.conversation as {id: string};
  const current = await snapshot(request, conversation.id);
  expect(current.conversation.participants).toEqual([]);
  expect(current.conversation.next_composition).toBeNull();

  await openConversation(page, conversation.title ?? bootstrap.snapshot.conversation.title);
  const marker = '普通 Workspace 验收 ' + stamp();
  await sendPrompt(page, marker);
  const settled = await waitForSettledRuns(request, conversation.id, 1);
  expect(settled.messages.some(message => message.content.includes(marker))).toBeTruthy();
  const run = settled.runs[0];
  const detail = await runSnapshot(request, run.id);
  expect(detail.attempts[0].snapshot?.scope_kind).toBe('workspace');
  expect(detail.attempts[0].snapshot?.scope_id).toBe(workspaceId);
});

test('Expert 直属多会话共享定义但历史与 checkpoint 隔离，归档后历史仍可读', async ({page, request, browserErrors}) => {
  test.setTimeout(90000);
  const expertName = 'H2 直属专家 ' + stamp();
  await page.goto('/#/settings/experts');
  await page.getByRole('button', {name: '新建 Expert'}).click();
  await page.getByLabel('Expert 名称').fill(expertName);
  await page.getByLabel('Expert 描述').fill('直属多会话验收');
  await page.getByLabel('Expert 提示词').fill('你是直属多会话验收专家。');
  await page.getByRole('button', {name: '创建 Expert'}).click();
  await expect(page.locator('.expert-card', {hasText: expertName})).toBeVisible();

  const experts = await request.get('/api/workbench/experts').then(response => response.json()) as Array<{
    id: string;
    name: string;
  }>;
  const expertId = experts.find(item => item.name === expertName)!.id;
  await page.locator('.expert-card', {hasText: expertName}).locator('.expert-card-main').click();
  await page.getByRole('button', {name: '新建直属会话'}).click();
  await expect(page.getByRole('complementary', {name: '工作区与会话'})).toContainText('专家 · ' + expertName);

  await expect.poll(async () => request
    .get('/api/workbench/conversations?expert_owner_id=' + expertId)
    .then(response => response.json())
    .then((items: unknown[]) => items.length)).toBe(1);
  const firstTitle = '直属甲 ' + stamp();
  const secondTitle = '直属乙 ' + stamp();
  let conversations = await request
    .get('/api/workbench/conversations?expert_owner_id=' + expertId)
    .then(response => response.json()) as Array<{id: string; title: string}>;
  await request.patch('/api/workbench/conversations/' + conversations[0].id, {data: {title: firstTitle}});
  const secondResponse = await request.post('/api/workbench/experts/' + expertId + '/conversations', {
    data: {title: secondTitle},
  });
  expect(secondResponse.ok(), await secondResponse.text()).toBeTruthy();
  conversations = await request
    .get('/api/workbench/conversations?expert_owner_id=' + expertId)
    .then(response => response.json()) as Array<{id: string; title: string}>;
  expect(conversations).toHaveLength(2);
  const firstConversation = conversations.find(item => item.title === firstTitle)!;
  const secondConversation = conversations.find(item => item.title === secondTitle)!;

  await openConversation(page, firstTitle);
  await sendPrompt(page, '直属甲的独立消息 ' + stamp());
  await waitForSettledRuns(request, firstConversation.id, 1);
  await openConversation(page, secondTitle);
  await sendPrompt(page, '直属乙的独立消息 ' + stamp());
  await waitForSettledRuns(request, secondConversation.id, 1);
  const first = await snapshot(request, firstConversation.id);
  const second = await snapshot(request, secondConversation.id);
  expect(first.messages.some(message => message.content.includes('直属甲的独立消息'))).toBeTruthy();
  expect(first.messages.some(message => message.content.includes('直属乙的独立消息'))).toBeFalsy();
  expect(second.messages.some(message => message.content.includes('直属乙的独立消息'))).toBeTruthy();
  expect(second.messages.some(message => message.content.includes('直属甲的独立消息'))).toBeFalsy();

  await page.goto('/#/settings/experts');
  await page.locator('.expert-card', {hasText: expertName}).locator('.expert-card-main').click();
  await page.getByRole('button', {name: '归档', exact: true}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('Expert 已归档');
  await expect(page.getByRole('button', {name: '新建直属会话'})).toBeDisabled();
  await openConversation(page, firstTitle);
  await expect(page.getByRole('region', {name: '会话消息'})).toContainText('直属甲的独立消息');
  expect(browserErrors).toEqual([]);
});

test('WorkspaceExpert 参与、next_composition 主执行者切换与历史不变', async ({page, request}) => {
  test.setTimeout(90000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 主执行者专家 ' + suffix);
  const workspace = await freshWorkspace(request, 'main-switch');
  const workspaceId = workspace.id;
  const conversation = await createConversation(request, 'H2 切换会话 ' + suffix, workspaceId);

  await page.goto('/#/settings/experts');
  const selector = page.getByLabel('加入工作区的 Expert');
  await selector.selectOption(expert.id);
  await page.getByRole('button', {name: '加入当前工作区'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('专家实例已加入当前 Workspace');
  const instances = await request
    .get('/api/workbench/workspace-experts?workspace_id=' + workspaceId)
    .then(response => response.json()) as Array<{id: string; expert_id: string}>;
  const instance = instances.find(item => item.expert_id === expert.id)!;

  await openConversation(page, conversation.title);
  await page.getByRole('tab', {name: /计划/}).click();
  await page.getByRole('button', {name: '调整参与者'}).click();
  await page.getByRole('checkbox', {name: '参与者 ' + expert.name}).check();
  await expect.poll(async () => (await snapshot(request, conversation.id)).conversation.next_composition
    ?.primary_workspace_expert_id).toBe(instance.id);
  await page.getByLabel('主执行者', {exact: true}).selectOption(instance.id);
  await expect.poll(async () => (await snapshot(request, conversation.id)).conversation.next_composition
    ?.primary_workspace_expert_id).toBe(instance.id);

  await sendPrompt(page, '专家主执行 ' + suffix);
  let settled = await waitForSettledRuns(request, conversation.id, 1);
  const firstRun = await runSnapshot(request, settled.runs[0].id);
  expect(firstRun.attempts[0].snapshot?.scope_kind).toBe('workspace_expert');
  expect(firstRun.attempts[0].snapshot?.scope_id).toBe(instance.id);
  const summary = page.locator('details.run-trace.is-settled summary').last();
  await expect(summary).toBeVisible({timeout: 15000});
  await summary.click();
  await expect(page.getByText(new RegExp('执行者 · WorkspaceExpert ' + instance.id))).toBeVisible({timeout: 15000});
  await expect(page.locator('details.run-trace.is-settled').last()).toContainText('第 1 次执行');

  await page.getByRole('tab', {name: /计划/}).click();
  if (!(await page.getByLabel('主执行者', {exact: true}).isVisible().catch(() => false))) {
    await page.getByRole('button', {name: '调整参与者'}).click();
  }
  await page.getByLabel('主执行者', {exact: true}).selectOption('');
  await expect.poll(async () => (await snapshot(request, conversation.id)).conversation.next_composition
    ?.primary_workspace_expert_id).toBeNull();
  await sendPrompt(page, '回到 Workspace 主 Agent ' + suffix);
  settled = await waitForSettledRuns(request, conversation.id, 2);
  const secondRun = await runSnapshot(request, settled.runs.find(run => run.id !== firstRun.id)!.id);
  expect(secondRun.attempts[0].snapshot?.scope_kind).toBe('workspace');
  expect((await runSnapshot(request, firstRun.id)).attempts[0].snapshot?.scope_kind).toBe('workspace_expert');
});

test('同一 Expert 多 Workspace 实例隔离且跨 Workspace 加入被拒绝', async ({page, request}) => {
  test.setTimeout(60000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 多 Workspace 专家 ' + suffix);
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const firstWorkspace = bootstrap.current_workspace_id as string;
  const secondWorkspace = await createWorkspace(request, 'H2 第二工作区 ' + suffix, suffix);
  const firstInstance = await createInstance(request, firstWorkspace, expert.id);
  const secondInstance = await createInstance(request, secondWorkspace.id, expert.id);
  expect(firstInstance.id).not.toBe(secondInstance.id);
  expect(firstInstance.runtime_home).not.toBe(secondInstance.runtime_home);

  const firstList = await request
    .get('/api/workbench/workspace-experts?workspace_id=' + firstWorkspace)
    .then(response => response.json()) as Array<{id: string; expert_id: string}>;
  const secondList = await request
    .get('/api/workbench/workspace-experts?workspace_id=' + secondWorkspace.id)
    .then(response => response.json()) as Array<{id: string; expert_id: string}>;
  expect(firstList.filter(item => item.expert_id === expert.id).map(item => item.id)).toEqual([firstInstance.id]);
  expect(secondList.filter(item => item.expert_id === expert.id).map(item => item.id)).toEqual([secondInstance.id]);

  const conversation = await createConversation(request, 'H2 跨 Workspace 会话 ' + suffix, firstWorkspace);
  const rejected = await request.post('/api/workbench/conversations/' + conversation.id + '/participants', {
    data: {workspace_expert_id: secondInstance.id},
  });
  expect(rejected.status()).toBe(409);
  expect((await rejected.json()).error.code).toBe('workspace_expert_workspace_mismatch');

  await request.post('/api/workbench/workspaces/' + secondWorkspace.id + '/activate');
  await page.goto('/#/settings/experts');
  await expect(page.locator('.workspace-expert-row', {hasText: expert.name})).toBeVisible();
  await request.post('/api/workbench/workspaces/' + firstWorkspace + '/activate');
});

test('WorkspaceExpert 归档后不能加入新会话但历史 Run 仍可读', async ({page, request}) => {
  test.setTimeout(60000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 归档实例专家 ' + suffix);
  const workspace = await freshWorkspace(request, 'archive');
  const workspaceId = workspace.id;
  const instance = await createInstance(request, workspaceId, expert.id);
  const conversation = await createConversation(request, 'H2 归档历史会话 ' + suffix, workspaceId);
  const attached = await request.post('/api/workbench/conversations/' + conversation.id + '/participants', {
    data: {workspace_expert_id: instance.id},
  });
  expect(attached.ok(), await attached.text()).toBeTruthy();
  await request.patch('/api/workbench/conversations/' + conversation.id + '/next-composition', {
    data: {
      primary_workspace_expert_id: instance.id,
      participant_workspace_expert_ids: [instance.id],
    },
  });
  const created = await request.post('/api/workbench/conversations/' + conversation.id + '/runs', {
    data: {message: '归档前历史运行 ' + suffix, operation_id: 'e2e-archive-' + suffix},
  });
  expect(created.status(), await created.text()).toBe(202);
  await waitForSettledRuns(request, conversation.id, 1);

  await page.goto('/#/settings/experts');
  const row = page.locator('.workspace-expert-row', {hasText: expert.name});
  await row.getByRole('button', {name: '归档实例'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('实例已归档');

  const newConversation = await createConversation(request, 'H2 归档后新会话 ' + suffix, workspaceId);
  const rejected = await request.post('/api/workbench/conversations/' + newConversation.id + '/participants', {
    data: {workspace_expert_id: instance.id},
  });
  expect(rejected.status()).toBe(409);
  expect((await rejected.json()).error.code).toBe('workspace_expert_archived');

  const historical = await snapshot(request, conversation.id);
  expect(historical.messages.some(message => message.content.includes('归档前历史运行'))).toBeTruthy();
  await openConversation(page, historical.conversation.title);
  await expect(page.getByRole('region', {name: '会话消息'})).toContainText('归档前历史运行');
});

test('MemoryCommit 可显式提交、审查、撤销与删除', async ({page}) => {
  test.setTimeout(60000);
  const marker = 'H2 长期记忆验收 ' + stamp();
  await page.goto('/#/settings/memory');
  await expect(page.getByRole('heading', {name: '长期记忆', level: 1})).toBeVisible();
  await page.getByLabel('长期记忆内容').fill(marker);
  await page.getByRole('button', {name: '提交 MemoryCommit'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('长期记忆已显式提交');
  const row = page.locator('.memory-row', {hasText: marker});
  await expect(row).toContainText('待审查');

  await row.getByRole('button', {name: '通过'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('长期记忆已通过审查');
  await expect(row).toContainText('已通过');

  await row.getByRole('button', {name: '撤销'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('长期记忆已撤销');
  await expect(page.locator('.memory-row', {hasText: marker})).toHaveCount(0);
  await page.getByLabel('显示已撤销').check();
  const revoked = page.locator('.memory-row', {hasText: marker});
  await expect(revoked).toContainText('已撤销');

  await revoked.getByRole('button', {name: '删除'}).click();
  await expect(page.locator('.runtime-save-success')).toContainText('长期记忆已软删除');
  await page.getByLabel('显示已删除').check();
  await expect(page.locator('.memory-row', {hasText: marker})).toContainText('已删除');
});

test('ask_expert 在主 Run 内展示调用树且不创建侧栏 Conversation', async ({page, request}) => {
  test.setTimeout(90000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 子调用专家 ' + suffix);
  const workspace = await freshWorkspace(request, 'ask-expert');
  const workspaceId = workspace.id;
  const instance = await createInstance(request, workspaceId, expert.id);
  const conversation = await createConversation(request, 'H2 ask_expert 会话 ' + suffix, workspaceId);
  const before = await request
    .get('/api/workbench/conversations?workspace_id=' + workspaceId)
    .then(response => response.json()) as unknown[];

  await openConversation(page, conversation.title);
  await sendPrompt(page, 'ASK_EXPERT:' + instance.id);
  const settled = await waitForSettledRuns(request, conversation.id, 1);
  expect(settled.messages.some(message => message.content.includes('主 Agent 收到'))).toBeTruthy();

  const traceResponse = await request.get('/api/workbench/runs/' + settled.runs[0].id + '/trace');
  expect(traceResponse.ok()).toBeTruthy();
  const trace = await traceResponse.json() as {invocations: Array<{workspace_expert_id: string; status: string}>};
  expect(trace.invocations).toHaveLength(1);
  expect(trace.invocations[0].workspace_expert_id).toBe(instance.id);
  expect(trace.invocations[0].status).toBe('succeeded');
  const after = await request
    .get('/api/workbench/conversations?workspace_id=' + workspaceId)
    .then(response => response.json()) as unknown[];
  expect(after).toHaveLength(before.length);

  const summary = page.locator('details.run-trace.is-settled summary').last();
  await expect(summary).toBeVisible({timeout: 15000});
  await summary.click();
  await expect(page.getByText('专家调用树', {exact: false})).toBeVisible();
  await expect(page.locator('.run-trace-invocations')).toContainText('已完成');
});
