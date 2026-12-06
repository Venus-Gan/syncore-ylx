import {cleanup, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {Conversation} from '../../api/types';
import {ConversationRow, conversationRunStatusLabel} from './ConversationRow';

const baseConversation: Conversation = {
  id: 'conversation-1',
  profile_id: 'profile-1',
  workspace_id: 'workspace-1',
  title: '这是一条很长的会话标题，用来确认状态徽标不会改变两行截断行为',
  title_source: 'manual',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
};

function renderRow(overrides: Partial<Conversation> = {}) {
  return render(
    <ConversationRow
      conversation={{...baseConversation, ...overrides}}
      active={false}
      menuOpen={false}
      onSelect={vi.fn()}
      onOpenMenu={vi.fn()}
    />,
  );
}

afterEach(cleanup);

describe('ConversationRow run status', () => {
  it.each([
    ['pending', '待运行'],
    ['running', '运行中'],
    ['waiting_for_approval', '等待审批'],
    ['cancelling', '取消中'],
    ['succeeded', '已完成'],
    ['failed', '失败'],
    ['cancelled', '已取消'],
    ['interrupted', '已中断'],
  ] as const)('renders %s as readable text and ARIA', (status, label) => {
    renderRow({active_run_status: status, latest_run_status: 'failed'});
    const badge = screen.getByLabelText('运行状态：' + label);
    expect(badge).toHaveTextContent(label);
    expect(badge).toHaveClass('status-' + status);
    expect(screen.getAllByLabelText(/^运行状态：/)).toHaveLength(1);
  });

  it('falls back to latest_run_status when there is no active run', () => {
    renderRow({active_run_status: null, latest_run_status: 'cancelled'});
    expect(screen.getByLabelText('运行状态：已取消')).toHaveTextContent('已取消');
  });

  it('does not render a badge when both statuses are null', () => {
    renderRow({active_run_status: null, latest_run_status: null});
    expect(screen.queryByLabelText(/运行状态：/)).not.toBeInTheDocument();
  });

  it('keeps the full title available while rendering the badge', () => {
    renderRow({active_run_status: 'running'});
    expect(screen.getByTitle(baseConversation.title)).toHaveAttribute('title', baseConversation.title);
    expect(conversationRunStatusLabel('interrupted')).toBe('已中断');
  });
});
