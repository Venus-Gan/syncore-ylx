import {ArrowLeft, Check, Monitor, Moon, Palette, ServerCog, Sun} from 'lucide-react';
import {ProviderSettings} from '../features/provider/ProviderSettings';

export type SettingsSection = 'providers' | 'appearance';

interface SettingsPageProps {
  section: SettingsSection;
  theme: 'dark' | 'light';
  navCollapsed: boolean;
  onThemeChange: (theme: 'dark' | 'light') => void;
  onSectionChange: (section: SettingsSection) => void;
  onBack: () => void;
  onChanged: () => Promise<void>;
}

const sections: Array<{
  id: SettingsSection;
  label: string;
  group: string;
  icon: typeof ServerCog;
}> = [
  {id: 'providers', label: '模型与供应商', group: 'WORKBENCH', icon: ServerCog},
  {id: 'appearance', label: '外观', group: 'APPEARANCE', icon: Palette},
];

/** 全屏设置：工作区、会话侧栏和检查器不挂载，只保留设置导航与内容。 */
export function SettingsPage({
  section,
  theme,
  navCollapsed,
  onThemeChange,
  onSectionChange,
  onBack,
  onChanged,
}: SettingsPageProps) {
  return (
    <div className={'settings-page' + (navCollapsed ? ' is-nav-collapsed' : '')}>
      {!navCollapsed && (
        <aside className="settings-nav" aria-label="设置导航">
          <div className="settings-nav-head">
            <strong>设置</strong>
            <span>LOCAL</span>
          </div>
          <div className="settings-nav-scroll">
            {sections.map((item, index) => {
              const previous = sections[index - 1];
              const Icon = item.icon;
              return (
                <div key={item.id}>
                  {(!previous || previous.group !== item.group) && (
                    <div className="settings-group">{item.group}</div>
                  )}
                  <button
                    type="button"
                    className={'settings-nav-item' + (section === item.id ? ' is-active' : '')}
                    onClick={() => onSectionChange(item.id)}
                    aria-current={section === item.id ? 'page' : undefined}
                  >
                    <Icon size={16} aria-hidden="true" />
                    <span>{item.label}</span>
                  </button>
                </div>
              );
            })}
          </div>
          <div className="settings-nav-foot">
            <span>本地工作台 · 127.0.0.1</span>
            <span>密钥只写入本机凭据库</span>
          </div>
        </aside>
      )}

      <main className="settings-content">
        <header className="settings-content-head">
          <div>
            <div className="settings-breadcrumb">设置 / {section === 'providers' ? '模型与供应商' : '外观'}</div>
            <h1>{section === 'providers' ? '模型与供应商' : '外观'}</h1>
            <p>
              {section === 'providers'
                ? '连接服务、填写密钥，再一键获取模型与能力。缺失字段会套用默认值并标记来源。'
                : '外观只影响本机界面，不改变会话或运行配置。'}
            </p>
          </div>
          <button type="button" className="settings-back" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            返回对话
          </button>
        </header>

        {section === 'providers' ? (
          <ProviderSettings open inline onClose={onBack} onChanged={onChanged} />
        ) : (
          <section className="appearance-panel" aria-label="外观设置">
            <div className="appearance-heading">
              <Palette size={18} aria-hidden="true" />
              <div>
                <h2>主题</h2>
                <p>选择明亮或深色外观；偏好保存在本机浏览器。</p>
              </div>
            </div>
            <div className="theme-options" role="radiogroup" aria-label="主题">
              <button
                type="button"
                className={'theme-option' + (theme === 'light' ? ' is-selected' : '')}
                role="radio"
                aria-checked={theme === 'light'}
                onClick={() => onThemeChange('light')}
              >
                <Sun size={18} aria-hidden="true" />
                <span><strong>明亮</strong><small>当前默认的轻玻璃主题</small></span>
                {theme === 'light' && <Check size={16} aria-hidden="true" />}
              </button>
              <button
                type="button"
                className={'theme-option' + (theme === 'dark' ? ' is-selected' : '')}
                role="radio"
                aria-checked={theme === 'dark'}
                onClick={() => onThemeChange('dark')}
              >
                <Moon size={18} aria-hidden="true" />
                <span><strong>深色</strong><small>深色玻璃与低亮背景</small></span>
                {theme === 'dark' && <Check size={16} aria-hidden="true" />}
              </button>
            </div>
            <div className="appearance-note">
              <Monitor size={14} aria-hidden="true" />
              当前只提供主题切换；密度、字体等外观项在后续版本开放。
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
