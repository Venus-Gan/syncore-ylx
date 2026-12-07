import {
  ChevronRight,
  FolderPlus,
  Info,
  KeyRound,
  LoaderCircle,
  MoreHorizontal,
  Plus,
  Search,
  X,
} from 'lucide-react';
import {useMemo, useState} from 'react';
import type {Conversation, Profile, Workspace} from '../api/types';
import {Dialog} from '../components/Dialog';
import {ActionMenu, InlineNameEditor, type MenuItem} from '../features/workspace/menus';
import {ConversationRow} from '../features/conversation/ConversationRow';
import {WorkspaceGroup} from '../features/workspace/WorkspaceGroup';
import {
  CreateWorkspaceDialog,
  DeleteWorkspaceDialog,
  RenameWorkspaceDialog,
  WorkspacePathDialog,
} from '../features/workspace/WorkspaceDialogs';
import {
  ALL_WORKSPACES,
  SIDEBAR_FILTERS,
  SIDEBAR_GROUPS,
  SIDEBAR_SORTS,
  conversationStatusKey,
  countByFilter,
  groupConversations,
  matchesFilter,
  searchConversations,
  sortConversations,
  type SidebarFilterId,
  type SidebarGroupBy,
  type SidebarSortBy,
} from './sidebarView';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

