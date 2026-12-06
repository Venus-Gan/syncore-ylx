import {ChevronRight, MoreHorizontal, TriangleAlert} from 'lucide-react';
import type {ReactNode} from 'react';
import type {Conversation} from '../../api/types';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

/** 路径保留尾部，便于确认目录归属；完整值放在 title 中。 */
export function shortenTail(value: string, max = 30) {
  return value.length <= max ? value : '…' + value.slice(-(max - 1));
}

export function byUpdatedDesc(left: Conversation, right: Conversation) {
  const leftTime = Date.parse(left.updated_at);
  const rightTime = Date.parse(right.updated_at);
  if (Number.isNaN(leftTime) || Number.isNaN(rightTime)) return 0;
  return rightTime - leftTime;
}

export interface WorkspaceGroupModel {
  id: string;
  name: string;
  rootPath: string | null;
  conversations: Conversation[];
  unassigned: boolean;
}

interface WorkspaceGroupProps {
  group: WorkspaceGroupModel;
  expanded: boolean;
  isCurrent: boolean;
  toggleDisabled?: boolean;
  menuOpen: boolean;
  menu?: ReactNode;
  onToggle: (groupId: string) => void;
  onActivate: (workspaceId: string) => void;
  onOpenMenu: (workspaceId: string) => void;
  children: ReactNode;
}

/**
 * 组头三个独立操作区：chevron 只折叠/展开，名称只切换当前工作区，⋯ 只开菜单。
 * 三者都是原生 button，可分别用键盘操作，不把两个动作叠在同一控件上。
 */
export function WorkspaceGroup({
  group,
  expanded,
  isCurrent,
  toggleDisabled = false,
  menuOpen,
  menu,
  onToggle,
  onActivate,
  onOpenMenu,
  children,
}: WorkspaceGroupProps) {
  const listId = 'workspace-sessions-' + group.id;
  return (
    <section className="workspace-group" aria-label={group.name}>
      <div className={cx('workspace-header', isCurrent && 'is-current')}>
        {group.unassigned ? (
          <TriangleAlert className="workspace-alert" size={14} aria-hidden="true" />
        ) : (
          <button
            type="button"
            className="workspace-chevron-button"
            aria-label={(expanded ? '折叠' : '展开') + '「' + group.name + '」'}
            aria-expanded={expanded}
            aria-controls={listId}
            disabled={toggleDisabled}
            title={toggleDisabled ? '搜索时自动展开匹配结果' : undefined}
            onClick={() => onToggle(group.id)}
          >
            <ChevronRight
              className={cx('workspace-chevron', expanded && 'is-open')}
              size={14}
              aria-hidden="true"
            />
          </button>
        )}
        {group.unassigned ? (
          <span className="workspace-name">{group.name}</span>
        ) : (
          <button
            type="button"
            className="workspace-name-button"
            aria-pressed={isCurrent}
            title={isCurrent ? '当前工作区' : '切换到「' + group.name + '」'}
            onClick={() => onActivate(group.id)}
          >
            <span className="workspace-name">{group.name}</span>
          </button>
        )}
        {isCurrent && <span className="workspace-current">当前</span>}
        <span className="workspace-count" title={group.conversations.length + ' 条对话'}>
          {group.conversations.length}
        </span>
        {!group.unassigned && (
          <button
            type="button"
            className="row-menu-trigger"
            aria-label={'「' + group.name + '」更多操作'}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => onOpenMenu(group.id)}
          >
            <MoreHorizontal size={14} aria-hidden="true" />
          </button>
        )}
        {menu}
      </div>
      {expanded && (
        <div className="workspace-body" id={listId}>
          {group.rootPath && (
            <p className="workspace-path" title={group.rootPath}>{shortenTail(group.rootPath)}</p>
          )}
          {children}
        </div>
      )}
    </section>
  );
}
