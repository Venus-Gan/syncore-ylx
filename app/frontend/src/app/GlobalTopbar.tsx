import {PanelRightClose, PanelRightOpen, Search} from 'lucide-react';
import type {Conversation} from '../api/types';
import {PendingBell} from './PendingBell';
export type RunStatusTone = 'active' | 'done' | 'failed' | 'idle';

interface GlobalTopbarProps {
  title: string;
  subtitle: string;
  connected: boolean;
  conversations: readonly Conversation[];
  workspaceNames: ReadonlyMap<string, string>;
  onSelectConversation: (conversationId: string) => void;
  runStatus: {label: string; tone: RunStatusTone} | null;
  inspectorCollapsed?: boolean;
  onToggleInspector?: () => void;
}

export function GlobalTopbar({title, subtitle, connected, conversations, workspaceNames, onSelectConversation, runStatus, inspectorCollapsed, onToggleInspector}: GlobalTopbarProps) {
  return (
    <header className="topbar">
      <div className="topbar-title"><strong>{title}</strong><small>{subtitle}</small></div>
      <div className="topbar-center">
        <button type="button" className="topbar-search" onClick={() => document.getElementById('nav-workspace-search')?.focus()}>
          <Search size={15} aria-hidden="true" /><span>搜索会话或设置</span><kbd>⌘ K</kbd>
        </button>
        <PendingBell conversations={conversations} workspaceNames={workspaceNames} onSelect={onSelectConversation} />
        {onToggleInspector && (
          <button type="button" className="topbar-action" onClick={onToggleInspector} aria-pressed={!inspectorCollapsed}>
            {inspectorCollapsed ? <PanelRightOpen size={16} /> : <PanelRightClose size={16} />}
            <span>{inspectorCollapsed ? '展开检查' : '收起检查'}</span>
          </button>
        )}
        {!runStatus && <span className="status-line"><span className="status-dot" />{connected ? '事件已连接' : '本地运行就绪'}</span>}
        {runStatus && <span className={'run-chip ' + runStatus.tone}>{runStatus.label}</span>}
      </div>
    </header>
  );
}
