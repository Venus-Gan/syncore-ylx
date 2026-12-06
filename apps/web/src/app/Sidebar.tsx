import {
  ChevronRight,
  FolderPlus,
  Info,
  KeyRound,
  LoaderCircle,
  Plus,
  Search,
  X,
} from 'lucide-react';
import {useMemo, useState} from 'react';
import type {Conversation, Profile, Workspace} from '../api/types';
import {Dialog} from '../components/Dialog';
import {ActionMenu, InlineNameEditor, type MenuItem} from '../features/workspace/menus';
import {ConversationRow} from '../features/conversation/ConversationRow';
import {
  byUpdatedDesc,
  WorkspaceGroup,
  type WorkspaceGroupModel,
} from '../features/workspace/WorkspaceGroup';
import {
  CreateWorkspaceDialog,
  DeleteWorkspaceDialog,
  RenameWorkspaceDialog,
  WorkspacePathDialog,
} from '../features/workspace/WorkspaceDialogs';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const COLLAPSED_STORAGE_KEY = 'syncore-nav-collapsed-workspaces-v1';
const LEGACY_COLLAPSED_STORAGE_KEY = 'syncore-nav-collapsed-workspaces';
const UNASSIGNED_GROUP_ID = '__unassigned__';

/** 旧键或损坏数据只丢弃非法项，不让导航因 localStorage 崩溃。 */
function parseCollapsed(raw: string | null): string[] | null {
  if (raw === null) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return Array.from(new Set(
      parsed.filter((item): item is string => typeof item === 'string' && item.length > 0),
    )).slice(0, 200);
  } catch {
    return [];
  }
}

function loadCollapsed(): string[] {
  try {
    const current = parseCollapsed(localStorage.getItem(COLLAPSED_STORAGE_KEY));
    if (current !== null) return current;
    const legacy = parseCollapsed(localStorage.getItem(LEGACY_COLLAPSED_STORAGE_KEY));
    if (legacy !== null) {
      saveCollapsed(legacy);
      return legacy;
    }
  } catch {
    // 隐私模式等场景下 localStorage 不可读，使用全展开的安全默认值
  }
  return [];
}

function saveCollapsed(ids: string[]) {
  try {
    localStorage.setItem(COLLAPSED_STORAGE_KEY, JSON.stringify(ids));
  } catch {
    // 本地存储不可用时只保留本次会话内的折叠状态
  }
}

function lower(value: string) {
  return value.toLocaleLowerCase('zh-CN');
}

function shortenTail(value: string, max = 30) {
  return value.length <= max ? value : '…' + value.slice(-(max - 1));
}

export interface SidebarActions {
  selectConversation: (conversationId: string) => void;
  createConversation: (workspaceId: string) => Promise<void>;
  renameConversation: (conversationId: string, title: string) => Promise<void>;
  deleteConversation: (conversationId: string) => Promise<void>;
  createWorkspace: (rootPath: string, name: string | undefined) => Promise<void>;
  renameWorkspace: (workspaceId: string, name: string) => Promise<void>;
  activateWorkspace: (workspaceId: string) => Promise<void>;
  deleteWorkspace: (workspaceId: string, deleteAgentHome: boolean) => Promise<void>;
  revealWorkspace: (workspaceId: string) => Promise<void>;
}

interface SidebarProps {
  id?: string;
  workspaces: readonly Workspace[];
  conversations: readonly Conversation[];
  profiles: readonly Profile[];
  activeConversationId: string;
  currentWorkspaceId: string;
  currentModel?: string;
  onOpenProviderSettings: () => void;
  actions: SidebarActions;
}

type WorkspaceDialogState =
  | {kind: 'create'}
  | {kind: 'rename'; workspace: Workspace}
  | {kind: 'delete'; workspace: Workspace}
  | {kind: 'path'; workspace: Workspace; error?: string};

interface PendingDelete {
  conversation: Conversation;
}

