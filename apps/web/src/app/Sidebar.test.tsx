import {cleanup, render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {Sidebar, type SidebarActions} from './Sidebar';
import type {Conversation, Workspace} from '../api/types';

const STORAGE_KEY = 'syncore-nav-collapsed-workspaces-v1';
const LEGACY_KEY = 'syncore-nav-collapsed-workspaces';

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

function conversation(
  id: string,
  title: string,
  workspaceId: string,
  updatedAt: string,
): Conversation {
  return {
    id,
    profile_id: 'profile-' + workspaceId,
    workspace_id: workspaceId,
    title,
    title_source: 'auto',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: updatedAt,
  };
}

const longTitle = '这是一个用于验证两行截断与完整提示的超长中文会话标题，不应挤压右侧操作按钮';
const alphaOlder = conversation('alpha-older', 'Alpha 研究记录', workspaceA.id, '2026-01-02T00:00:00Z');
const alphaNewer = conversation('alpha-newer', 'Alpha 最新结论', workspaceA.id, '2026-01-03T00:00:00Z');
const longConversation = conversation('alpha-long', longTitle, workspaceA.id, '2025-12-31T00:00:00Z');
const betaOne = conversation('beta-one', 'Beta 计划一', workspaceB.id, '2026-01-04T00:00:00Z');
const betaTwo = conversation('beta-two', 'Beta 计划二', workspaceB.id, '2026-01-05T00:00:00Z');

function renderSidebar() {
  const actions: SidebarActions = {
    selectConversation: vi.fn(),
    createConversation: vi.fn(async () => undefined),
    renameConversation: vi.fn(async () => undefined),
    deleteConversation: vi.fn(async () => undefined),
    createWorkspace: vi.fn(async () => undefined),
    renameWorkspace: vi.fn(async () => undefined),
    activateWorkspace: vi.fn(async () => undefined),
    deleteWorkspace: vi.fn(async () => undefined),
    revealWorkspace: vi.fn(async () => undefined),
  };
  render(
    <Sidebar
      workspaces={[workspaceA, workspaceB]}
      conversations={[alphaOlder, alphaNewer, longConversation, betaOne, betaTwo]}
      profiles={[]}
      activeConversationId={alphaNewer.id}
      currentWorkspaceId={workspaceA.id}
      currentModel="deepseek-chat"
      onOpenProviderSettings={() => undefined}
      actions={actions}
    />,
  );
  return actions;
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('Workspace 优先导航', () => {
  it('组内按更新时间排序，长标题保留完整 title', () => {
    renderSidebar();
    const group = screen.getByRole('region', {name: workspaceA.name});
    const titles = Array.from(group.querySelectorAll('.conversation-copy strong')).map(node => node.textContent);
    expect(titles).toEqual([alphaNewer.title, alphaOlder.title, longConversation.title]);
  });

  it('搜索只过滤匹配会话，不跨 Workspace 混排，并支持 Escape 清空', async () => {
    const user = userEvent.setup();
    renderSidebar();
    const search = screen.getByRole('searchbox', {name: '搜索工作区或会话'});
    await user.type(search, 'Beta 计划');

    expect(screen.getByText(betaOne.title)).toBeVisible();
    expect(screen.getByText(betaTwo.title)).toBeVisible();
    expect(screen.queryByText(alphaNewer.title)).not.toBeInTheDocument();
    expect(within(screen.getByRole('region', {name: workspaceB.name})).getByText(betaOne.title)).toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent('找到 2 条会话');

    await user.keyboard('{Escape}');
    expect(search).toHaveValue('');
    expect(screen.getByText(alphaNewer.title)).toBeVisible();
  });

  it('搜索 Workspace 名称时保留该组全部会话，空结果可一键清除', async () => {
    const user = userEvent.setup();
    renderSidebar();
    const search = screen.getByRole('searchbox', {name: '搜索工作区或会话'});
    await user.type(search, workspaceB.name);
    expect(screen.getByText(betaOne.title)).toBeVisible();
    expect(screen.getByText(betaTwo.title)).toBeVisible();
    expect(screen.queryByText(alphaNewer.title)).not.toBeInTheDocument();

    await user.clear(search);
    await user.type(search, '不存在的关键词');
    expect(screen.getByText('没有匹配的工作区或会话')).toBeVisible();
    const emptyNav = screen.getByRole('navigation', {name: '工作区分组'});
    await user.click(within(emptyNav).getByRole('button', {name: '清除搜索'}));
    expect(search).toHaveValue('');
  });

  it('折叠状态持久化，损坏的新键安全回退为展开', async () => {
    const user = userEvent.setup();
    renderSidebar();
    await user.click(screen.getByRole('button', {name: '折叠「工作区 B」'}));
    const group = screen.getByRole('region', {name: workspaceB.name});
    expect(within(group).queryByText(betaOne.title)).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]')).toEqual([workspaceB.id]);

    cleanup();
    renderSidebar();
    expect(screen.getByRole('button', {name: '展开「工作区 B」'})).toHaveAttribute('aria-expanded', 'false');

    cleanup();
    localStorage.setItem(STORAGE_KEY, '{broken json');
    renderSidebar();
    expect(screen.getByText(betaOne.title)).toBeVisible();
  });

  it('旧折叠键可迁移到新键，非法成员被忽略', () => {
    localStorage.setItem(LEGACY_KEY, JSON.stringify([workspaceB.id, 42, null]));
    renderSidebar();
    expect(screen.getByRole('button', {name: '展开「工作区 B」'})).toHaveAttribute('aria-expanded', 'false');
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]')).toEqual([workspaceB.id]);
  });

  it('超长标题完整值由 title 提供，不丢失可访问文本', () => {
    renderSidebar();
    const options = screen.getByRole('region', {name: workspaceA.name});
    const node = within(options).getByText(longTitle);
    expect(node).toHaveAttribute('title', longTitle);
  });
});
