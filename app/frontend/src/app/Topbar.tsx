import type {Conversation} from '../api/types';
import {PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen} from 'lucide-react';
import {PendingBell} from './PendingBell';

export type RunStatusTone = 'active' | 'done' | 'failed' | 'idle';

export interface TopbarProps {
  connected: boolean;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  onToggleLeft: () => void;
  onToggleRight: () => void;
  conversations: readonly Conversation[];
  workspaceNames: ReadonlyMap<string, string>;
  onSelectConversation: (conversationId: string) => void;
  runStatus: {label: string; tone: RunStatusTone} | null;
  showInspectorToggle?: boolean;
}

const statusIcon: Record<RunStatusTone, string> = {
  active: '◌',
  done: '✓',
  failed: '×',
  idle: '·',
};

/** 顶栏：品牌、左/右栏开关、当前 Run 状态和待处理铃铛；模型与主题不在这里重复。 */
export function Topbar({
  connected,
  leftCollapsed,
  rightCollapsed,
  onToggleLeft,
  onToggleRight,
  conversations,
  workspaceNames,
  onSelectConversation,
  runStatus,
  showInspectorToggle = true,
}: TopbarProps) {
  return (
    <header className="topbar">
      <div className="brand-lockup">
        <div className="brand-mark"><span aria-hidden="true">灵</span></div>
        <div>
          <strong>云灵汐</strong>
          <span>local agent workbench</span>
        </div>
      </div>
      <div className="topbar-center">
        {runStatus ? (
          <span className={'run-status-pill is-' + runStatus.tone} role="status" aria-live="polite">
            <span className="run-status-icon" aria-hidden="true">{statusIcon[runStatus.tone]}</span>
            <span>{runStatus.label}</span>
          </span>
        ) : (
          <span className={'runtime-status' + (connected ? ' is-connected' : '')}>
            <span className="live-dot" />
            {connected ? '事件已连接' : '本地运行就绪'}
          </span>
        )}
      </div>
      <div className="topbar-actions">
        <div className="panel-toggles" role="group" aria-label="面板显示">
          <button
            type="button"
            className="icon-button small"
            onClick={onToggleLeft}
            aria-pressed={!leftCollapsed}
            aria-label={leftCollapsed ? '展开左栏' : '收起左栏'}
            title={leftCollapsed ? '展开左栏' : '收起左栏'}
          >
            {leftCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>
          {showInspectorToggle && (
            <button
              type="button"
              className="icon-button small"
              onClick={onToggleRight}
              aria-pressed={!rightCollapsed}
              aria-label={rightCollapsed ? '展开右栏' : '收起右栏'}
              title={rightCollapsed ? '展开右栏' : '收起右栏'}
            >
              {rightCollapsed ? <PanelRightOpen size={16} /> : <PanelRightClose size={16} />}
            </button>
          )}
        </div>
        <PendingBell
          conversations={conversations}
          workspaceNames={workspaceNames}
          onSelect={onSelectConversation}
        />
      </div>
    </header>
  );
}
