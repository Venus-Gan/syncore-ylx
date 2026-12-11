import {spawnSync} from 'node:child_process';
import {copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import type {APIRequestContext, Page} from '@playwright/test';
import {expect, test as base} from './fixtures';

type H2Fixtures = {
  browserErrors: string[];
  profileRequests: string[];
  pristineWorkspace: string;
};

const test = base.extend<H2Fixtures>({
  browserErrors: [async ({page}, use) => {
    const errors: string[] = [];
    page.on('console', message => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', error => errors.push(error.message));
    await use(errors);
    expect(errors, '浏览器 console/page error 必须为 0').toEqual([]);
  }, {auto: true}],
  profileRequests: [async ({page}, use) => {
    const requests: string[] = [];
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (path.includes('/profiles')) requests.push(path);
    });
    await use(requests);
    expect(requests, '前端不得再请求旧 /profiles').toEqual([]);
  }, {auto: true}],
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

type RunComposition = {
  primary_kind: 'workspace' | 'workspace_expert' | 'expert';
  primary_id: string;
  participant_workspace_expert_ids: string[];
  requested_revision: number;
  created_at: string;
  hash: string;
};

type RunDetail = {
  id: string;
  status: string;
  composition: RunComposition | null;
  attempts: Array<{
    id: string;
    attempt_no: number;
    execution_snapshot_id: string;
    snapshot: {
      scope_kind: string;
      scope_id: string;
      model: string;
      runtime_revision: number;
      config_hash: string;
      runtime_home: string;
      memory_namespace: string;
      composition: RunComposition | null;
    } | null;
  }>;
};

function stamp() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

function dataDir() {
  const value = process.env.SYNCore_E2E_DATA_DIR;
  expect(value, 'E2E 必须使用隔离数据根').toBeTruthy();
  return value!;
}

async function createExpert(request: APIRequestContext, name: string, model = 'h2-model-v1') {
  const response = await request.post('/api/workbench/experts', {
    data: {name, prompt: '你是 H2 验收专家。', model},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{
    id: string;
    name: string;
    model: string;
    runtime_revision: number;
    agent_home: string;
  }>;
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

async function createInstance(
  request: APIRequestContext,
  workspaceId: string,
  expertId: string,
  configOverrides: Record<string, unknown> = {},
) {
  const response = await request.post('/api/workbench/workspace-experts', {
    data: {workspace_id: workspaceId, expert_id: expertId, config_overrides: configOverrides},
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{
    id: string;
    expert_id: string;
    workspace_id: string;
    expert_revision: number;
    config_overrides: Record<string, unknown>;
    runtime_home: string;
  }>;
}

async function activateWorkspace(request: APIRequestContext, workspaceId: string) {
  const response = await request.post('/api/workbench/workspaces/' + workspaceId + '/activate');
  expect(response.ok(), await response.text()).toBeTruthy();
}

async function attachParticipant(
  request: APIRequestContext,
  conversationId: string,
  workspaceExpertId: string,
) {
  return request.post('/api/workbench/conversations/' + conversationId + '/participants', {
    data: {workspace_expert_id: workspaceExpertId},
  });
}

async function setNextComposition(
  request: APIRequestContext,
  conversationId: string,
  primary: string | null,
  participants: string[],
) {
  return request.patch('/api/workbench/conversations/' + conversationId + '/next-composition', {
    data: {
      primary_workspace_expert_id: primary,
      participant_workspace_expert_ids: participants,
    },
  });
}

async function startRun(request: APIRequestContext, conversationId: string, message: string) {
  const operationId = 'h2-e2e-' + stamp();
  const response = await request.post('/api/workbench/conversations/' + conversationId + '/runs', {
    data: {message, operation_id: operationId},
  });
  expect(response.status(), await response.text()).toBe(202);
  return response.json() as Promise<{run: RunDetail}>;
}

async function waitForRunStatus(
  request: APIRequestContext,
  runId: string,
  statuses: string[],
) {
  await expect.poll(async () => {
    const response = await request.get('/api/workbench/runs/' + runId);
    expect(response.ok(), await response.text()).toBeTruthy();
    return statuses.includes((await response.json()).status as string);
  }, {timeout: 30000}).toBe(true);
  const response = await request.get('/api/workbench/runs/' + runId);
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<RunDetail>;
}

function checkpointRows(runtimeHome: string) {
  const path = join(runtimeHome, '.octop', 'checkpoints.sqlite');
  expect(existsSync(path), 'fake checkpoint 文件必须存在: ' + path).toBe(true);
  diagnoseWindowsRuntimeLock(runtimeHome, 'after-exists-sync');
  // 在临时副本上查询，绝不在 runtime Home 内留下 SQLite 句柄。
  // Windows 上 node:sqlite 的 DatabaseSync 关闭后句柄释放慢，若直接读原文件，
  // 随后删除该 runtime Home 会持续 [WinError 5] Access is denied。
  const copy = join(mkdtempSync(join(tmpdir(), 'syncore-ckpt-')), 'checkpoints.sqlite');
  try {
    copyFileSync(path, copy);
    diagnoseWindowsRuntimeLock(runtimeHome, 'after-copy-file-sync');
    const database = new DatabaseSync(copy);
    try {
      return database.prepare(
        'SELECT run_id, conversation_id, runtime_id, attempt_id FROM fake_checkpoints ORDER BY created_at',
      ).all() as Array<{run_id: string; conversation_id: string; runtime_id: string; attempt_id: string}>;
    } finally {
      database.close();
    }
  } finally {
    rmSync(dirname(copy), {recursive: true, force: true});
  }
}

function diagnoseWindowsRuntimeLock(runtimeHome: string, label: string, includeMetadata = false) {
  if (process.platform !== 'win32') return;
  const prefix = `[DEBUG-h2-win-lock] ${label} selfPid=${process.pid}`;
  const handleExe = process.env.SYNCore_E2E_HANDLE_EXE;
  if (handleExe) {
    const result = spawnSync(handleExe, ['-accepteula', '-nobanner', '-a', runtimeHome], {
      encoding: 'utf8',
      maxBuffer: 4 * 1024 * 1024,
    });
    console.log(`${prefix} handle exit=${result.status} error=${result.error?.message ?? ''}\n${result.stdout}\n${result.stderr}`);
  } else {
    console.log(`${prefix} SYNCore_E2E_HANDLE_EXE 未设置`);
  }
  if (!includeMetadata) return;
  const script = [
    "$targetHome = $env:SYNCore_DEBUG_RUNTIME_HOME",
    "Write-Output ('RUNTIME_HOME=' + $targetHome)",
    "Get-ChildItem -LiteralPath $targetHome -Recurse -Force | ForEach-Object { Write-Output ($_.Attributes.ToString() + ' ' + $_.FullName) }",
    "Get-Acl -LiteralPath $targetHome | Format-List | Out-String | Write-Output",
  ].join('; ');
  const result = spawnSync('pwsh', ['-NoProfile', '-Command', script], {
    encoding: 'utf8',
    env: {...process.env, SYNCore_DEBUG_RUNTIME_HOME: runtimeHome},
    maxBuffer: 4 * 1024 * 1024,
  });
  console.log(`${prefix} metadata exit=${result.status} error=${result.error?.message ?? ''}\n${result.stdout}\n${result.stderr}`);
}

function workspaceRuntimeHome(workspaceId: string) {
  const database = new DatabaseSync(join(dataDir(), 'workbench.db'));
  try {
    const row = database.prepare(
      'SELECT runtime_home FROM workspace_runtime_configs WHERE workspace_id = ?',
    ).get(workspaceId) as {runtime_home: string} | undefined;
    expect(row?.runtime_home, 'WorkspaceRuntimeConfig runtime_home 必须存在').toBeTruthy();
    return row!.runtime_home;
  } finally {
    database.close();
  }
}

function workbenchMemoryRows(ownerKind: string, ownerId: string) {
  const database = new DatabaseSync(join(dataDir(), 'workbench.db'));
  try {
    return database.prepare(
      'SELECT id, owner_kind, owner_id, content, review_status, revoked_at, deleted_at '
      + 'FROM memory_commits WHERE owner_kind = ? AND owner_id = ? ORDER BY revision',
    ).all(ownerKind, ownerId) as Array<{
      id: string;
      owner_kind: string;
      owner_id: string;
      content: string;
      review_status: string;
      revoked_at: string | null;
      deleted_at: string | null;
    }>;
  } finally {
    database.close();
  }
}

async function createMemoryCommit(
  request: APIRequestContext,
  body: {
    owner_kind: 'workspace' | 'expert';
    owner_id: string;
    source_conversation_id: string;
    content: string;
  },
) {
  const response = await request.post('/api/workbench/memory-commits', {
    data: {...body, actor_kind: 'user', actor_id: 'local-user'},
  });
  expect(response.status(), await response.text()).toBe(201);
  return response.json() as Promise<{id: string; owner_kind: string; owner_id: string; content: string}>;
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
    runs: Array<{id: string; status: string; composition: RunComposition | null}>;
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
  return response.json() as Promise<RunDetail>;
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
  expect(detail.composition?.primary_kind).toBe('workspace');
  expect(detail.composition?.participant_workspace_expert_ids).toEqual([]);
  expect(detail.attempts[0].snapshot?.composition).toEqual(detail.composition);
  expect(settled.conversation.participants).toEqual([]);
});

test('Expert 直属多会话共享定义但历史与 checkpoint 隔离，归档后历史仍可读', async ({page, request}) => {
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
    agent_home: string;
  }>;
  const expertRecord = experts.find(item => item.name === expertName)!;
  const expertId = expertRecord.id;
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
  const firstSettled = await waitForSettledRuns(request, firstConversation.id, 1);
  const firstRunId = firstSettled.runs[0].id;
  await openConversation(page, secondTitle);
  await sendPrompt(page, '直属乙的独立消息 ' + stamp());
  const secondSettled = await waitForSettledRuns(request, secondConversation.id, 1);
  const secondRunId = secondSettled.runs[0].id;

  const checkpoints = checkpointRows(expertRecord.agent_home);
  expect(checkpoints).toHaveLength(2);
  expect(new Set(checkpoints.map(row => row.runtime_id))).toEqual(new Set([expertId]));
  expect(new Set(checkpoints.map(row => row.run_id))).toEqual(new Set([firstRunId, secondRunId]));
  expect(new Set(checkpoints.map(row => row.conversation_id))).toEqual(
    new Set([firstConversation.id, secondConversation.id]),
  );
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
  const archivedRun = await runSnapshot(request, firstRunId);
  expect(archivedRun.composition?.primary_kind).toBe('expert');
  expect(archivedRun.composition?.primary_id).toBe(expertId);
  expect(archivedRun.attempts[0].snapshot?.scope_kind).toBe('expert');
  expect(archivedRun.attempts[0].snapshot?.scope_id).toBe(expertId);
  expect(archivedRun.attempts[0].snapshot?.runtime_home).toBe(expertRecord.agent_home);
  expect(checkpointRows(expertRecord.agent_home)).toHaveLength(2);
  await openConversation(page, firstTitle);
  await expect(page.getByRole('region', {name: '会话消息'})).toContainText('直属甲的独立消息');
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
  expect(firstRun.composition?.primary_kind).toBe('workspace_expert');
  expect(firstRun.composition?.primary_id).toBe(instance.id);
  expect(firstRun.composition?.participant_workspace_expert_ids).toEqual([instance.id]);
  expect(firstRun.attempts[0].snapshot?.composition).toEqual(firstRun.composition);
  const firstCompositionHash = firstRun.composition!.hash;
  const summary = page.locator('details.run-trace.is-settled summary').last();
  await expect(summary).toBeVisible({timeout: 15000});
  await summary.click();
  await expect(page.getByText(new RegExp('执行者 · WorkspaceExpert ' + instance.id))).toBeVisible({timeout: 15000});
  await expect(page.locator('details.run-trace.is-settled').last()).toContainText('第 1 次执行');
  await expect(page.locator('.run-trace-composition')).toContainText(
    '请求组合 · WorkspaceExpert ' + instance.id + ' · 1 位参与者 · ' + firstCompositionHash.slice(0, 8),
  );

  await page.getByRole('tab', {name: /计划/}).click();
  if (!(await page.getByLabel('主执行者', {exact: true}).isVisible().catch(() => false))) {
    await page.getByRole('button', {name: '调整参与者'}).click();
  }
  await page.getByLabel('主执行者', {exact: true}).selectOption('');
  await expect.poll(async () => (await snapshot(request, conversation.id)).conversation.next_composition
    ?.primary_workspace_expert_id).toBeNull();
  const afterDraftChange = await snapshot(request, conversation.id);
  expect(afterDraftChange.conversation.participants.map(item => item.workspace_expert_id)).toContain(instance.id);
  expect(afterDraftChange.runs.find(run => run.id === firstRun.id)?.composition?.hash).toBe(firstCompositionHash);
  const frozenRun = await runSnapshot(request, firstRun.id);
  expect(frozenRun.composition?.hash).toBe(firstCompositionHash);
  expect(frozenRun.attempts[0].snapshot?.composition?.hash).toBe(firstCompositionHash);
  await expect(page.locator('.run-trace-composition')).toContainText(firstCompositionHash.slice(0, 8));
  await sendPrompt(page, '回到 Workspace 主 Agent ' + suffix);
  settled = await waitForSettledRuns(request, conversation.id, 2);
  const secondRun = await runSnapshot(request, settled.runs.find(run => run.id !== firstRun.id)!.id);
  expect(secondRun.attempts[0].snapshot?.scope_kind).toBe('workspace');
  expect(secondRun.composition?.primary_kind).toBe('workspace');
  expect(secondRun.composition?.participant_workspace_expert_ids).toEqual([instance.id]);
  expect(secondRun.composition?.hash).not.toBe(firstCompositionHash);
  expect((await runSnapshot(request, firstRun.id)).attempts[0].snapshot?.scope_kind).toBe('workspace_expert');
  expect((await runSnapshot(request, firstRun.id)).composition?.hash).toBe(firstCompositionHash);
});

test('同一 Expert 多 Workspace 实例各自执行且 Snapshot/memory/checkpoint 隔离', async ({page, request}) => {
  test.setTimeout(90000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 多 Workspace 专家 ' + suffix);
  const firstWorkspace = await freshWorkspace(request, 'multi-a');
  const secondWorkspace = await freshWorkspace(request, 'multi-b');
  const firstInstance = await createInstance(request, firstWorkspace.id, expert.id);
  const secondInstance = await createInstance(request, secondWorkspace.id, expert.id);
  expect(firstInstance.id).not.toBe(secondInstance.id);
  expect(firstInstance.runtime_home).not.toBe(secondInstance.runtime_home);

  const firstConversation = await createConversation(request, 'H2 多 Workspace A ' + suffix, firstWorkspace.id);
  const secondConversation = await createConversation(request, 'H2 多 Workspace B ' + suffix, secondWorkspace.id);
  for (const [conversation, instance] of [
    [firstConversation, firstInstance],
    [secondConversation, secondInstance],
  ] as const) {
    expect((await attachParticipant(request, conversation.id, instance.id)).ok()).toBeTruthy();
    const composed = await setNextComposition(request, conversation.id, instance.id, [instance.id]);
    expect(composed.ok(), await composed.text()).toBeTruthy();
  }

  const firstStarted = await startRun(request, firstConversation.id, '多 Workspace A 实际执行 ' + suffix);
  const secondStarted = await startRun(request, secondConversation.id, '多 Workspace B 实际执行 ' + suffix);
  const firstRun = await waitForRunStatus(request, firstStarted.run.id, ['succeeded']);
  const secondRun = await waitForRunStatus(request, secondStarted.run.id, ['succeeded']);
  const firstSnapshot = firstRun.attempts[0].snapshot!;
  const secondSnapshot = secondRun.attempts[0].snapshot!;
  expect(firstSnapshot.scope_kind).toBe('workspace_expert');
  expect(secondSnapshot.scope_kind).toBe('workspace_expert');
  expect(firstSnapshot.scope_id).toBe(firstInstance.id);
  expect(secondSnapshot.scope_id).toBe(secondInstance.id);
  expect(firstSnapshot.runtime_home).toBe(firstInstance.runtime_home);
  expect(secondSnapshot.runtime_home).toBe(secondInstance.runtime_home);
  expect(firstSnapshot.memory_namespace).not.toBe(secondSnapshot.memory_namespace);
  expect(firstRun.composition?.hash).not.toBe(secondRun.composition?.hash);

  const firstCheckpoints = checkpointRows(firstInstance.runtime_home);
  const secondCheckpoints = checkpointRows(secondInstance.runtime_home);
  expect(firstCheckpoints).toHaveLength(1);
  expect(secondCheckpoints).toHaveLength(1);
  expect(firstCheckpoints[0]).toMatchObject({
    run_id: firstRun.id,
    conversation_id: firstConversation.id,
    runtime_id: firstInstance.id,
    attempt_id: firstRun.attempts[0].id,
  });
  expect(secondCheckpoints[0]).toMatchObject({
    run_id: secondRun.id,
    conversation_id: secondConversation.id,
    runtime_id: secondInstance.id,
    attempt_id: secondRun.attempts[0].id,
  });
  expect(firstCheckpoints.some(row => row.run_id === secondRun.id)).toBe(false);
  expect(secondCheckpoints.some(row => row.run_id === firstRun.id)).toBe(false);

  const rejected = await attachParticipant(request, firstConversation.id, secondInstance.id);
  expect(rejected.status()).toBe(409);
  expect((await rejected.json()).error.code).toBe('workspace_expert_workspace_mismatch');

  await activateWorkspace(request, secondWorkspace.id);
  await page.goto('/#/settings/experts');
  await expect(page.locator('.workspace-expert-row', {hasText: expert.name})).toBeVisible();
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
  const started = await startRun(request, conversation.id, '归档前历史运行 ' + suffix);
  const beforeArchive = await waitForRunStatus(request, started.run.id, ['succeeded']);
  const archivedCompositionHash = beforeArchive.composition!.hash;
  expect(beforeArchive.attempts[0].snapshot?.composition?.hash).toBe(archivedCompositionHash);
  expect(checkpointRows(instance.runtime_home)).toHaveLength(1);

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

  const archivedRun = await runSnapshot(request, beforeArchive.id);
  expect(archivedRun.composition?.hash).toBe(archivedCompositionHash);
  expect(archivedRun.attempts[0].snapshot?.scope_kind).toBe('workspace_expert');
  expect(archivedRun.attempts[0].snapshot?.scope_id).toBe(instance.id);
  expect(archivedRun.attempts[0].snapshot?.runtime_home).toBe(instance.runtime_home);
  expect(archivedRun.attempts[0].snapshot?.composition?.hash).toBe(archivedCompositionHash);
  expect(checkpointRows(instance.runtime_home)).toHaveLength(1);

  const historical = await snapshot(request, conversation.id);
  expect(historical.messages.some(message => message.content.includes('归档前历史运行'))).toBeTruthy();
  expect(historical.runs.find(run => run.id === beforeArchive.id)?.composition?.hash).toBe(archivedCompositionHash);
  await openConversation(page, historical.conversation.title);
  await expect(page.getByRole('region', {name: '会话消息'})).toContainText('归档前历史运行');
});

test('MemoryCommit 可显式提交、审查、撤销与删除，并按 owner 隔离', async ({page, request}) => {
  test.setTimeout(60000);
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const workspaceId = bootstrap.current_workspace_id as string;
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

  const workspaceRows = workbenchMemoryRows('workspace', workspaceId);
  expect(workspaceRows.some(row => row.content === marker && row.deleted_at !== null)).toBe(true);

  const suffix = stamp();
  const expert = await createExpert(request, 'H2 记忆 owner 专家 ' + suffix);
  const directResponse = await request.post('/api/workbench/experts/' + expert.id + '/conversations', {
    data: {title: '记忆 owner 直属会话 ' + suffix},
  });
  expect(directResponse.ok(), await directResponse.text()).toBeTruthy();
  const direct = await directResponse.json() as {id: string};
  const expertMarker = 'H2 Expert 记忆 ' + suffix;
  const commit = await createMemoryCommit(request, {
    owner_kind: 'expert',
    owner_id: expert.id,
    source_conversation_id: direct.id,
    content: expertMarker,
  });
  expect(commit.owner_id).toBe(expert.id);

  const expertList = await request
    .get('/api/workbench/memory-commits?owner_kind=expert&owner_id=' + expert.id)
    .then(response => response.json()) as Array<{content: string}>;
  const workspaceList = await request
    .get('/api/workbench/memory-commits?owner_kind=workspace&owner_id=' + workspaceId
      + '&include_deleted=true&include_revoked=true')
    .then(response => response.json()) as Array<{content: string}>;
  expect(expertList.some(item => item.content === expertMarker)).toBe(true);
  expect(workspaceList.some(item => item.content === expertMarker)).toBe(false);
  expect(expertList.some(item => item.content === marker)).toBe(false);
  expect(workspaceList.some(item => item.content === marker)).toBe(true);
  expect(workbenchMemoryRows('expert', expert.id).map(row => row.content)).toEqual([expertMarker]);
  expect(workbenchMemoryRows('workspace', workspaceId).some(row => row.content === marker)).toBe(true);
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

test('活动 Run 下参与者与 next_composition 变更返回 409', async ({request}) => {
  test.setTimeout(60000);
  const suffix = stamp();
  const workspace = await freshWorkspace(request, 'busy');
  const firstExpert = await createExpert(request, 'H2 Busy 专家甲 ' + suffix);
  const secondExpert = await createExpert(request, 'H2 Busy 专家乙 ' + suffix);
  const first = await createInstance(request, workspace.id, firstExpert.id);
  const second = await createInstance(request, workspace.id, secondExpert.id);
  const conversation = await createConversation(request, 'H2 活动 Run 冲突 ' + suffix, workspace.id);
  expect((await attachParticipant(request, conversation.id, first.id)).ok()).toBeTruthy();
  expect((await setNextComposition(request, conversation.id, first.id, [first.id])).ok()).toBeTruthy();

  const started = await startRun(request, conversation.id, '请求审批并写入报告');
  await waitForRunStatus(request, started.run.id, ['waiting_for_approval']);

  const attach = await attachParticipant(request, conversation.id, second.id);
  expect(attach.status()).toBe(409);
  expect((await attach.json()).error.code).toBe('conversation_busy');
  const detach = await request.delete(
    '/api/workbench/conversations/' + conversation.id + '/participants/' + first.id,
  );
  expect(detach.status()).toBe(409);
  expect((await detach.json()).error.code).toBe('conversation_busy');
  const patch = await setNextComposition(request, conversation.id, second.id, [first.id, second.id]);
  expect(patch.status()).toBe(409);
  expect((await patch.json()).error.code).toBe('conversation_busy');

  const cancelled = await request.post('/api/workbench/runs/' + started.run.id + '/cancel');
  expect(cancelled.ok(), await cancelled.text()).toBeTruthy();
});

test('WorkspaceExpert config_overrides 与显式 sync 只影响后续 Run', async ({request}) => {
  test.setTimeout(90000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 配置同步专家 ' + suffix, 'h2-expert-v1');
  const workspace = await freshWorkspace(request, 'sync');
  const instance = await createInstance(request, workspace.id, expert.id, {
    model: 'h2-instance-model',
    thinking: true,
  });
  const conversation = await createConversation(request, 'H2 配置同步会话 ' + suffix, workspace.id);
  expect((await attachParticipant(request, conversation.id, instance.id)).ok()).toBeTruthy();
  expect((await setNextComposition(request, conversation.id, instance.id, [instance.id])).ok()).toBeTruthy();

  const firstStarted = await startRun(request, conversation.id, '实例配置 Run 1 ' + suffix);
  const first = await waitForRunStatus(request, firstStarted.run.id, ['succeeded']);
  const firstSnapshot = first.attempts[0].snapshot!;
  expect(firstSnapshot.model).toBe('h2-instance-model');
  expect(firstSnapshot.runtime_revision).toBe(1);

  const updatedExpert = await request.patch('/api/workbench/experts/' + expert.id, {
    data: {model: 'h2-expert-v2'},
  });
  expect(updatedExpert.ok(), await updatedExpert.text()).toBeTruthy();
  const revision = (await updatedExpert.json()).runtime_revision as number;
  expect(revision).toBeGreaterThan(1);
  const beforeSync = await request
    .get('/api/workbench/workspace-experts/' + instance.id)
    .then(response => response.json());
  expect(beforeSync.expert_revision).toBe(1);
  expect(beforeSync.config_overrides).toEqual({model: 'h2-instance-model', thinking: true});

  const secondStarted = await startRun(request, conversation.id, '实例配置 Run 2 ' + suffix);
  const second = await waitForRunStatus(request, secondStarted.run.id, ['succeeded']);
  expect(second.attempts[0].snapshot?.model).toBe('h2-instance-model');
  expect(second.attempts[0].snapshot?.runtime_revision).toBe(1);

  const cleared = await request.patch('/api/workbench/workspace-experts/' + instance.id, {
    data: {config_overrides: {}},
  });
  expect(cleared.ok(), await cleared.text()).toBeTruthy();
  const syncedResponse = await request.post('/api/workbench/workspace-experts/' + instance.id + '/sync');
  expect(syncedResponse.ok(), await syncedResponse.text()).toBeTruthy();
  const synced = await syncedResponse.json();
  expect(synced.expert_revision).toBe(revision);
  expect(synced.config_overrides).toEqual({});

  const thirdStarted = await startRun(request, conversation.id, '实例配置 Run 3 ' + suffix);
  const third = await waitForRunStatus(request, thirdStarted.run.id, ['succeeded']);
  expect(third.attempts[0].snapshot?.model).toBe('h2-expert-v2');
  expect(third.attempts[0].snapshot?.runtime_revision).toBe(revision);
  expect(third.attempts[0].snapshot?.config_hash).not.toBe(firstSnapshot.config_hash);

  const historicalFirst = await runSnapshot(request, first.id);
  expect(historicalFirst.attempts[0].snapshot?.model).toBe('h2-instance-model');
  expect(historicalFirst.attempts[0].snapshot?.config_hash).toBe(firstSnapshot.config_hash);
  const historicalSecond = await runSnapshot(request, second.id);
  expect(historicalSecond.attempts[0].snapshot?.runtime_revision).toBe(1);
});

test('永久删除 WorkspaceExpert 清理 runtime/checkpoint 但保留 Expert 与 Workspace 记忆', async ({request}) => {
  test.setTimeout(90000);
  const suffix = stamp();
  const expert = await createExpert(request, 'H2 删除清理专家 ' + suffix);
  const workspace = await freshWorkspace(request, 'delete');
  const instance = await createInstance(request, workspace.id, expert.id);
  diagnoseWindowsRuntimeLock(instance.runtime_home, 'after-create-instance');
  const conversation = await createConversation(request, 'H2 删除清理会话 ' + suffix, workspace.id);
  expect((await attachParticipant(request, conversation.id, instance.id)).ok()).toBeTruthy();
  expect((await setNextComposition(request, conversation.id, instance.id, [instance.id])).ok()).toBeTruthy();
  const started = await startRun(request, conversation.id, '删除前 checkpoint ' + suffix);
  await waitForRunStatus(request, started.run.id, ['succeeded']);
  diagnoseWindowsRuntimeLock(instance.runtime_home, 'after-run-before-checkpoint-read');
  expect(checkpointRows(instance.runtime_home)).toHaveLength(1);
  diagnoseWindowsRuntimeLock(instance.runtime_home, 'after-checkpoint-read');

  const directResponse = await request.post('/api/workbench/experts/' + expert.id + '/conversations', {
    data: {title: '删除清理直属会话 ' + suffix},
  });
  expect(directResponse.ok(), await directResponse.text()).toBeTruthy();
  const direct = await directResponse.json() as {id: string};
  const expertMarker = 'Expert 记忆保留 ' + suffix;
  const workspaceMarker = 'Workspace 记忆保留 ' + suffix;
  await createMemoryCommit(request, {
    owner_kind: 'expert',
    owner_id: expert.id,
    source_conversation_id: direct.id,
    content: expertMarker,
  });
  await createMemoryCommit(request, {
    owner_kind: 'workspace',
    owner_id: workspace.id,
    source_conversation_id: conversation.id,
    content: workspaceMarker,
  });

  const workspaceRuntime = workspaceRuntimeHome(workspace.id);
  writeFileSync(join(expert.agent_home, 'MEMORY.md'), 'expert-memory-kept', 'utf8');
  writeFileSync(join(workspaceRuntime, 'MEMORY.md'), 'workspace-memory-kept', 'utf8');
  const checkpointPath = join(instance.runtime_home, '.octop', 'checkpoints.sqlite');
  expect(existsSync(checkpointPath)).toBe(true);

  const archived = await request.post('/api/workbench/workspace-experts/' + instance.id + '/archive');
  expect(archived.ok(), await archived.text()).toBeTruthy();
  // Windows 上 runtime Home 的 SQLite 句柄释放可能晚于一次请求；409 workspace_expert_runtime_busy
  // 是可重试契约，轮询到 204 或稳定失败，不弱化断言。
  let deletedStatus = 0;
  let deletedBody = '';
  try {
    await expect.poll(async () => {
      const response = await request.delete('/api/workbench/workspace-experts/' + instance.id);
      deletedStatus = response.status();
      deletedBody = response.ok() ? '' : await response.text();
      return deletedStatus;
    }, {timeout: 60000, intervals: [200, 500, 1000, 2000]}).toBe(204);
  } catch (error) {
    diagnoseWindowsRuntimeLock(instance.runtime_home, 'after-delete-failed', true);
    throw new Error('删除 WorkspaceExpert 失败，最后状态 ' + deletedStatus + ' 响应 ' + deletedBody);
  }

  expect(existsSync(instance.runtime_home)).toBe(false);
  expect(existsSync(checkpointPath)).toBe(false);
  expect(existsSync(join(expert.agent_home, 'MEMORY.md'))).toBe(true);
  expect(existsSync(join(workspaceRuntime, 'MEMORY.md'))).toBe(true);

  const expertCommits = await request
    .get('/api/workbench/memory-commits?owner_kind=expert&owner_id=' + expert.id)
    .then(response => response.json()) as Array<{content: string}>;
  const workspaceCommits = await request
    .get('/api/workbench/memory-commits?owner_kind=workspace&owner_id=' + workspace.id)
    .then(response => response.json()) as Array<{content: string}>;
  expect(expertCommits.some(item => item.content === expertMarker)).toBe(true);
  expect(workspaceCommits.some(item => item.content === workspaceMarker)).toBe(true);
  expect(workbenchMemoryRows('expert', expert.id).map(row => row.content)).toEqual([expertMarker]);
  expect(workbenchMemoryRows('workspace', workspace.id).map(row => row.content)).toEqual([workspaceMarker]);
  expect((await request.get('/api/workbench/experts/' + expert.id)).ok()).toBe(true);
});

test('390px 窄屏可用且 #/settings/memory 直链刷新后仍正确', async ({page}) => {
  test.setTimeout(60000);
  await page.setViewportSize({width: 390, height: 844});
  await page.goto('/#/settings/memory');
  await expect(page.getByRole('heading', {name: '长期记忆', level: 1})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', {name: '长期记忆', level: 1})).toBeVisible();
  await expect(page.getByLabel('长期记忆内容')).toBeVisible();
  const memoryOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(memoryOverflow).toBeLessThanOrEqual(1);

  await page.goto('/');
  await expect(page.getByPlaceholder(INPUT)).toBeVisible();
  const workbenchOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(workbenchOverflow).toBeLessThanOrEqual(1);
});
