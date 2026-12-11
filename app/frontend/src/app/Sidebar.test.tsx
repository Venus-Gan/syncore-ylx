import {cleanup, render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {Sidebar, type SidebarActions} from './Sidebar';
import type {Archive, Conversation, Expert, Workspace} from '../api/types';

const STORAGE_KEY = 'syncore-nav-collapsed-workspaces-v1';
const LEGACY_KEY = 'syncore-nav-collapsed-workspaces';
const NOW = new Date(2026, 0, 5, 12, 0);
/** 用本地时间构造时间戳，让今天/昨天分桶在任何时区下结果一致。 */
const at = (day: number, hour: number) => new Date(2026, 0, day, hour, 0).toISOString();

const workspaceA: Workspace = {
  id: 'workspace-a',
  name: '工作区 A',
  root_path: '/tmp/workspace-a',
  kind: 'user',
  last_opened_at: '2026-01-01T00:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
const workspaceB: Workspace = {
  ...workspaceA,
  id: 'workspace-b',
  name: '工作区 B',
  root_path: '/tmp/workspace-b',
};

interface StatusOverrides {
  active?: Conversation['active_run_status'];
  latest?: Conversation['latest_run_status'];
  kind?: Conversation['pending_approval_kind'];
}

function conversation(
  id: string,
  title: string,
  workspaceId: string,
  updatedAt: string,
  status: StatusOverrides = {},
): Conversation {
  return {
    id,
    workspace_id: workspaceId,
    expert_owner_id: null,
    title,
    title_source: 'auto',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: updatedAt,
    active_run_status: status.active ?? null,
    latest_run_status: status.latest ?? null,
    pending_approval_kind: status.kind ?? null,
  };
}

const longTitle = '这是一个用于验证两行截断与完整提示的超长中文会话标题，不应挤压右侧操作按钮';
const todayDone = conversation('today-done', '今日已完成', workspaceA.id, at(5, 10), {latest: 'succeeded'});
const todayConfirm = conversation('today-confirm', '今日待确认', workspaceA.id, at(5, 9), {
  active: 'waiting_for_approval',
  kind: 'approval',
});
const todayQuestion = conversation('today-question', '今日待回答', workspaceA.id, at(5, 8), {
  active: 'waiting_for_approval',
  kind: 'question',
});
const yesterdayRunning = conversation('yesterday-running', '昨日运行中', workspaceA.id, at(4, 10), {
  active: 'running',
});
const earlierFailed = conversation('earlier-failed', '更早失败', workspaceA.id, at(2, 10), {
  latest: 'failed',
});
const longConversation = conversation('alpha-long', longTitle, workspaceA.id, at(2, 9));
const betaOne = conversation('beta-one', 'Beta 计划一', workspaceB.id, at(5, 11), {latest: 'cancelled'});
const betaTwo = conversation('beta-two', 'Beta 计划二', workspaceB.id, '2026-01-04T03:00:00Z', {latest: 'interrupted'});

const allConversations = [
  todayDone,
  todayConfirm,
  todayQuestion,
  yesterdayRunning,
  earlierFailed,
  longConversation,
  betaOne,
  betaTwo,
];

function renderSidebar(
  overrides: Partial<SidebarActions> = {},
  archive: Archive = {workspaces: [], conversations: []},
  options: {
    conversations?: Conversation[];
    experts?: Expert[];
    currentWorkspaceId?: string;
  } = {},
) {
  const actions: SidebarActions = {
    selectConversation: vi.fn(),
    createConversation: vi.fn(async () => undefined),
    renameConversation: vi.fn(async () => undefined),
    deleteConversation: vi.fn(async () => undefined),
    archiveConversation: vi.fn(async () => undefined),
    unarchiveConversation: vi.fn(async () => undefined),
    loadArchive: vi.fn(async () => archive),
    createWorkspaceFromPicker: vi.fn(async () => undefined),
    renameWorkspace: vi.fn(async () => undefined),
    activateWorkspace: vi.fn(async () => undefined),
    archiveWorkspace: vi.fn(async () => undefined),
    unarchiveWorkspace: vi.fn(async () => undefined),
    deleteWorkspace: vi.fn(async () => undefined),
    revealWorkspace: vi.fn(async () => undefined),
    ...overrides,
  };
  render(
    <Sidebar
      workspaces={[workspaceA, workspaceB]}
      experts={options.experts ?? []}
      conversations={options.conversations ?? allConversations}
      activeConversationId={todayConfirm.id}
      currentWorkspaceId={options.currentWorkspaceId ?? workspaceA.id}
      currentModel="deepseek-chat"
      onOpenProviderSettings={() => undefined}
      onOpenRuntimeSettings={() => undefined}
      actions={actions}
    />,
  );
  return actions;
}

function setupUser() {
  return userEvent.setup({advanceTimers: vi.advanceTimersByTime});
}

function titlesOf(container: HTMLElement) {
  return Array.from(container.querySelectorAll('.conversation-copy strong')).map(node => node.textContent);
}

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({shouldAdvanceTime: true});
  vi.setSystemTime(NOW);
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
});

