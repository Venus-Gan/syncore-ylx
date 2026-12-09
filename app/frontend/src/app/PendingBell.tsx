import {Bell} from 'lucide-react';
import {useEffect, useMemo, useRef, useState} from 'react';
import type {Conversation} from '../api/types';
import {STATUS_LABELS, conversationStatusKey} from './sidebarView';

interface PendingBellProps {
  conversations: readonly Conversation[];
  workspaceNames: ReadonlyMap<string, string>;
  onSelect: (conversationId: string) => void;
}

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

/**
 * 顶栏铃铛：只做「待处理提醒」入口，不是通知中心。
 * 列出所有等待人工处理的会话（待确认 / 待回答），点击即跳到对应会话。
 */
export function PendingBell({conversations, workspaceNames, onSelect}: PendingBellProps) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement | null>(null);
  const items = useMemo(
    () => conversations.filter(conversation => conversation.active_run_status === 'waiting_for_approval'),
    [conversations],
  );

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    // Esc 只关闭提醒浮层，不会跳过任何审批。
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  return (
    <div className="bell" ref={root}>
      <button
        type="button"
        className={cx('icon-button', 'bell-button', items.length > 0 && 'has-pending')}
        aria-label={items.length > 0 ? '待处理提醒 ' + items.length + ' 条' : '待处理提醒'}
        aria-expanded={open}
        aria-haspopup="dialog"
        title="待处理提醒"
        onClick={() => setOpen(value => !value)}
      >
        <Bell size={16} />
        {items.length > 0 && <span className="bell-badge">{items.length}</span>}
      </button>
      {open && (
        <div className="bell-popover" role="dialog" aria-label="待处理提醒">
          <div className="bell-popover-head">
            <strong>待处理提醒</strong>
            <span>{items.length} 条</span>
          </div>
          {items.length === 0 ? (
            <p className="empty-note">没有等待你处理的审批或提问。</p>
          ) : (
            <ul className="bell-list">
              {items.map(item => {
                const key = conversationStatusKey(item);
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="bell-item"
                      onClick={() => {
                        onSelect(item.id);
                        setOpen(false);
                      }}
                    >
                      <span className={'conversation-dot status-' + key} aria-hidden="true" />
                      <span className="bell-item-copy">
                        <strong>{item.title}</strong>
                        <small>
                          {STATUS_LABELS[key]} · {(item.workspace_id ? workspaceNames.get(item.workspace_id) : null) ?? '未归属'}
                        </small>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
