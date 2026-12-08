import {MessageSquare, Settings} from 'lucide-react';

export type AppView = 'workbench' | 'settings';

interface AppRailProps {
  view: AppView;
  onNavigate: (view: AppView) => void;
}

/** 一级导轨只承载两个入口：对话与设置；设置固定左下。 */
export function AppRail({view, onNavigate}: AppRailProps) {
  return (
    <nav className="app-rail" aria-label="一级导航">
      <button
        type="button"
        className={'app-rail-item' + (view === 'workbench' ? ' is-active' : '')}
        onClick={() => onNavigate('workbench')}
        aria-current={view === 'workbench' ? 'page' : undefined}
        title="对话"
      >
        <MessageSquare size={17} aria-hidden="true" />
        <span>对话</span>
      </button>
      <span className="app-rail-spacer" />
      <button
        type="button"
        className={'app-rail-item' + (view === 'settings' ? ' is-active' : '')}
        onClick={() => onNavigate('settings')}
        aria-current={view === 'settings' ? 'page' : undefined}
        title="设置"
      >
        <Settings size={17} aria-hidden="true" />
        <span>设置</span>
      </button>
    </nav>
  );
}
