import {ChevronRight, MoreHorizontal} from 'lucide-react';
import type {Conversation} from '../../api/types';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

const runStatusLabels = {
  pending: '待运行',
  running: '运行中',
  waiting_for_approval: '等待审批',
  cancelling: '取消中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
} as const;

type RunStatus = keyof typeof runStatusLabels;

export function formatTime(value: string) {
  return timeFormatter.format(new Date(value));
}

export function conversationRunStatus(conversation: Conversation) {
  return conversation.active_run_status ?? conversation.latest_run_status ?? null;
}

export function conversationRunStatusLabel(status: RunStatus | null) {
  return status ? runStatusLabels[status] : null;
}

interface ConversationRowProps {
  conversation: Conversation;
  active: boolean;
  menuOpen: boolean;
  onSelect: (conversationId: string) => void;
  onOpenMenu: (conversationId: string) => void;
}

export function ConversationRow({
  conversation,
  active,
  menuOpen,
  onSelect,
  onOpenMenu,
}: ConversationRowProps) {
  const status = conversationRunStatus(conversation);
  const statusLabel = conversationRunStatusLabel(status);
  return (
    <div className={cx('conversation-row', active && 'is-active')}>
      <button
        type="button"
        className={cx('conversation-item', active && 'is-active')}
        aria-current={active ? 'true' : undefined}
        onClick={() => onSelect(conversation.id)}
      >
        <span className="conversation-copy">
          <strong title={conversation.title}>{conversation.title}</strong>
          <span className="conversation-meta">
            <small>{formatTime(conversation.updated_at)}</small>
            {statusLabel && (
              <span
                className={cx('conversation-status', 'status-' + status)}
                aria-label={'运行状态：' + statusLabel}
              >
                {statusLabel}
              </span>
            )}
          </span>
        </span>
        <ChevronRight size={15} aria-hidden="true" />
      </button>
      <button
        type="button"
        className="row-menu-trigger"
        aria-label={'「' + conversation.title + '」更多操作'}
        aria-haspopup="menu"
        aria-expanded={menuOpen}
        onClick={() => onOpenMenu(conversation.id)}
      >
        <MoreHorizontal size={14} aria-hidden="true" />
      </button>
    </div>
  );
}