describe('侧栏范围与分组', () => {
  it('默认只显示当前工作区，并按时间分组', () => {
    renderSidebar();
    const nav = screen.getByRole('navigation', {name: '会话列表'});
    expect(within(nav).queryByText(betaOne.title)).not.toBeInTheDocument();

    const today = screen.getByRole('region', {name: '今天'});
    expect(titlesOf(today)).toEqual([todayDone.title, todayConfirm.title, todayQuestion.title]);
    expect(titlesOf(screen.getByRole('region', {name: '昨天'}))).toEqual([yesterdayRunning.title]);
    expect(titlesOf(screen.getByRole('region', {name: '更早'}))).toEqual([earlierFailed.title, longConversation.title]);
  });

  it('切到全部工作区后自动按工作区分组，且不会切换当前工作区', async () => {
    const user = setupUser();
    const actions = renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');

    const groupA = screen.getByRole('region', {name: workspaceA.name});
    const groupB = screen.getByRole('region', {name: workspaceB.name});
    expect(titlesOf(groupB)).toEqual([betaOne.title, betaTwo.title]);
    expect(within(groupA).getByText(todayConfirm.title)).toBeVisible();
    expect(actions.activateWorkspace).not.toHaveBeenCalled();
    expect(screen.getByLabelText('分组方式')).toHaveValue('workspace');
  });

  it('全部工作区按时间分组时，每行 meta 带工作区标签', async () => {
    const user = setupUser();
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    await user.selectOptions(screen.getByLabelText('分组方式'), 'time');

    const row = screen.getByText(betaOne.title).closest('.conversation-row');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText(workspaceB.name)).toHaveClass('conversation-workspace');
    expect(screen.queryByRole('region', {name: workspaceB.name})).not.toBeInTheDocument();
  });

  it('当前工作区范围下仍显示 Expert 直属会话并标注只读专家入口', () => {
    const expert: Expert = {
      id: 'expert-a',
      kind: 'custom',
      name: '调研专家',
      description: null,
      prompt: 'test',
      provider_id: null,
      model: 'deepseek-chat',
      thinking: null,
      reasoning_level: null,
      runtime_revision: 1,
      agent_home: '/tmp/data/experts/expert-a',
      archived_at: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
    const direct = {
      ...conversation('expert-direct', '专家直属历史会话', '', at(5, 12)),
      workspace_id: null,
      expert_owner_id: expert.id,
    };
    renderSidebar(
      {},
      {workspaces: [], conversations: []},
      {conversations: [direct], experts: [expert]},
    );

    const row = screen.getByText(direct.title).closest('.conversation-row');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText('专家 · 调研专家')).toHaveClass('conversation-workspace');
  });

  it('选择具体工作区会同时切换当前工作区', async () => {
    const user = setupUser();
    const actions = renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), workspaceB.id);
    expect(actions.activateWorkspace).toHaveBeenCalledWith(workspaceB.id);
  });

  it('按标题排序后组内顺序改变', async () => {
    const user = setupUser();
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    await user.selectOptions(screen.getByLabelText('排序方式'), 'title');

    const groupA = screen.getByRole('region', {name: workspaceA.name});
    const expected = [
      todayDone.title,
      todayConfirm.title,
      todayQuestion.title,
      yesterdayRunning.title,
      earlierFailed.title,
      longConversation.title,
    ].sort((left, right) => left.localeCompare(right, 'zh-CN'));
    expect(titlesOf(groupA)).toEqual(expected);
  });

  it('长标题完整值由 title 提供', async () => {
    const user = setupUser();
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    const node = within(screen.getByRole('region', {name: workspaceA.name})).getByText(longTitle);
    expect(node).toHaveAttribute('title', longTitle);
  });
});

