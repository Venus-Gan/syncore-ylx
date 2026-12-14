import {ArrowLeft, Check, Monitor, Moon, Palette, Sun} from 'lucide-react';
import type {
  Conversation,
  Expert,
  ExpertCreate,
  ExpertUpdate,
  Provider,
  Workspace,
  WorkspaceExpert,
  WorkspaceExpertCreate,
  WorkspaceRuntimeConfig,
  WorkspaceRuntimeConfigUpdate,
} from '../api/types';
import {ProviderSettings} from '../features/provider/ProviderSettings';
import {ExpertSettings} from './ExpertSettings';
import {MemorySettings} from './MemorySettings';
import {WorkspaceRuntimeSettings} from './WorkspaceRuntimeSettings';

export type SettingsSection = 'experts' | 'memory' | 'runtime' | 'providers' | 'appearance';

interface SettingsPageProps {
  section: SettingsSection;
  theme: 'dark' | 'light';
  workspaceId: string;
  runtimeConfig: WorkspaceRuntimeConfig | null;
  providers: readonly Provider[];
  experts: readonly Expert[];
  workspaceExperts: readonly WorkspaceExpert[];
  conversations: readonly Conversation[];
  workspaces: readonly Workspace[];
  onThemeChange: (theme: 'dark' | 'light') => void;
  onSectionChange: (section: SettingsSection) => void;
  onSaveRuntimeConfig: (body: WorkspaceRuntimeConfigUpdate) => Promise<void>;
  onCreateExpert: (body: ExpertCreate) => Promise<void>;
  onUpdateExpert: (expertId: string, body: ExpertUpdate) => Promise<void>;
  onArchiveExpert: (expertId: string) => Promise<void>;
  onUnarchiveExpert: (expertId: string) => Promise<void>;
  onDeleteExpert: (expertId: string) => Promise<void>;
  onCreateWorkspaceExpert: (body: WorkspaceExpertCreate) => Promise<void>;
  onSyncWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
  onArchiveWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
  onDeleteWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
  onCreateExpertConversation: (expertId: string) => Promise<void>;
  onOpenConversation: (conversationId: string) => void;
  onBack: () => void;
  onChanged: () => Promise<void>;
}

const sectionCopy: Record<SettingsSection, {title: string; description: string}> = {
  experts: {
    title: '专家',
    description: '创建、编辑和归档用户 Expert，管理当前 Workspace 的专家实例，并从独立 Home 发起直属会话。',
  },
  memory: {
    title: '长期记忆',
    description: '按 Expert 或 Workspace 审查、撤销和软删除显式 MemoryCommit；checkpoint 不会自动成为长期记忆。',
  },
  runtime: {
    title: '工作区运行配置',
    description: '编辑普通 Workspace 的默认提示词、Provider、模型与推理设置；保存后只影响新 Run。',
  },
  providers: {
    title: '模型与供应商',
    description: '连接服务、填写密钥，再一键获取模型与能力。缺失字段会套用默认值并标记来源。',
  },
  appearance: {
    title: '外观',
    description: '外观只影响本机界面，不改变会话或运行配置。',
  },
};

/** 统一桌面壳设置页：全局导航保持可见，不再叠加设置二级导航。 */
export function SettingsPage({
  section,
  theme,
  workspaceId,
  runtimeConfig,
  providers,
  experts,
  workspaceExperts,
  conversations,
  workspaces,
  onThemeChange,
  onSectionChange,
  onSaveRuntimeConfig,
  onCreateExpert,
  onUpdateExpert,
  onArchiveExpert,
  onUnarchiveExpert,
  onDeleteExpert,
  onCreateWorkspaceExpert,
  onSyncWorkspaceExpert,
  onArchiveWorkspaceExpert,
  onDeleteWorkspaceExpert,
  onCreateExpertConversation,
  onOpenConversation,
  onBack,
  onChanged,
}: SettingsPageProps) {
  const copy = sectionCopy[section];
  return (
    <div className="settings-page">
      <main className="settings-content">
        <header className="settings-content-head">
          <div>
            <div className="settings-breadcrumb">设置 / {copy.title}</div>
            <h1>{copy.title}</h1>
            <p>{copy.description}</p>
          </div>
          <button type="button" className="settings-back" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            返回对话
          </button>
        </header>

        {section === 'experts' ? (
          <ExpertSettings
            experts={experts}
            workspaceExperts={workspaceExperts}
            conversations={conversations}
            providers={providers}
            workspaces={workspaces}
            currentWorkspaceId={workspaceId}
            onCreate={onCreateExpert}
            onUpdate={onUpdateExpert}
            onArchive={onArchiveExpert}
            onUnarchive={onUnarchiveExpert}
            onDelete={onDeleteExpert}
            onCreateWorkspaceExpert={onCreateWorkspaceExpert}
            onSyncWorkspaceExpert={onSyncWorkspaceExpert}
            onArchiveWorkspaceExpert={onArchiveWorkspaceExpert}
            onDeleteWorkspaceExpert={onDeleteWorkspaceExpert}
            onCreateConversation={onCreateExpertConversation}
            onOpenConversation={onOpenConversation}
          />
        ) : section === 'memory' ? (
          <MemorySettings currentWorkspaceId={workspaceId} experts={experts} />
        ) : section === 'runtime' ? (
          <WorkspaceRuntimeSettings
            workspaceId={workspaceId}
            config={runtimeConfig}
            providers={providers}
            onSave={onSaveRuntimeConfig}
          />
        ) : section === 'providers' ? (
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