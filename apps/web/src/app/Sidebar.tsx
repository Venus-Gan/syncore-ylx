import {
  ChevronRight,
  LoaderCircle,
  Plus,
  Info,
  TriangleAlert,
} from 'lucide-react';
import {useMemo, useState} from 'react';
import type {Conversation, Profile, Workspace} from '../api/types';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const COLLAPSED_STORAGE_KEY = 'syncore-nav-collapsed-workspaces';
const UNASSIGNED_GROUP_ID = '__unassigned__';

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

function time(value: string) {
  return timeFormatter.format(new Date(value));
}

function loadCollapsed(): string[] {
  try {
    const raw = localStorage.getItem(COLLAPSED_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

function saveCollapsed(ids: string[]) {
  try {
    localStorage.setItem(COLLAPSED_STORAGE_KEY, JSON.stringify(ids));
  } catch {
    // 本地存储不可用时只保留本次会话内的折叠状态
  }
}

/** 路径保留尾部，便于确认目录归属；完整值放在 title 中。 */
function shortenTail(value: string, max = 30) {
  return value.length <= max ? value : '…' + value.slice(-(max - 1));
}

function byUpdatedDesc(left: Conversation, right: Conversation) {
  const leftTime = Date.parse(left.updated_at);
  const rightTime = Date.parse(right.updated_at);
  if (Number.isNaN(leftTime) || Number.isNaN(rightTime)) return 0;
  return rightTime - leftTime;
}

interface WorkspaceGroup {
  id: string;
  name: string;
  rootPath: string | null;
  conversations: Conversation[];
  unassigned: boolean;
}

interface SidebarProps {
  workspaces: readonly Workspace[];
  conversations: readonly Conversation[];
  profiles: readonly Profile[];
  activeConversationId: string;
  activeWorkspaceId: string;
  fallbackModel: string;
  onSelectConversation: (conversationId: string) => void;
  onCreateConversation: (workspaceId: string) => Promise<void>;
}

export function Sidebar({
  workspaces,
  conversations,
  profiles,
  activeConversationId,
  activeWorkspaceId,
  fallbackModel,
  onSelectConversation,
  onCreateConversation,
}: SidebarProps) {
  const [collapsed, setCollapsed] = useState<string[]>(loadCollapsed);
  const [creating, setCreating] = useState<string | null>(null);
  const [createError, setCreateError] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);

  const groups = useMemo<WorkspaceGroup[]>(() => {
    const known = new Set(workspaces.map(workspace => workspace.id));
    const byWorkspace = new Map<string, Conversation[]>();
    const unassigned: Conversation[] = [];
    for (const conversation of [...conversations].sort(byUpdatedDesc)) {
      if (!known.has(conversation.workspace_id)) {
        unassigned.push(conversation);
        continue;
      }
      const bucket = byWorkspace.get(conversation.workspace_id);
      if (bucket) bucket.push(conversation);
      else byWorkspace.set(conversation.workspace_id, [conversation]);
    }
    const result = workspaces.map<WorkspaceGroup>(workspace => ({
      id: workspace.id,
      name: workspace.name,
      rootPath: workspace.root_path,
      conversations: byWorkspace.get(workspace.id) ?? [],
      unassigned: false,
    }));
    if (unassigned.length > 0) {
      result.push({
        id: UNASSIGNED_GROUP_ID,
        name: '未归属',
        rootPath: null,
        conversations: unassigned,
        unassigned: true,
      });
    }
    return result;
  }, [workspaces, conversations]);

  const activeWorkspace = workspaces.find(workspace => workspace.id === activeWorkspaceId) ?? null;
  const activeProfile = profiles.find(
    profile => profile.workspace_id === activeWorkspaceId && profile.kind === 'default',
  ) ?? null;
  const activeRootPath = activeWorkspace?.root_path ?? '';
  const agentHome = activeProfile?.agent_home ?? '';

  const toggleGroup = (groupId: string) => {
    setCollapsed(previous => {
      const next = previous.includes(groupId)
        ? previous.filter(item => item !== groupId)
        : [...previous, groupId];
      saveCollapsed(next);
      return next;
    });
  };

  const create = async (workspaceId: string, source: string) => {
    if (creating) return;
    setCreating(source);
    setCreateError('');
    try {
      await onCreateConversation(workspaceId);
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '新建对话失败');
    } finally {
      setCreating(null);
    }
  };

  return (
    <aside className="navigation-panel" aria-label="工作区与会话">
      <button
        type="button"
        className="nav-primary"
        onClick={() => void create(activeWorkspaceId, 'top')}
        disabled={creating !== null}
        aria-busy={creating === 'top'}
      >
        {creating === 'top' ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />}
        <span>新建对话</span>
      </button>
      {createError && <p className="nav-error" role="alert">{createError}</p>}

      <nav className="navigation-scroll" aria-label="工作区分组">
        {groups.map(group => {
          const holdsActive = group.conversations.some(item => item.id === activeConversationId);
          const isCurrent = holdsActive || (!group.unassigned && group.id === activeWorkspaceId);
          const expanded = holdsActive || !collapsed.includes(group.id);
          const listId = 'workspace-sessions-' + group.id;
          const header = (
            <>
              {group.unassigned ? (
                <TriangleAlert className="workspace-alert" size={14} aria-hidden="true" />
              ) : (
                <ChevronRight
                  className={cx('workspace-chevron', expanded && 'is-open')}
                  size={14}
                  aria-hidden="true"
                />
              )}
              <span className="workspace-name">{group.name}</span>
              {isCurrent && <span className="workspace-current">当前</span>}
              <span className="workspace-count" title={group.conversations.length + ' 条对话'}>
                {group.conversations.length}
              </span>
            </>
          );
          return (
            <section key={group.id} className="workspace-group">
              {group.unassigned || holdsActive ? (
                <div className={cx('workspace-header', isCurrent && 'is-current')}>{header}</div>
              ) : (
                <button
                  type="button"
                  className="workspace-header"
                  aria-expanded={expanded}
                  aria-controls={listId}
                  onClick={() => toggleGroup(group.id)}
                >
                  {header}
                </button>
              )}
              {expanded && (
                <div className="workspace-body" id={listId}>
                  {group.rootPath && (
                    <p className="workspace-path" title={group.rootPath}>{shortenTail(group.rootPath)}</p>
                  )}
                  {group.conversations.length === 0 ? (
                    group.unassigned ? (
                      <p className="workspace-empty-note">没有可归属的工作区，刷新后重试。</p>
                    ) : (
                      <div className="workspace-empty">
                        <p>这个工作区还没有对话</p>
                        <button
                          type="button"
                          className="workspace-empty-action"
                          onClick={() => void create(group.id, group.id)}
                          disabled={creating !== null}
                        >
                          在「{group.name}」中新建对话
                        </button>
                      </div>
                    )
                  ) : (
                    <div className="workspace-sessions">
                      {group.conversations.map(conversation => {
                        const active = conversation.id === activeConversationId;
                        return (
                          <button
                            key={conversation.id}
                            type="button"
                            className={cx('conversation-item', active && 'is-active')}
                            aria-current={active ? 'true' : undefined}
                            onClick={() => onSelectConversation(conversation.id)}
                          >
                            <span className="conversation-copy">
                              <strong>{conversation.title}</strong>
                              <small>{time(conversation.updated_at)}</small>
                            </span>
                            <ChevronRight size={15} aria-hidden="true" />
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </section>
          );
        })}
      </nav>

      <section className="nav-settings" aria-label="本地运行信息">
        <button
          type="button"
          className="nav-settings-toggle"
          aria-expanded={settingsOpen}
          aria-controls="nav-local-info-panel"
          onClick={() => setSettingsOpen(previous => !previous)}
        >
          <Info size={15} aria-hidden="true" />
          <span>本地运行信息</span>
          <ChevronRight
            className={cx('workspace-chevron', settingsOpen && 'is-open')}
            size={14}
            aria-hidden="true"
          />
        </button>
        {settingsOpen ? (
          <dl className="nav-settings-list" id="nav-local-info-panel">
            <div>
              <dt>Workspace 路径</dt>
              <dd title={activeRootPath || undefined}>{activeRootPath || '—'}</dd>
            </div>
            <div>
              <dt>默认专家</dt>
              <dd>{activeProfile?.name ?? '—'}</dd>
            </div>
            <div>
              <dt>模型</dt>
              <dd>{activeProfile?.model ?? fallbackModel}</dd>
            </div>
            <div>
              <dt>Agent Home</dt>
              <dd title={agentHome || undefined}>{agentHome || '—'}</dd>
            </div>
          </dl>
        ) : (
          <p className="nav-settings-summary" title={activeRootPath || undefined}>
            {activeRootPath ? shortenTail(activeRootPath) : '当前工作区信息不可用'}
          </p>
        )}
      </section>
    </aside>
  );
}
