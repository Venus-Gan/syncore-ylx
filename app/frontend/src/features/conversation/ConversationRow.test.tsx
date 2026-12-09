import {cleanup, render, screen, within} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {Conversation} from '../../api/types';
import {ConversationRow, formatTime} from './ConversationRow';

const baseConversation: Conversation = {
  id: 'conversation-1',
  profile_id: 'profile-1',
  workspace_id: 'workspace-1',
  title: '这是一条很长的会话标题，用来确认状态圆点不会改变两行截断行为',
  title_source: 'manual',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
};

function renderRow(overrides: Partial<Conversation> = {}, workspaceLabel?: string) {
  return render(
    <ConversationRow
      conversation={{...baseConversation, ...overrides}}
      active={false}
      menuOpen={false}
      workspaceLabel={workspaceLabel}
      onSelect={vi.fn()}
      onOpenMenu={vi.fn()}
    />,
  );
}

afterEach(cleanup);

describe('ConversationRow 状态圆点', () => {
  it.each([
    [{active_run_status: 'pending'}, '待运行', 'status-pending'],
    [{active_run_status: 'running'}, '运行中', 'status-running'],
    [{active_run_status: 'cancelling'}, '取消中', 'status-cancelling'],
    [
      {active_run_status: 'waiting_for_approval', pending_approval_kind: 'approval'},
      '待确认',
      'status-confirm',
    ],
    [
      {active_run_status: 'waiting_for_approval', pending_approval_kind: null},
      '待确认',
      'status-confirm',
    ],
    [
      {active_run_status: 'waiting_for_approval', pending_approval_kind: 'question'},
      '待回答',
      'status-question',
    ],
    [{active_run_status: null, latest_run_status: 'succeeded'}, '已完成', 'status-done'],
    [{active_run_status: null, latest_run_status: 'failed'}, '失败', 'status-failed'],
    [{active_run_status: null, latest_run_status: 'interrupted'}, '已中断', 'status-interrupted'],
    [{active_run_status: null, latest_run_status: 'cancelled'}, '已取消', 'status-cancelled'],
    [{active_run_status: null, latest_run_status: null}, '未运行', 'status-idle'],
  ] as const)('把 %o 渲染为 %s 圆点', (overrides, label, className) => {
    renderRow({...overrides});
    const dot = screen.getByLabelText('运行状态：' + label);
    expect(dot).toHaveClass('conversation-dot', className);
    expect(dot).toHaveAttribute('title', label);
    expect(dot).toHaveTextContent('');
    expect(screen.getAllByLabelText(/^运行状态：/)).toHaveLength(1);
  });

  it('活动 Run 优先于最近一次运行的状态', () => {
    renderRow({active_run_status: 'running', latest_run_status: 'failed'});
    expect(screen.getByLabelText('运行状态：运行中')).toBeInTheDocument();
    expect(screen.queryByLabelText('运行状态：失败')).not.toBeInTheDocument();
  });

  it('行内不显示模型名与专家名，完整标题由 title 提供', () => {
    renderRow({active_run_status: 'running'});
    expect(screen.getByTitle(baseConversation.title)).toHaveTextContent(baseConversation.title);
    expect(screen.queryByText(/deepseek/)).not.toBeInTheDocument();
  });

  it('仅在传入工作区标签时显示归属', () => {
    renderRow();
    expect(document.querySelector('.conversation-workspace')).toBeNull();
    cleanup();
    renderRow({}, '工作区 B');
    const meta = document.querySelector('.conversation-meta');
    expect(meta).not.toBeNull();
    expect(within(meta as HTMLElement).getByText('工作区 B')).toHaveClass('conversation-workspace');
  });
});

describe('formatTime', () => {
  it('当天只显示时刻，跨天补上日期', () => {
    const now = new Date('2026-01-05T05:00:00Z');
    const today = formatTime('2026-01-05T02:00:00Z', now);
    const older = formatTime('2026-01-04T02:00:00Z', now);
    expect(today).not.toBe('');
    expect(older).not.toBe(today);
    expect(older.length).toBeGreaterThan(today.length);
  });

  it('非法时间返回空字符串', () => {
    expect(formatTime('not-a-date')).toBe('');
  });
});
