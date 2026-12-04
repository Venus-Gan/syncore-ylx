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
    expect(within(sidebar).getByRole('button', {name: /探索 Agent 工作台/})).toHaveAttribute('aria-current', 'true');
  });

  it('creates a conversation in the active workspace and reports failures inline', async () => {
    const created = conversation({id: 'conversation-2', title: '未命名探索'});
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(created))
      .mockResolvedValueOnce(jsonResponse(snapshotFor(created)))
      .mockResolvedValueOnce(errorResponse(404, 'Workspace 不存在'));
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建对话'}));

    await waitFor(() => expect(screen.getByText('未命名探索')).toBeInTheDocument());
    const createCall = fetchMock.mock.calls[1];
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
    expect(within(sidebar).getByRole('button', {name: /孤儿会话/})).toBeInTheDocument();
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

    const activeHeader = within(sidebar).getByText('默认工作区').closest('.workspace-header');
    expect(activeHeader?.tagName).toBe('DIV');
    expect(within(sidebar).getByText('这个工作区还没有对话')).toBeInTheDocument();

    const otherToggle = within(sidebar).getByRole('button', {name: /另一个工作区/, expanded: true});
    fireEvent.click(otherToggle);
    expect(within(sidebar).getByRole('button', {name: /另一个工作区/, expanded: false})).toBeInTheDocument();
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
});