describe('状态筛选', () => {
  it('待确认与待回答拆成两个 chip，并显示各自数量', async () => {
    const user = setupUser();
    renderSidebar();
    const chips = within(screen.getByRole('group', {name: '按状态筛选'}));
    const confirmChip = chips.getByRole('button', {name: /待确认/});
    const questionChip = chips.getByRole('button', {name: /待回答/});
    expect(confirmChip).toHaveTextContent('1');
    expect(questionChip).toHaveTextContent('1');
    expect(chips.getByRole('button', {name: /^全部/})).toHaveTextContent('6');

    await user.click(questionChip);
    expect(screen.getByText(todayQuestion.title)).toBeVisible();
    expect(screen.queryByText(todayConfirm.title)).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('筛选出 1 条会话');
    expect(screen.getByLabelText('运行状态：待回答')).toBeInTheDocument();
  });

  it('进行中包含运行中与两种等待，失败包含已中断', async () => {
    const user = setupUser();
    renderSidebar();
    const chips = within(screen.getByRole('group', {name: '按状态筛选'}));
    await user.click(chips.getByRole('button', {name: /^进行中/}));
    expect(screen.getByRole('status')).toHaveTextContent('筛选出 3 条会话');
    expect(screen.getByText(yesterdayRunning.title)).toBeVisible();
    expect(screen.getByText(todayConfirm.title)).toBeVisible();
    expect(screen.getByText(todayQuestion.title)).toBeVisible();

    await user.click(chips.getByRole('button', {name: /^失败/}));
    expect(screen.getByText(earlierFailed.title)).toBeVisible();
    expect(screen.queryByText(yesterdayRunning.title)).not.toBeInTheDocument();
  });

  it('筛选无结果时提示并可一键清除', async () => {
    const user = setupUser();
    renderSidebar();
    const chips = within(screen.getByRole('group', {name: '按状态筛选'}));
    await user.click(chips.getByRole('button', {name: /^已取消/}));
    expect(screen.getByText('没有符合筛选条件的会话')).toBeVisible();
    await user.click(screen.getByRole('button', {name: '清除筛选'}));
    expect(screen.getByText(todayDone.title)).toBeVisible();
  });
});

describe('搜索', () => {
  it('命中标题与工作区名，Escape 清空，空结果可一键清除', async () => {
    const user = setupUser();
    renderSidebar();
    const search = screen.getByRole('searchbox', {name: '搜索工作区或会话'});

    await user.type(search, 'Beta');
    expect(screen.getByText('没有匹配的工作区或会话')).toBeVisible();
    await user.click(screen.getByRole('button', {name: '清除搜索'}));
    expect(search).toHaveValue('');

    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    await user.type(search, workspaceB.name);
    expect(screen.getByRole('status')).toHaveTextContent('找到 2 条会话');
    expect(screen.getByText(betaOne.title)).toBeVisible();
    expect(screen.queryByText(todayDone.title)).not.toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(search).toHaveValue('');
    expect(screen.getByText(todayDone.title)).toBeVisible();
  });
});

