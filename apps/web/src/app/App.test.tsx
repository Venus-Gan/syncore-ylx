import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {App} from './App';
import type {Bootstrap, Conversation, Profile, Workspace} from '../api/types';

const workspace: Workspace = {
  id: 'workspace-1',
  name: '默认工作区',
  root_path: '/tmp/workspace',
  kind: 'user',
  last_opened_at: '2026-01-01T00:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const profile: Profile = {
  id: 'profile-1',
  workspace_id: workspace.id,
  kind: 'default',
  name: 'Syncore Studio',
  provider_id: null,
  model: 'deepseek-chat',
  prompt: 'test',
  workspace: workspace.root_path,
  agent_home: '/tmp/data/agents/profile-1',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return {
    id: 'conversation-1',
    profile_id: profile.id,
    workspace_id: workspace.id,
    title: '探索 Agent 工作台',
    title_source: 'auto',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function snapshotFor(active: Conversation) {
  return {
    profile,
    conversation: active,
    runs: [],
    messages: [],
    a2ui_messages: [],
    artifacts: [],
    active_run_id: null,
    last_seq: 0,
    draft: '',
    approval: null,
  };
}

const active = conversation();
const snapshot = snapshotFor(active);

const other: Workspace = {...workspace, id: 'workspace-2', name: '另一个工作区', root_path: '/tmp/other'};
const otherProfile: Profile = {
  ...profile,
  id: 'profile-2',
  workspace_id: other.id,
  agent_home: '/tmp/data/agents/profile-2',
};
const otherConversation = conversation({
  id: 'conversation-2',
  profile_id: otherProfile.id,
  workspace_id: other.id,
  title: '另一个会话',
  updated_at: '2026-01-02T00:00:00Z',
});

function bootstrapWith(overrides: Partial<Bootstrap> = {}): Bootstrap {
  return {
    workspaces: [workspace],
    current_workspace_id: workspace.id,
    profiles: [profile],
    conversations: [active],
    snapshot,
    runtime: 'fake',
    model: 'deepseek-chat',
    ...overrides,
  };
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: {'Content-Type': 'application/json'},
  });
}

