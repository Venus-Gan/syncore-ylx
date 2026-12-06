import {ChevronRight, MoreHorizontal} from 'lucide-react';
import type {Conversation} from '../../api/types';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

export function formatTime(value: string) {
  return timeFormatter.format(new Date(value));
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
          <small>{formatTime(conversation.updated_at)}</small>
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
