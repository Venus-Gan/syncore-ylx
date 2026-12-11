import {
  Archive as ArchiveIcon,
  ChevronLeft,
  ChevronRight,
  FolderPlus,
  Info,
  KeyRound,
  LoaderCircle,
  MoreHorizontal,
  Plus,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import {useMemo, useState} from 'react';
import type {Archive as ArchiveSnapshot, Conversation, Expert, Workspace} from '../api/types';
import {Dialog} from '../components/Dialog';
import {ActionMenu, InlineNameEditor, type MenuItem} from '../features/workspace/menus';
import {ConversationRow} from '../features/conversation/ConversationRow';
import {WorkspaceGroup} from '../features/workspace/WorkspaceGroup';
import {
  DeleteWorkspaceDialog,
  RenameWorkspaceDialog,
  WorkspacePathDialog,
} from '../features/workspace/WorkspaceDialogs';
import {
  ALL_WORKSPACES,
  SIDEBAR_FILTERS,
  SIDEBAR_GROUPS,
  SIDEBAR_SORTS,
  conversationOwnerName,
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
  archiveConversation: (conversationId: string) => Promise<void>;
  unarchiveConversation: (conversationId: string) => Promise<void>;
  loadArchive: () => Promise<ArchiveSnapshot>;
  createWorkspaceFromPicker: () => Promise<void>;
  renameWorkspace: (workspaceId: string, name: string) => Promise<void>;
  activateWorkspace: (workspaceId: string) => Promise<void>;
  archiveWorkspace: (workspaceId: string) => Promise<void>;
  unarchiveWorkspace: (workspaceId: string) => Promise<void>;
  deleteWorkspace: (workspaceId: string) => Promise<void>;
  revealWorkspace: (workspaceId: string) => Promise<void>;
}

interface SidebarProps {
  id?: string;
  workspaces: readonly Workspace[];
  experts: readonly Expert[];
  conversations: readonly Conversation[];
  activeConversationId: string;
  currentWorkspaceId: string;
  currentModel?: string;
  onOpenProviderSettings: () => void;
  onOpenRuntimeSettings: () => void;
  actions: SidebarActions;
  embedded?: boolean;
}

type WorkspaceDialogState =
  | {kind: 'rename'; workspace: Workspace}
  | {kind: 'delete'; workspace: Workspace}
  | {kind: 'path'; workspace: Workspace; error?: string};

interface PendingDelete {
  conversation: Conversation;
}

export function Sidebar({
  id,
  workspaces,
  experts,
  conversations,
  activeConversationId,
  currentWorkspaceId,
  currentModel,
  onOpenProviderSettings,
  onOpenRuntimeSettings,
  actions,
  embedded = false,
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
  const [workspacePicking, setWorkspacePicking] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(null);
  const [activateError, setActivateError] = useState('');
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveData, setArchiveData] = useState<ArchiveSnapshot | null>(null);
  const [archiveLoading, setArchiveLoading] = useState(false);
  const [archiveError, setArchiveError] = useState('');
  const [archiveBusy, setArchiveBusy] = useState<string | null>(null);

  const scope = scopeOverride ?? (currentWorkspaceId || ALL_WORKSPACES);
  const groupBy = groupOverride ?? (scope === ALL_WORKSPACES ? 'workspace' : 'time');
  const scopeWorkspace = workspaces.find(workspace => workspace.id === scope) ?? null;
  const scopeWorkspaceId = scopeWorkspace?.id ?? null;

  const workspaceNames = useMemo(
    () => new Map(workspaces.map(workspace => [workspace.id, workspace.name] as const)),
    [workspaces],
  );
  const expertNames = useMemo(
    () => new Map(experts.map(expert => [expert.id, expert.name] as const)),
    [experts],
  );
  const scoped = useMemo(
    () =>
      scope === ALL_WORKSPACES
        ? [...conversations]
        // Expert 直属会话没有 Workspace 归属；迁移期始终保留入口，不因当前工作区范围而消失。
        : conversations.filter(
          conversation => conversation.workspace_id === scope || Boolean(conversation.expert_owner_id),
        ),
    [conversations, scope],
  );
  const searched = useMemo(
    () => searchConversations(scoped, query, workspaceNames, expertNames),
    [scoped, query, workspaceNames, expertNames],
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
      groupConversations(
        visible,
        groupBy,
        workspaceNames,
        new Date(),
        {includeEmptyWorkspaces: !searchActive && filter === 'all'},
        expertNames,
      ),
    [visible, groupBy, workspaceNames, searchActive, filter, expertNames],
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
    await loadArchive();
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

  const createWorkspaceFromPicker = async () => {
    if (workspacePicking) return;
    setWorkspacePicking(true);
    setCreateError('');
    try {
      await actions.createWorkspaceFromPicker();
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '创建工作区失败');
    } finally {
      setWorkspacePicking(false);
    }
  };


  const loadArchive = async () => {
    setArchiveLoading(true);
    setArchiveError('');
    try {
      setArchiveData(await actions.loadArchive());
    } catch (cause) {
      setArchiveError(cause instanceof Error ? cause.message : '无法读取归档');
    } finally {
      setArchiveLoading(false);
    }
  };

  const openArchive = () => {
    setArchiveOpen(true);
    setWorkspaceMenu(null);
    setConversationMenu(null);
    void loadArchive();
  };

  const archiveWorkspace = async (workspace: Workspace) => {
    setWorkspaceMenu(null);
    setArchiveBusy('workspace:' + workspace.id);
    setCreateError('');
    try {
      await actions.archiveWorkspace(workspace.id);
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '归档工作区失败');
    } finally {
      setArchiveBusy(null);
    }
  };

  const archiveConversation = async (conversation: Conversation) => {
    setConversationMenu(null);
    setArchiveBusy('conversation:' + conversation.id);
    setCreateError('');
    try {
      await actions.archiveConversation(conversation.id);
    } catch (cause) {
      setCreateError(cause instanceof Error ? cause.message : '归档会话失败');
    } finally {
      setArchiveBusy(null);
    }
  };

  const restoreWorkspace = async (workspace: Workspace) => {
    setArchiveBusy('workspace:' + workspace.id);
    setArchiveError('');
    try {
      await actions.unarchiveWorkspace(workspace.id);
      await loadArchive();
    } catch (cause) {
      setArchiveError(cause instanceof Error ? cause.message : '恢复工作区失败');
    } finally {
      setArchiveBusy(null);
    }
  };

  const restoreConversation = async (conversation: Conversation) => {
    setArchiveBusy('conversation:' + conversation.id);
    setArchiveError('');
    try {
      await actions.unarchiveConversation(conversation.id);
      await loadArchive();
    } catch (cause) {
      setArchiveError(cause instanceof Error ? cause.message : '恢复会话失败');
    } finally {
      setArchiveBusy(null);
    }
  };

  const archiveBlockReason = () =>
    workspaces.length <= 1 ? '至少保留一个活跃工作区' : '';

  const workspaceMenuItems = (workspace: Workspace): MenuItem[] => {
    const reason = archiveBlockReason();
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
        id: 'archive',
        label: '归档工作区',
        disabled: Boolean(reason),
        reason: reason || undefined,
        onSelect: () => void archiveWorkspace(workspace),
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
      id: 'archive',
      label: '归档会话',
      onSelect: () => void archiveConversation(conversation),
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
          workspaceLabel={
            conversation.expert_owner_id || showWorkspaceLabel
              ? conversationOwnerName(conversation, workspaceNames, expertNames) || undefined
              : undefined
          }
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
  const activeRootPath = activeWorkspace?.root_path ?? '';

  if (archiveOpen) {
    const archivedWorkspaces = archiveData?.workspaces ?? [];
    const archivedConversations = archiveData?.conversations ?? [];
    const empty = !archiveLoading && archivedWorkspaces.length === 0 && archivedConversations.length === 0;
    return (
      <aside className="navigation-panel" id={id} aria-label="工作区与会话">
        <div className="nav-archive-head">
          <button
            type="button"
            className="icon-button"
            aria-label="返回会话列表"
            title="返回会话列表"
            onClick={() => setArchiveOpen(false)}
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
          <strong>已归档</strong>
          <button
            type="button"
            className="nav-archive-refresh"
            onClick={() => void loadArchive()}
            disabled={archiveLoading}
          >
            刷新
          </button>
        </div>
        {archiveError && <p className="nav-error" role="alert">{archiveError}</p>}
        <nav className="navigation-scroll nav-archive-scroll" aria-label="已归档内容">
          {archiveLoading && archivedWorkspaces.length === 0 && archivedConversations.length === 0 ? (
            <p className="model-empty">正在读取…</p>
          ) : empty ? (
            <div className="nav-empty"><p>还没有归档内容</p></div>
          ) : (
            <>
              <section className="nav-archive-section" aria-label="已归档工作区">
                <div className="nav-archive-section-head">
                  <span>工作区</span>
                  <span>{archivedWorkspaces.length}</span>
                </div>
                {archivedWorkspaces.map(workspace => (
                  <div className="nav-archive-row" key={workspace.id}>
                    <div className="nav-archive-copy">
                      <strong>{workspace.name}</strong>
                      <small>{workspace.root_path}</small>
                    </div>
                    <div className="nav-archive-actions">
                      <button
                        type="button"
                        onClick={() => void restoreWorkspace(workspace)}
                        disabled={archiveBusy === 'workspace:' + workspace.id}
                      >
                        恢复
                      </button>
                      <button
                        type="button"
                        className="is-danger"
                        onClick={() => setWorkspaceDialog({kind: 'delete', workspace})}
                        disabled={archiveBusy === 'workspace:' + workspace.id}
                      >
                        永久删除
                      </button>
                    </div>
                  </div>
                ))}
              </section>
              <section className="nav-archive-section" aria-label="已归档会话">
                <div className="nav-archive-section-head">
                  <span>会话</span>
                  <span>{archivedConversations.length}</span>
                </div>
                {archivedConversations.map(conversation => (
                  <div className="nav-archive-row" key={conversation.id}>
                    <div className="nav-archive-copy">
                      <strong>{conversation.title}</strong>
                      <small>{conversationOwnerName(conversation, workspaceNames, expertNames) || '未知工作区'}</small>
                    </div>
                    <div className="nav-archive-actions">
                      <button
                        type="button"
                        onClick={() => void restoreConversation(conversation)}
                        disabled={archiveBusy === 'conversation:' + conversation.id}
                      >
                        恢复
                      </button>
                      <button
                        type="button"
                        className="is-danger"
                        onClick={() => setPendingDelete({conversation})}
                        disabled={archiveBusy === 'conversation:' + conversation.id}
                      >
                        永久删除
                      </button>
                    </div>
                  </div>
                ))}
              </section>
            </>
          )}
        </nav>
        {workspaceDialog?.kind === 'delete' && (
          <DeleteWorkspaceDialog
            workspace={workspaceDialog.workspace}
            onClose={() => setWorkspaceDialog(null)}
            onDelete={async () => {
              await actions.deleteWorkspace(workspaceDialog.workspace.id);
              await loadArchive();
            }}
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
            onClick={() => void createWorkspaceFromPicker()}
            disabled={workspacePicking}
            aria-busy={workspacePicking}
          >
            {workspacePicking
              ? <LoaderCircle className="spin" size={15} aria-hidden="true" />
              : <FolderPlus size={15} aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="已归档"
            title="已归档"
            onClick={openArchive}
          >
            <ArchiveIcon size={15} aria-hidden="true" />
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
        {!embedded && (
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
        )}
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
                className={cx('nav-group', group.unassigned && 'is-unassigned', group.expertId && 'is-expert')}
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
              <dd>{currentModel || '未选择模型'}</dd>
            </div>
          </dl>
        ) : (
          <p className="nav-settings-summary" title={activeRootPath || undefined}>
            {activeRootPath ? shortenTail(activeRootPath) : '当前工作区信息不可用'}
          </p>
        )}
        <button type="button" className="nav-provider-entry" onClick={onOpenRuntimeSettings}>
          <SlidersHorizontal size={14} aria-hidden="true" />
          <span>Workspace 运行配置</span>
        </button>
        <button type="button" className="nav-provider-entry" onClick={onOpenProviderSettings}>
          <KeyRound size={14} aria-hidden="true" />
          <span>模型与密钥</span>
        </button>
      </section>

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
          onClose={() => setWorkspaceDialog(null)}
          onDelete={() => actions.deleteWorkspace(workspaceDialog.workspace.id)}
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
      title="永久删除会话"
      busy={busy}
      error={localError}
      onClose={onClose}
      footer={
        <button type="button" className="dialog-button is-danger" onClick={() => void submit()} disabled={busy} aria-busy={busy}>
          {busy ? '删除中…' : '永久删除'}
        </button>
      }
    >
      <ul className="dialog-list">
        <li>「{conversation.title}」的消息与运行记录将被永久删除，不可恢复。</li>
        <li>已生成的文件不会被删除。</li>
      </ul>
    </Dialog>
  );
}