function errorResponse(status: number, message: string) {
  return new Response(JSON.stringify({error: {code: 'workspace_not_found', message, details: {}}}), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('App', () => {
  it('loads the real empty state and fills a suggested operation', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    expect(await screen.findByText('让想法')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /生成 A2UI 表格/}));
    expect(screen.getByText('NEW OPERATION')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/描述一个任务/)).toHaveValue('展示本次运行指标表格');
  });

  it('switches between complete dark and light themes', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const toggle = await screen.findByRole('button', {name: '切换到明亮主题'});
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem('syncore-theme')).toBe('light');
    fireEvent.click(screen.getByRole('button', {name: '切换到深色主题'}));
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('groups conversations by workspace and marks the active one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    expect(within(sidebar).getByText('默认工作区')).toBeInTheDocument();
    expect(sidebar.querySelector('.workspace-path')).toHaveTextContent('/tmp/workspace');
    expect(sidebar.querySelector('.conversation-item')).toHaveAttribute('aria-current', 'true');
  });

  it('creates a conversation in the active workspace and reports failures inline', async () => {
    const created = conversation({id: 'conversation-2', title: '未命名探索'});
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(created))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({conversations: [created], snapshot: snapshotFor(created)})))
      .mockResolvedValueOnce(jsonResponse(snapshotFor(created)))
      .mockResolvedValueOnce(errorResponse(404, 'Workspace 不存在'));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建对话'}));

    await waitFor(() => expect(screen.getByText('未命名探索')).toBeInTheDocument());
    const createCall = fetchMock.mock.calls[1];
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/bootstrap');
    expect(createCall[0]).toBe('/api/workbench/conversations');
    expect(JSON.parse(createCall[1].body)).toEqual({title: '未命名探索', workspace_id: workspace.id});

    fireEvent.click(screen.getByRole('button', {name: '新建对话'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace 不存在');
  });

  it('keeps a conversation whose workspace is unknown in an unassigned group', async () => {
    const orphan = conversation({id: 'conversation-9', workspace_id: 'workspace-gone', title: '孤儿会话'});
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith({conversations: [active, orphan]}))));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    expect(within(sidebar).getByText('未归属')).toBeInTheDocument();
    expect(sidebar.querySelector('.workspace-group[aria-label="未归属"] .conversation-item')).toHaveTextContent('孤儿会话');
  });

  it('keeps the active group expanded and lets other groups collapse', async () => {
    const other: Workspace = {...workspace, id: 'workspace-2', name: '另一个工作区', root_path: '/tmp/other'};
    const otherProfile: Profile = {...profile, id: 'profile-2', workspace_id: other.id, agent_home: '/tmp/data/agents/profile-2'};
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith({
      workspaces: [workspace, other],
      profiles: [profile, otherProfile],
    }))));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    // 组头名称区域只负责切换当前工作区，chevron 单独负责折叠，两者互不兼做。
    expect(within(sidebar).getByRole('button', {name: '默认工作区'})).toHaveAttribute('aria-pressed', 'true');
    expect(within(sidebar).getByRole('button', {name: '另一个工作区'})).toHaveAttribute('aria-pressed', 'false');
    expect(within(sidebar).getByText('这个工作区还没有对话')).toBeInTheDocument();

    const otherToggle = within(sidebar).getByRole('button', {name: '折叠「另一个工作区」'});
    expect(otherToggle).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(otherToggle);
    expect(within(sidebar).getByRole('button', {name: '展开「另一个工作区」'})).toHaveAttribute('aria-expanded', 'false');
    expect(within(sidebar).queryByText('在「另一个工作区」中新建对话')).toBeNull();
    expect(localStorage.getItem('syncore-nav-collapsed-workspaces')).toBe(JSON.stringify([other.id]));
  });

  it('shows read-only local information without fake controls', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    const toggle = within(sidebar).getByRole('button', {name: '本地运行信息'});
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(within(sidebar).getByText('默认专家').nextElementSibling).toHaveTextContent('Syncore Studio');
    expect(within(sidebar).getByText('Agent Home').nextElementSibling).toHaveTextContent('/tmp/data/agents/profile-1');
    expect(within(sidebar).queryByText(/即将上线/)).toBeNull();
  });

  it('creates a workspace from an absolute path and makes it current with an empty stage', async () => {
    const created: Workspace = {...other, name: 'new-project', root_path: '/tmp/new-project'};
    const seededProfile: Profile = {
      ...otherProfile,
      id: 'profile-3',
      workspace_id: created.id,
      agent_home: '/tmp/data/agents/profile-3',
    };
    const seeded = conversation({
      id: 'seeded-conversation',
      profile_id: seededProfile.id,
      workspace_id: created.id,
      title: '新的会话',
      updated_at: '2026-01-03T00:00:00Z',
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(created))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, created],
        current_workspace_id: created.id,
        profiles: [profile, seededProfile],
        conversations: [seeded, active],
        snapshot: {...snapshotFor(seeded), profile: seededProfile},
      })));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建工作区'}));

    const dialog = await screen.findByRole('dialog', {name: '新建工作区'});
    expect(within(dialog).getByText(/将创建默认专家并使用默认模型 deepseek-chat/)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('绝对路径'), {target: {value: '/tmp/new-project'}});
    fireEvent.change(within(dialog).getByLabelText('名称（可选）'), {target: {value: 'new-project'}});
    fireEvent.click(within(dialog).getByRole('button', {name: '创建'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({name: 'new-project', root_path: '/tmp/new-project'});

    const sidebar = screen.getByRole('complementary', {name: '工作区与会话'});
    await waitFor(() =>
      expect(within(sidebar).getByRole('button', {name: 'new-project'})).toHaveAttribute('aria-pressed', 'true'),
    );
    // 新工作区由后端播种一条空会话：主区显示它，而不是残留旧工作区的快照。
    const seededRow = sidebar.querySelector('.workspace-group[aria-label="new-project"] .conversation-item');
    expect(seededRow).toHaveTextContent('新的会话');
    expect(seededRow).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('CONVERSATION / SEEDED-C')).toBeInTheDocument();
    expect(screen.getByText('让想法')).toBeInTheDocument();
  });

  it('keeps a workspace creation failure inline in the dialog', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(errorResponse(409, '该目录已是工作区「默认工作区」'));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建工作区'}));
    const dialog = await screen.findByRole('dialog', {name: '新建工作区'});
    fireEvent.change(within(dialog).getByLabelText('绝对路径'), {target: {value: '/tmp/workspace'}});
    fireEvent.click(within(dialog).getByRole('button', {name: '创建'}));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('该目录已是工作区「默认工作区」');
    expect(screen.getByRole('dialog', {name: '新建工作区'})).toBeInTheDocument();
  });

  it('switches the current workspace by clicking its name and shows that workspace', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
        profiles: [profile, otherProfile],
        conversations: [active, otherConversation],
      })))
      .mockResolvedValueOnce(jsonResponse(other))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [other, workspace],
        current_workspace_id: other.id,
        profiles: [profile, otherProfile],
        conversations: [otherConversation, active],
        snapshot: snapshotFor(otherConversation),
      })));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '另一个工作区'}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-2/activate');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    await waitFor(() =>
      expect(within(sidebar).getByRole('button', {name: '另一个工作区'})).toHaveAttribute('aria-pressed', 'true'),
    );
    expect(sidebar.querySelector('.conversation-item')).toHaveTextContent('另一个会话');
    expect(sidebar.querySelector('.conversation-item')).toHaveAttribute('aria-current', 'true');
    // 名称只切换不折叠：chevron 的展开态保持不变。
    expect(within(sidebar).getByRole('button', {name: '折叠「默认工作区」'})).toHaveAttribute('aria-expanded', 'true');
  });

  it('renames a workspace through the row menu and reflects it immediately', async () => {
    const renamed: Workspace = {...workspace, name: '改名后的工作区'};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(renamed))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({workspaces: [renamed]})));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    expect(within(sidebar).getByRole('menuitem', {name: '查看目录路径'})).toBeInTheDocument();
    expect(within(sidebar).queryByRole('menuitem', {name: '打开目录'})).toBeNull();
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '重命名工作区'}));
    const dialog = await screen.findByRole('dialog', {name: '重命名工作区'});
    fireEvent.change(within(dialog).getByLabelText('名称'), {target: {value: '改名后的工作区'}});
    fireEvent.click(within(dialog).getByRole('button', {name: '保存'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-1');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({name: '改名后的工作区'});
    expect(await within(sidebar).findByRole('button', {name: '改名后的工作区'})).toBeInTheDocument();
    expect(within(sidebar).queryByRole('button', {name: '默认工作区'})).toBeNull();
  });

  it('blocks deleting the only or the current workspace and names the reason', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
        profiles: [profile, otherProfile],
      })));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    let sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    const onlyBlocked = within(sidebar).getByRole('menuitem', {name: /删除工作区/});
    expect(onlyBlocked).toBeDisabled();
    expect(onlyBlocked).toHaveTextContent('唯一的工作区不能删除');

    cleanup();
    render(<App />);
    sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    const currentBlocked = within(sidebar).getByRole('menuitem', {name: /删除工作区/});
    expect(currentBlocked).toBeDisabled();
    expect(currentBlocked).toHaveTextContent('当前工作区不能删除，请先切换到其他工作区');

    // 两次渲染只各拉一次 bootstrap，没有任何删除请求发出。
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.some(call => call[1]?.method === 'DELETE')).toBe(false);
  });

  it('deletes another workspace after typing its name and never touches the directory', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
        profiles: [profile, otherProfile],
        conversations: [active, otherConversation],
      })))
      .mockResolvedValueOnce(new Response(null, {status: 204}))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「另一个工作区」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: /删除工作区/}));
    const dialog = await screen.findByRole('dialog', {name: '删除工作区'});
    expect(within(dialog).getByText(/本身不会被删除/)).toBeInTheDocument();
    const confirm = within(dialog).getByRole('button', {name: '删除工作区'});
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('输入「另一个工作区」以确认'), {target: {value: '另一个工作区'}});
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-2?delete_agent_home=false');
    expect(fetchMock.mock.calls[1][1].method).toBe('DELETE');
    await waitFor(() => expect(within(sidebar).queryByRole('button', {name: '另一个工作区'})).toBeNull());
  });

  it('deletes the active conversation and shows the newly seeded empty conversation', async () => {
    const seeded = conversation({id: 'seeded-2', title: '新的会话', updated_at: '2026-01-03T00:00:00Z'});
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(new Response(null, {status: 204}))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        conversations: [seeded],
        snapshot: snapshotFor(seeded),
      })));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「探索 Agent 工作台」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: /删除会话/}));
    const dialog = await screen.findByRole('dialog', {name: '删除会话'});
    expect(within(dialog).getByText(/不可恢复/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', {name: '删除会话'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/conversations/conversation-1');
    expect(fetchMock.mock.calls[1][1].method).toBe('DELETE');
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/bootstrap');
    await waitFor(() => expect(within(sidebar).queryByText('探索 Agent 工作台')).toBeNull());
    // 验收：删除最后一条会话后显示后端新播种的空会话，而不是空列表或旧快照。
    const rows = sidebar.querySelectorAll('.conversation-item');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('新的会话');
    expect(rows[0]).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('CONVERSATION / SEEDED-2')).toBeInTheDocument();
    expect(screen.getByText('让想法')).toBeInTheDocument();
  });
});

