import {Brain, Database, FolderCog, MessageSquare, Palette, Plus, Settings} from 'lucide-react';
import type {ReactNode} from 'react';
import type {SettingsSection} from './SettingsPage';

interface GlobalNavProps {
  view: 'workbench' | 'settings';
  section?: SettingsSection;
  workspaceName: string;
  conversationCount: number;
  expertCount: number;
  onNewConversation: () => void;
  onNavigate: (view: 'workbench' | 'settings', section?: SettingsSection) => void;
  children: ReactNode;
}

export function GlobalNav({view, section, workspaceName, conversationCount, expertCount, onNewConversation, onNavigate, children}: GlobalNavProps) {
  const item = (id: 'workbench' | SettingsSection, label: string, icon: typeof MessageSquare, count?: number) => {
    const active = id === 'workbench' ? view === 'workbench' : view === 'settings' && section === id;
    const Icon = icon;
    return (
      <button type="button" className={'nav-item' + (active ? ' active' : '')} aria-current={active ? 'page' : undefined}
        onClick={() => id === 'workbench' ? onNavigate('workbench') : onNavigate('settings', id)}>
        <Icon size={16} aria-hidden="true" /><span>{label}</span>{count !== undefined && <span className="count" aria-hidden="true">{count}</span>}
      </button>
    );
  };
  return (
    <aside className="sidebar" aria-label="云灵汐导航">
      <div className="brand"><span className="brand-mark">灵</span><span className="brand-copy"><strong>云灵汐</strong><small>Agent workbench</small></span></div>
      <div className="workspace-switch"><span>{workspaceName}<small>当前 Workspace</small></span></div>
      <button type="button" className="new-chat" onClick={onNewConversation}><Plus size={16} aria-hidden="true" />新建对话</button>
      <div className="nav-section">工作空间</div>
      <nav className="nav-list" aria-label="工作空间导航">
        {item('workbench', '对话', MessageSquare, conversationCount)}
        {item('experts', '专家', Brain, expertCount)}
        {item('memory', '长期记忆', Database)}
      </nav>
      <div className="nav-section">系统</div>
      <nav className="nav-list" aria-label="系统设置导航">
        {item('runtime', '工作区配置', FolderCog)}
        {item('providers', '模型与供应商', Settings)}
        {item('appearance', '外观与交互', Palette)}
      </nav>
      <div className="nav-section">会话</div>
      <div className="sidebar-conversations">{children}</div>
      <div className="sidebar-bottom"><span className="status-dot" /><span>本地 Host 已就绪 · 127.0.0.1</span></div>
    </aside>
  );
}