export function Sidebar({
  id,
  workspaces,
  conversations,
  profiles,
  activeConversationId,
  currentWorkspaceId,
  currentModel,
  onOpenProviderSettings,
  actions,
}: SidebarProps) {
  const [collapsed, setCollapsed] = useState<string[]>(loadCollapsed);
  const [query, setQuery] = useState('');
  const [creating, setCreating] = useState<string | null>(null);
  const [createError, setCreateError] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [workspaceMenu, setWorkspaceMenu] = useState<string | null>(null);
  const [conversationMenu, setConversationMenu] = useState<string | null>(null);
  const [renamingConversation, setRenamingConversation] = useState<string | null>(null);
  const [renameBusy, setRenameBusy] = useState(false);
  const [workspaceDialog, setWorkspaceDialog] = useState<WorkspaceDialogState | null>(null);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(null);
  const [activateError, setActivateError] = useState('');

  const groups = useMemo<WorkspaceGroupModel[]>(() => {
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
    const result = workspaces.map<WorkspaceGroupModel>(workspace => ({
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
    const needle = lower(query.trim());
    if (!needle) return result;
    return result.flatMap<WorkspaceGroupModel>(group => {
      const workspaceMatches = lower(group.name).includes(needle)
        || Boolean(group.rootPath && lower(group.rootPath).includes(needle));
      const matchedConversations = group.conversations.filter(
        conversation => workspaceMatches || lower(conversation.title).includes(needle),
      );
      if (!workspaceMatches && matchedConversations.length === 0) return [];
      return [{...group, conversations: workspaceMatches ? group.conversations : matchedConversations}];
    });
  }, [workspaces, conversations, query]);

  const searchActive = query.trim().length > 0;
  const matchCount = groups.reduce((total, group) => total + group.conversations.length, 0);

  const activeWorkspace = workspaces.find(workspace => workspace.id === currentWorkspaceId) ?? null;
  const activeProfile = profiles.find(
    profile => profile.workspace_id === currentWorkspaceId && profile.kind === 'default',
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
      await actions.createConversation(workspaceId);
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '新建对话失败');
    } finally {
      setCreating(null);
    }
  };

  const activate = async (workspaceId: string) => {
    if (workspaceId === currentWorkspaceId) return;
    setActivateError('');
    try {
      await actions.activateWorkspace(workspaceId);
    } catch (cause) {
      setActivateError(cause instanceof Error ? cause.message : '切换工作区失败');
    }
  };

  const renameConversation = async (conversationId: string, title: string) => {
    setRenameBusy(true);
    try {
      await actions.renameConversation(conversationId, title);
      setRenamingConversation(null);
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '重命名失败');
      setRenamingConversation(null);
    } finally {
      setRenameBusy(false);
    }
  };

  const confirmDeleteConversation = async () => {
    if (!pendingDelete) return;
    await actions.deleteConversation(pendingDelete.conversation.id);
    setPendingDelete(null);
  };

  const revealWorkspace = async (workspace: Workspace) => {
    setWorkspaceMenu(null);
    try {
      await actions.revealWorkspace(workspace.id);
    } catch (cause) {
      setWorkspaceDialog({
        kind: 'path',
        workspace,
        error: cause instanceof Error ? cause.message : '无法打开系统文件管理器',
      });
    }
  };

  const deleteBlockReason = (group: WorkspaceGroupModel) => {
    if (workspaces.length <= 1) return '唯一的工作区不能删除';
    if (group.id === currentWorkspaceId) return '当前工作区不能删除，请先切换到其他工作区';
    return '';
  };

  const workspaceMenuItems = (group: WorkspaceGroupModel): MenuItem[] => {
    const workspace = workspaces.find(item => item.id === group.id);
    if (!workspace) return [];
    const reason = deleteBlockReason(group);
    return [
      {
        id: 'rename',
        label: '重命名工作区',
        onSelect: () => setWorkspaceDialog({kind: 'rename', workspace}),
      },
      {
        id: 'reveal',
        label: '打开目录',
        onSelect: () => void revealWorkspace(workspace),
      },
      {
        id: 'path',
        label: '查看目录路径',
        onSelect: () => setWorkspaceDialog({kind: 'path', workspace}),
      },
      {
        id: 'delete',
        label: '删除工作区…',
        danger: true,
        disabled: Boolean(reason),
        reason: reason || undefined,
        onSelect: () => setWorkspaceDialog({kind: 'delete', workspace}),
      },
    ];
  };

  const conversationMenuItems = (conversation: Conversation): MenuItem[] => [
    {
      id: 'rename',
      label: '重命名',
      onSelect: () => setRenamingConversation(conversation.id),
    },
    {
      id: 'delete',
      label: '删除会话…',
      danger: true,
      onSelect: () => setPendingDelete({conversation}),
    },
  ];

  return (
    <aside className="navigation-panel" id={id} aria-label="工作区与会话">
      <div className="nav-actions">
        <button
          type="button"
          className="nav-primary"
          onClick={() => void create(currentWorkspaceId, 'top')}
          disabled={creating !== null || !currentWorkspaceId}
          aria-busy={creating === 'top'}
        >
          {creating === 'top' ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />}
          <span>新建对话</span>
        </button>
        <button
          type="button"
          className="nav-secondary"
          onClick={() => setWorkspaceDialog({kind: 'create'})}
        >
          <FolderPlus size={15} aria-hidden="true" />
          <span>新建工作区</span>
        </button>
      </div>
      {(createError || activateError) && (
        <p className="nav-error" role="alert">{createError || activateError}</p>
      )}

      <div className="nav-search" role="search">
        <Search size={15} aria-hidden="true" />
        <label className="sr-only" htmlFor="nav-workspace-search">搜索工作区或会话</label>
        <input
          id="nav-workspace-search"
          type="search"
          value={query}
          placeholder="搜索工作区或会话"
          autoComplete="off"
          spellCheck={false}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Escape') setQuery('');
          }}
        />
        {searchActive && (
          <button
            type="button"
            className="nav-search-clear"
            aria-label="清除搜索"
            onClick={() => setQuery('')}
          >
            <X size={14} aria-hidden="true" />
          </button>
        )}
      </div>
      {searchActive && (
        <p className="nav-search-summary" role="status" aria-live="polite">
          {matchCount > 0 ? '找到 ' + matchCount + ' 条会话' : '没有匹配结果'}
        </p>
      )}

      <nav className="navigation-scroll" aria-label="工作区分组">
        {groups.length === 0 ? (
          searchActive ? (
            <div className="nav-search-empty">
              <p>没有匹配的工作区或会话</p>
              <button type="button" onClick={() => setQuery('')}>清除搜索</button>
            </div>
          ) : (
            <p className="workspace-empty-note">还没有工作区，请先新建工作区。</p>
          )
        ) : groups.map(group => {
          const holdsActive = group.conversations.some(item => item.id === activeConversationId);
          const isCurrent = !group.unassigned && group.id === currentWorkspaceId;
          const expanded = searchActive || holdsActive || isCurrent || !collapsed.includes(group.id);
          return (
            <WorkspaceGroup
              key={group.id}
              group={group}
              expanded={expanded}
              isCurrent={isCurrent}
              toggleDisabled={searchActive}
              menuOpen={workspaceMenu === group.id}
              menu={
                workspaceMenu === group.id ? (
                  <ActionMenu
                    label={'「' + group.name + '」操作'}
                    items={workspaceMenuItems(group)}
                    onClose={() => setWorkspaceMenu(null)}
                  />
                ) : undefined
              }
              onToggle={toggleGroup}
              onActivate={workspaceId => void activate(workspaceId)}
              onOpenMenu={workspaceId => setWorkspaceMenu(previous => (previous === workspaceId ? null : workspaceId))}
            >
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
                    if (renamingConversation === conversation.id) {
                      return (
                        <InlineNameEditor
                          key={conversation.id}
                          label="会话标题"
                          initialValue={conversation.title}
                          busy={renameBusy}
                          onSubmit={title => void renameConversation(conversation.id, title)}
                          onCancel={() => setRenamingConversation(null)}
                        />
                      );
                    }
                    return (
                      <div className="conversation-row-wrap" key={conversation.id}>
                        <ConversationRow
                          conversation={conversation}
                          active={active}
                          menuOpen={conversationMenu === conversation.id}
                          onSelect={actions.selectConversation}
                          onOpenMenu={conversationId =>
                            setConversationMenu(previous =>
                              previous === conversationId ? null : conversationId,
                            )
                          }
                        />
                        {conversationMenu === conversation.id && (
                          <ActionMenu
                            label={'「' + conversation.title + '」操作'}
                            items={conversationMenuItems(conversation)}
                            onClose={() => setConversationMenu(null)}
                          />
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </WorkspaceGroup>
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
              <dt>模型</dt>
              <dd>{currentModel || activeProfile?.model || '未选择模型'}</dd>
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
        <button type="button" className="nav-provider-entry" onClick={onOpenProviderSettings}>
          <KeyRound size={14} aria-hidden="true" />
          <span>模型与密钥</span>
        </button>
      </section>

      {workspaceDialog?.kind === 'create' && (
        <CreateWorkspaceDialog
          onClose={() => setWorkspaceDialog(null)}
          onCreate={actions.createWorkspace}
        />
      )}
      {workspaceDialog?.kind === 'rename' && (
        <RenameWorkspaceDialog
          workspace={workspaceDialog.workspace}
          onClose={() => setWorkspaceDialog(null)}
          onRename={name => actions.renameWorkspace(workspaceDialog.workspace.id, name)}
        />
      )}
      {workspaceDialog?.kind === 'path' && (
        <WorkspacePathDialog
          workspace={workspaceDialog.workspace}
          initialError={workspaceDialog.error}
          onClose={() => setWorkspaceDialog(null)}
          onReveal={() => actions.revealWorkspace(workspaceDialog.workspace.id)}
        />
      )}
      {workspaceDialog?.kind === 'delete' && (
        <DeleteWorkspaceDialog
          workspace={workspaceDialog.workspace}
          conversationCount={
            groups.find(group => group.id === workspaceDialog.workspace.id)?.conversations.length ?? 0
          }
          onClose={() => setWorkspaceDialog(null)}
          onDelete={deleteAgentHome =>
            actions.deleteWorkspace(workspaceDialog.workspace.id, deleteAgentHome)
          }
        />
      )}
      {pendingDelete && (
        <ConversationDeleteDialog
          conversation={pendingDelete.conversation}
          onClose={() => setPendingDelete(null)}
          onConfirm={confirmDeleteConversation}
        />
      )}
    </aside>
  );
}

interface ConversationDeleteDialogProps {
  conversation: Conversation;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}

function ConversationDeleteDialog({conversation, onClose, onConfirm}: ConversationDeleteDialogProps) {
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState('');
  const submit = async () => {
    setBusy(true);
    setLocalError('');
    try {
      await onConfirm();
    } catch (cause) {
      setLocalError(cause instanceof Error ? cause.message : '删除会话失败');
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="删除会话"
      busy={busy}
      error={localError}
      onClose={onClose}
      footer={
        <button type="button" className="dialog-button is-danger" onClick={() => void submit()} disabled={busy} aria-busy={busy}>
          {busy ? '删除中…' : '删除会话'}
        </button>
      }
    >
      <ul className="dialog-list">
        <li>「{conversation.title}」的消息与运行记录将被删除，不可恢复。</li>
        <li>已生成的文件仍保留在 Agent Home 目录中。</li>
      </ul>
    </Dialog>
  );
}