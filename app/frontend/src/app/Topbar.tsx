import {AnimatePresence, motion} from 'motion/react';
import {Cpu, Layers3, Moon, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, Sun} from 'lucide-react';
import type {Conversation} from '../api/types';
import {PendingBell} from './PendingBell';

export interface TopbarProps {
  runtime: string;
  connected: boolean;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  onToggleLeft: () => void;
  onToggleRight: () => void;
  conversations: readonly Conversation[];
  workspaceNames: ReadonlyMap<string, string>;
  onSelectConversation: (conversationId: string) => void;
  modelLabel: string;
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
}

/** 顶栏：品牌、连接状态、面板开关、待处理铃铛、模型标识、主题切换。 */
export function Topbar({
  runtime,
  connected,
  leftCollapsed,
  rightCollapsed,
  onToggleLeft,
  onToggleRight,
  conversations,
  workspaceNames,
  onSelectConversation,
  modelLabel,
  theme,
  onToggleTheme,
}: TopbarProps) {
  return (
    <header className="topbar">
      <div className="brand-lockup">
        <div className="brand-mark"><Layers3 size={19} /></div>
        <div>
          <strong>syncore</strong>
          <span>local agent operating canvas</span>
        </div>
      </div>
      <div className="topbar-center">
        <span className={'live-dot' + (connected ? ' is-live' : '')} />
        <span>{connected ? 'EVENT STREAM CONNECTED' : 'LOCAL RUNTIME READY'}</span>
        <span className="topbar-coordinate">127.0.0.1 / {runtime.toUpperCase()}</span>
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
        </div>
        <PendingBell
          conversations={conversations}
          workspaceNames={workspaceNames}
          onSelect={onSelectConversation}
        />
        <div className="model-chip"><Cpu size={14} /><span>{modelLabel}</span></div>
        <button
          className="icon-button theme-toggle"
          onClick={onToggleTheme}
          aria-label={theme === 'dark' ? '切换到明亮主题' : '切换到深色主题'}
        >
          <AnimatePresence mode="wait" initial={false}>
            <motion.span
              key={theme}
              initial={{rotate: -35, opacity: 0}}
              animate={{rotate: 0, opacity: 1}}
              exit={{rotate: 35, opacity: 0}}
            >
              {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
            </motion.span>
          </AnimatePresence>
        </button>
      </div>
    </header>
  );
}