describe('工作区组折叠与菜单', () => {
  it('折叠状态持久化，损坏的新键安全回退为展开', async () => {
    const user = setupUser();
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    await user.click(screen.getByRole('button', {name: '折叠「工作区 B」'}));

    const group = screen.getByRole('region', {name: workspaceB.name});
    expect(within(group).queryByText(betaOne.title)).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]')).toEqual([workspaceB.id]);

    cleanup();
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    expect(screen.getByRole('button', {name: '展开「工作区 B」'})).toHaveAttribute('aria-expanded', 'false');

    cleanup();
    localStorage.setItem(STORAGE_KEY, '{broken json');
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    expect(screen.getByText(betaOne.title)).toBeVisible();
  });

  it('旧折叠键可迁移到新键，非法成员被忽略', async () => {
    const user = setupUser();
    localStorage.setItem(LEGACY_KEY, JSON.stringify([workspaceB.id, 42, null]));
    renderSidebar();
    await user.selectOptions(screen.getByLabelText('工作区范围'), '__all__');
    expect(screen.getByRole('button', {name: '展开「工作区 B」'})).toHaveAttribute('aria-expanded', 'false');
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]')).toEqual([workspaceB.id]);
  });

  it('选中工作区的 ⋯ 菜单提供工作区操作', async () => {
    const user = setupUser();
    renderSidebar();
    await user.click(screen.getByRole('button', {name: '「工作区 A」更多操作'}));
    const menu = screen.getByRole('menu');
    expect(within(menu).getByRole('menuitem', {name: '重命名工作区'})).toBeVisible();
    expect(within(menu).getByRole('menuitem', {name: '归档工作区'})).toBeEnabled();
  });

  it('归档视图展示归档内容并支持恢复与永久删除入口', async () => {
    const user = setupUser();
    const archivedWorkspace: Workspace = {...workspaceB, archived_at: '2026-01-05T12:00:00Z'};
    const archivedConversation: Conversation = {...todayDone, archived_at: '2026-01-05T12:00:00Z'};
    const actions = renderSidebar(
      {},
      {workspaces: [archivedWorkspace], conversations: [archivedConversation]},
    );

    await user.click(screen.getByRole('button', {name: '已归档'}));
    expect(actions.loadArchive).toHaveBeenCalledTimes(1);
    const workspaceSection = await screen.findByRole('region', {name: '已归档工作区'});
    const conversationSection = screen.getByRole('region', {name: '已归档会话'});
    expect(within(workspaceSection).getByText('工作区 B')).toBeVisible();
    expect(within(conversationSection).getByText('今日已完成')).toBeVisible();

    await user.click(within(workspaceSection).getByRole('button', {name: '恢复'}));
    expect(actions.unarchiveWorkspace).toHaveBeenCalledWith(workspaceB.id);

    await user.click(within(workspaceSection).getByRole('button', {name: '永久删除'}));
    expect(screen.getByRole('dialog', {name: '永久删除工作区'})).toBeVisible();
    await user.click(screen.getByRole('button', {name: '取消'}));

    await user.click(within(conversationSection).getByRole('button', {name: '永久删除'}));
    expect(screen.getByRole('dialog', {name: '永久删除会话'})).toBeVisible();
  });


  it('opens the native directory picker from the new workspace button', async () => {
    const user = setupUser();
    const actions = renderSidebar();
    await user.click(screen.getByRole('button', {name: '新建工作区'}));
    expect(actions.createWorkspaceFromPicker).toHaveBeenCalledTimes(1);
  });

  it('keeps a directory picker failure visible in the navigation', async () => {
    const user = setupUser();
    const actions = renderSidebar();
    vi.mocked(actions.createWorkspaceFromPicker).mockRejectedValueOnce(new Error('无法打开系统文件管理器'));
    await user.click(screen.getByRole('button', {name: '新建工作区'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('无法打开系统文件管理器');
  });

  it('新建对话落在当前范围的工作区', async () => {
    const user = setupUser();
    const actions = renderSidebar();
    await user.click(screen.getByRole('button', {name: '新建对话'}));
    expect(actions.createConversation).toHaveBeenCalledWith(workspaceA.id);
  });
});
