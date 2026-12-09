import {ChevronRight, MoreHorizontal} from 'lucide-react';
import type {Conversation} from '../../api/types';
import {STATUS_LABELS, conversationStatusKey} from '../../app/sidebarView';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});
const dateTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
});

/** 当天只显示时刻；跨天的会话补上日期，避免在「昨天/更早」分组里看到孤立的时间。 */
export function formatTime(value: string, now: Date = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const sameDay =
    date.getFullYear() === now.getFullYear()
    && date.getMonth() === now.getMonth()
    && date.getDate() === now.getDate();
  return (sameDay ? timeFormatter : dateTimeFormatter).format(date);
}

interface ConversationRowProps {
  conversation: Conversation;
  active: boolean;
  menuOpen: boolean;
  /** 跨工作区浏览且未按工作区分组时显示，避免行内看不出归属。 */
  workspaceLabel?: string;
  onSelect: (conversationId: string) => void;
  onOpenMenu: (conversationId: string) => void;
}

export function ConversationRow({
  conversation,
  active,
  menuOpen,
  workspaceLabel,
  onSelect,
  onOpenMenu,
}: ConversationRowProps) {
  const statusKey = conversationStatusKey(conversation);
  const statusLabel = STATUS_LABELS[statusKey];
  return (
    <div className={cx('conversation-row', active && 'is-active')}>
      <button
        type="button"
        className={cx('conversation-item', active && 'is-active')}
        aria-current={active ? 'true' : undefined}
        onClick={() => onSelect(conversation.id)}
      >
        <span
          className={cx('conversation-dot', 'status-' + statusKey)}
          role="img"
          aria-label={'运行状态：' + statusLabel}
          title={statusLabel}
        />
        <span className="conversation-copy">
          <strong title={conversation.title}>{conversation.title}</strong>
          <span className="conversation-meta">
            {workspaceLabel && <small className="conversation-workspace">{workspaceLabel}</small>}
            <small>{formatTime(conversation.updated_at)}</small>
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