const COLLAPSED_STORAGE_KEY = 'syncore-nav-collapsed-workspaces-v1';
const LEGACY_COLLAPSED_STORAGE_KEY = 'syncore-nav-collapsed-workspaces';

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
  /** null 表示跟随当前工作区；选中具体工作区时会同时切换当前工作区。 */
  const [scopeOverride, setScopeOverride] = useState<string | null>(null);
  const [filter, setFilter] = useState<SidebarFilterId>('all');
  /** null 表示按范围自动选择：全部工作区按工作区分组，单个工作区按时间分组。 */
  const [groupOverride, setGroupOverride] = useState<SidebarGroupBy | null>(null);
  const [sortBy, setSortBy] = useState<SidebarSortBy>('recent');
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

  const scope = scopeOverride ?? (currentWorkspaceId || ALL_WORKSPACES);
  const groupBy = groupOverride ?? (scope === ALL_WORKSPACES ? 'workspace' : 'time');
  const scopeWorkspace = workspaces.find(workspace => workspace.id === scope) ?? null;
  const scopeWorkspaceId = scopeWorkspace?.id ?? null;

  const workspaceNames = useMemo(
    () => new Map(workspaces.map(workspace => [workspace.id, workspace.name] as const)),
    [workspaces],
  );
  const scoped = useMemo(
    () =>
      scope === ALL_WORKSPACES
        ? [...conversations]
        : conversations.filter(conversation => conversation.workspace_id === scope),
    [conversations, scope],
  );
  const searched = useMemo(
    () => searchConversations(scoped, query, workspaceNames),
    [scoped, query, workspaceNames],
  );
  const counts = useMemo(() => countByFilter(searched), [searched]);
  const searchActive = query.trim().length > 0;
  const visible = useMemo(
    () =>
      sortConversations(
        searched.filter(conversation => matchesFilter(conversationStatusKey(conversation), filter)),
        sortBy,
      ),
    [searched, filter, sortBy],
  );
  const groups = useMemo(
    () =>
      groupConversations(visible, groupBy, workspaceNames, new Date(), {
        includeEmptyWorkspaces: !searchActive && filter === 'all',
      }),
    [visible, groupBy, workspaceNames, searchActive, filter],
  );

  const showWorkspaceLabel = scope === ALL_WORKSPACES && groupBy !== 'workspace';
  const createTargetId = scopeWorkspaceId ?? currentWorkspaceId;
  const summary = searchActive
    ? '找到 ' + searched.length + ' 条会话'
    : filter !== 'all'
      ? '筛选出 ' + visible.length + ' 条会话'
      : visible.length + ' 条会话';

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

  const onScopeChange = (value: string) => {
    if (value === ALL_WORKSPACES) {
      setScopeOverride(ALL_WORKSPACES);
      return;
    }
    setScopeOverride(null);
    void activate(value);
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

  const deleteBlockReason = (workspaceId: string) => {
    if (workspaces.length <= 1) return '唯一的工作区不能删除';
    if (workspaceId === currentWorkspaceId) return '当前工作区不能删除，请先切换到其他工作区';
    return '';
  };

  const workspaceMenuItems = (workspace: Workspace): MenuItem[] => {
    const reason = deleteBlockReason(workspace.id);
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

  const renderRow = (conversation: Conversation) => {
    if (renamingConversation === conversation.id) {
      return (
        <InlineNameEditor
          key={conversation.id}
          label={'重命名「' + conversation.title + '」'}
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
          active={conversation.id === activeConversationId}
          menuOpen={conversationMenu === conversation.id}
          workspaceLabel={showWorkspaceLabel ? workspaceNames.get(conversation.workspace_id) : undefined}
          onSelect={actions.selectConversation}
          onOpenMenu={conversationId =>
            setConversationMenu(previous => (previous === conversationId ? null : conversationId))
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
  };

  const activeWorkspace = workspaces.find(workspace => workspace.id === currentWorkspaceId) ?? null;
  const activeProfile = profiles.find(
    profile => profile.workspace_id === currentWorkspaceId && profile.kind === 'default',
  ) ?? null;
  const activeRootPath = activeWorkspace?.root_path ?? '';
  const agentHome = activeProfile?.agent_home ?? '';

  return (
    <aside className="navigation-panel" id={id} aria-label="工作区与会话">
      <div className="nav-actions">
        <div className="nav-workspace-row">
          <select
            id="nav-workspace-scope"
            className="nav-workspace-select"
            value={scope}
            aria-label="工作区范围"
            onChange={event => onScopeChange(event.target.value)}
          >
            <option value={ALL_WORKSPACES}>全部工作区</option>
            {workspaces.map(workspace => (
              <option key={workspace.id} value={workspace.id}>
                {workspace.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="icon-button"
            aria-label="新建工作区"
            title="新建工作区"
            onClick={() => setWorkspaceDialog({kind: 'create'})}
          >
            <FolderPlus size={15} aria-hidden="true" />
          </button>
          {scopeWorkspaceId && (
            <button
              type="button"
              className="icon-button"
              aria-label={'「' + scopeWorkspace?.name + '」更多操作'}
              aria-haspopup="menu"
              aria-expanded={workspaceMenu === scopeWorkspaceId}
              onClick={() =>
                setWorkspaceMenu(previous => (previous === scopeWorkspaceId ? null : scopeWorkspaceId))
              }
            >
              <MoreHorizontal size={15} aria-hidden="true" />
            </button>
          )}
        </div>
        {scopeWorkspace && workspaceMenu === scopeWorkspace.id && (
          <ActionMenu
            label={'「' + scopeWorkspace.name + '」操作'}
            items={workspaceMenuItems(scopeWorkspace)}
            onClose={() => setWorkspaceMenu(null)}
          />
        )}
        <button
          type="button"
          className="nav-primary"
          onClick={() => void create(createTargetId, 'top')}
          disabled={creating !== null || !createTargetId}
          aria-busy={creating === 'top'}
        >
          {creating === 'top' ? <LoaderCircle className="spin" size={16} /> : <Plus size={16} />}
          <span>新建对话</span>
        </button>
      </div>
      {(createError || activateError) && (
        <p className="nav-error" role="alert">{createError || activateError}</p>
      )}
      <div className="nav-search">
        <Search size={14} aria-hidden="true" />
        <input
          id="nav-workspace-search"
          type="search"
          value={query}
          placeholder="搜索会话或工作区"
          aria-label="搜索工作区或会话"
          autoComplete="off"
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Escape') setQuery('');
          }}
        />
      </div>
      <div className="nav-filter-chips" role="group" aria-label="按状态筛选">
        {SIDEBAR_FILTERS.map(item => (
          <button
            key={item.id}
            type="button"
            className={cx('nav-chip', filter === item.id && 'is-on')}
            aria-pressed={filter === item.id}
            onClick={() => setFilter(item.id)}
          >
            <span>{item.label}</span>
            <span className="nav-chip-count">{counts[item.id]}</span>
          </button>
        ))}
      </div>
      <div className="nav-view-tools">
        <label className="nav-view-pick">
          <span>分组</span>
          <select
            aria-label="分组方式"
            value={groupBy}
            onChange={event => setGroupOverride(event.target.value as SidebarGroupBy)}
          >
            {SIDEBAR_GROUPS.map(item => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        <label className="nav-view-pick">
          <span>排序</span>
          <select
            aria-label="排序方式"
            value={sortBy}
            onChange={event => setSortBy(event.target.value as SidebarSortBy)}
          >
            {SIDEBAR_SORTS.map(item => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="nav-search-summary" role="status">{summary}</p>

      <nav className="navigation-scroll" aria-label="会话列表">
        {groups.length === 0 ? (
          <div className="nav-empty">
            <p>
              {searchActive
                ? '没有匹配的工作区或会话'
                : filter !== 'all'
                  ? '没有符合筛选条件的会话'
                  : '这个工作区还没有会话'}
            </p>
            {searchActive ? (
              <button type="button" className="nav-empty-action" onClick={() => setQuery('')}>
                清除搜索
              </button>
            ) : filter !== 'all' ? (
              <button type="button" className="nav-empty-action" onClick={() => setFilter('all')}>
                清除筛选
              </button>
            ) : null}
          </div>
        ) : (
          groups.map(group => {
            const rows =
              group.conversations.length === 0
                ? [<p className="nav-group-empty" key="empty">这个工作区还没有会话</p>]
                : group.conversations.map(renderRow);
            const workspace = group.workspaceId
              ? workspaces.find(item => item.id === group.workspaceId) ?? null
              : null;
            if (group.workspaceId && workspace) {
              const menuOpen = workspaceMenu === group.workspaceId;
              return (
                <WorkspaceGroup
                  key={group.id}
                  group={{
                    id: group.workspaceId,
                    name: group.title,
                    rootPath: workspace.root_path,
                    conversations: group.conversations,
                    unassigned: false,
                  }}
                  expanded={searchActive || !collapsed.includes(group.id)}
                  isCurrent={group.workspaceId === currentWorkspaceId}
                  toggleDisabled={searchActive}
                  menuOpen={menuOpen}
                  menu={
                    menuOpen ? (
                      <ActionMenu
                        label={'「' + group.title + '」操作'}
                        items={workspaceMenuItems(workspace)}
                        onClose={() => setWorkspaceMenu(null)}
                      />
                    ) : undefined
                  }
                  onToggle={toggleGroup}
                  onActivate={workspaceId => void activate(workspaceId)}
                  onOpenMenu={workspaceId =>
                    setWorkspaceMenu(previous => (previous === workspaceId ? null : workspaceId))
                  }
                >
                  {rows}
                </WorkspaceGroup>
              );
            }
            return (
              <section
                className={cx('nav-group', group.unassigned && 'is-unassigned')}
                key={group.id}
                aria-label={group.title}
              >
                <div className="nav-group-title">
                  <span>{group.title}</span>
                  <span className="nav-group-count">{group.conversations.length}</span>
                </div>
                <div className="nav-group-body">{rows}</div>
              </section>
            );
          })
        )}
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
            conversations.filter(item => item.workspace_id === workspaceDialog.workspace.id).length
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
