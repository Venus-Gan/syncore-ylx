import type {Conversation} from '../api/types';

/**
 * 侧栏的纯视图逻辑：状态归类、筛选、排序、分组与搜索。
 * 组件只负责渲染，这里不依赖 React，方便单测直接覆盖。
 */

export const ALL_WORKSPACES = '__all__';

export type SidebarFilterId =
  | 'all'
  | 'active'
  | 'confirm'
  | 'question'
  | 'done'
  | 'failed'
  | 'cancelled';

/** 与后端状态一一对应：waiting_for_approval 按 pending_approval_kind 拆成待确认/待回答。 */
export type ConversationStatusKey =
  | 'pending'
  | 'running'
  | 'cancelling'
  | 'confirm'
  | 'question'
  | 'done'
  | 'failed'
  | 'interrupted'
  | 'cancelled'
  | 'idle';

export const SIDEBAR_FILTERS: ReadonlyArray<{id: SidebarFilterId; label: string}> = [
  {id: 'all', label: '全部'},
  {id: 'active', label: '进行中'},
  {id: 'confirm', label: '待确认'},
  {id: 'question', label: '待回答'},
  {id: 'done', label: '已完成'},
  {id: 'failed', label: '失败'},
  {id: 'cancelled', label: '已取消'},
];

export const SIDEBAR_GROUPS: ReadonlyArray<{id: SidebarGroupBy; label: string}> = [
  {id: 'time', label: '时间'},
  {id: 'workspace', label: '工作区'},
  {id: 'status', label: '状态'},
  {id: 'none', label: '不分组'},
];

export const SIDEBAR_SORTS: ReadonlyArray<{id: SidebarSortBy; label: string}> = [
  {id: 'recent', label: '最近更新'},
  {id: 'title', label: '标题'},
];

export type SidebarGroupBy = 'time' | 'workspace' | 'status' | 'none';
export type SidebarSortBy = 'recent' | 'title';

export const STATUS_LABELS: Record<ConversationStatusKey, string> = {
  pending: '待运行',
  running: '运行中',
  cancelling: '取消中',
  confirm: '待确认',
  question: '待回答',
  done: '已完成',
  failed: '失败',
  interrupted: '已中断',
  cancelled: '已取消',
  idle: '未运行',
};

const ALL_STATUS_KEYS: ReadonlyArray<ConversationStatusKey> = [
  'pending',
  'running',
  'cancelling',
  'confirm',
  'question',
  'done',
  'failed',
  'interrupted',
  'cancelled',
  'idle',
];

/** 状态分组与侧栏行圆点的展示顺序。 */
export const STATUS_ORDER: ReadonlyArray<ConversationStatusKey> = [
  'running',
  'pending',
  'cancelling',
  'confirm',
  'question',
  'done',
  'failed',
  'interrupted',
  'cancelled',
  'idle',
];

const FILTER_KEYS: Record<SidebarFilterId, ReadonlyArray<ConversationStatusKey>> = {
  all: ALL_STATUS_KEYS,
  active: ['pending', 'running', 'cancelling', 'confirm', 'question'],
  confirm: ['confirm'],
  question: ['question'],
  done: ['done'],
  failed: ['failed', 'interrupted'],
  cancelled: ['cancelled'],
};

export function conversationStatusKey(conversation: Conversation): ConversationStatusKey {
  const active = conversation.active_run_status;
  if (active === 'waiting_for_approval') {
    return conversation.pending_approval_kind === 'question' ? 'question' : 'confirm';
  }
  if (active === 'pending' || active === 'running' || active === 'cancelling') return active;
  const latest = conversation.latest_run_status;
  if (latest === 'succeeded') return 'done';
  if (latest === 'failed') return 'failed';
  if (latest === 'interrupted') return 'interrupted';
  if (latest === 'cancelled') return 'cancelled';
  return 'idle';
}

export function conversationStatusLabel(conversation: Conversation): string {
  return STATUS_LABELS[conversationStatusKey(conversation)];
}

export function matchesFilter(key: ConversationStatusKey, filter: SidebarFilterId): boolean {
  return FILTER_KEYS[filter].includes(key);
}

/** 各 chip 的数量基于当前工作区范围与搜索结果，不受所选 chip 影响。 */
export function countByFilter(conversations: Conversation[]): Record<SidebarFilterId, number> {
  const counts: Record<SidebarFilterId, number> = {
    all: conversations.length,
    active: 0,
    confirm: 0,
    question: 0,
    done: 0,
    failed: 0,
    cancelled: 0,
  };
  for (const conversation of conversations) {
    const key = conversationStatusKey(conversation);
    for (const filter of SIDEBAR_FILTERS) {
      if (filter.id !== 'all' && matchesFilter(key, filter.id)) counts[filter.id] += 1;
    }
  }
  return counts;
}

export function byUpdatedDesc(left: Conversation, right: Conversation): number {
  const leftTime = Date.parse(left.updated_at);
  const rightTime = Date.parse(right.updated_at);
  if (Number.isNaN(leftTime) || Number.isNaN(rightTime)) return 0;
  return rightTime - leftTime;
}

export function sortConversations(
  conversations: Conversation[],
  sortBy: SidebarSortBy,
): Conversation[] {
  const copy = [...conversations];
  if (sortBy === 'title') return copy.sort((left, right) => left.title.localeCompare(right.title, 'zh-CN'));
  return copy.sort(byUpdatedDesc);
}

export function conversationOwnerName(
  conversation: Conversation,
  workspaceNames: ReadonlyMap<string, string>,
  expertNames: ReadonlyMap<string, string>,
): string {
  if (conversation.expert_owner_id) {
    const expert = expertNames.get(conversation.expert_owner_id);
    return expert ? '专家 · ' + expert : '专家会话';
  }
  return conversation.workspace_id ? workspaceNames.get(conversation.workspace_id) ?? '' : '';
}

export function searchConversations(
  conversations: Conversation[],
  query: string,
  workspaceNames: ReadonlyMap<string, string>,
  expertNames: ReadonlyMap<string, string> = new Map(),
): Conversation[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return conversations;
  return conversations.filter(
    conversation =>
      conversation.title.toLowerCase().includes(needle)
      || conversationOwnerName(conversation, workspaceNames, expertNames).toLowerCase().includes(needle),
  );
}

export type TimeBucket = 'today' | 'yesterday' | 'earlier';

const TIME_BUCKET_TITLES: Record<TimeBucket, string> = {
  today: '今天',
  yesterday: '昨天',
  earlier: '更早',
};

const DAY_MS = 86_400_000;

export function timeBucket(updatedAt: string, now: Date): TimeBucket {
  const time = Date.parse(updatedAt);
  if (Number.isNaN(time)) return 'earlier';
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (time >= startOfToday) return 'today';
  if (time >= startOfToday - DAY_MS) return 'yesterday';
  return 'earlier';
}

export interface NavGroup {
  id: string;
  title: string;
  /** 仅按工作区分组时提供，用于渲染工作区组头与菜单。 */
  workspaceId?: string;
  /** Expert 直属会话按专家分组时提供，用于渲染只读专家组头。 */
  expertId?: string;
  unassigned?: boolean;
  conversations: Conversation[];
}

export const UNASSIGNED_TITLE = '未归属';

export interface GroupOptions {
  /**
   * 按工作区分组时，为没有会话的工作区也保留空组。
   * 只应在没有搜索与筛选时开启，否则搜索无结果会被空组淹没。
   */
  includeEmptyWorkspaces?: boolean;
}

export function groupConversations(
  conversations: Conversation[],
  groupBy: SidebarGroupBy,
  workspaceNames: ReadonlyMap<string, string>,
  now: Date,
  options: GroupOptions = {},
  expertNames: ReadonlyMap<string, string> = new Map(),
): NavGroup[] {
  const withEmptyWorkspaces = groupBy === 'workspace' && options.includeEmptyWorkspaces === true;
  if (conversations.length === 0 && !withEmptyWorkspaces) return [];
  if (groupBy === 'none') {
    return [{id: 'all', title: '全部会话', conversations}];
  }
  const buckets = new Map<string, NavGroup>();
  const push = (id: string, title: string, conversation: Conversation, extra?: Partial<NavGroup>) => {
    const existing = buckets.get(id);
    if (existing) existing.conversations.push(conversation);
    else buckets.set(id, {id, title, conversations: [conversation], ...extra});
  };
  for (const conversation of conversations) {
    if (groupBy === 'workspace') {
      if (conversation.expert_owner_id) {
        const expertName = expertNames.get(conversation.expert_owner_id);
        push(
          'expert:' + conversation.expert_owner_id,
          expertName ? '专家 · ' + expertName : '专家会话',
          conversation,
          {expertId: conversation.expert_owner_id},
        );
        continue;
      }
      const workspaceId = conversation.workspace_id;
      const name = workspaceId ? workspaceNames.get(workspaceId) : undefined;
      if (workspaceId && name) push(workspaceId, name, conversation, {workspaceId});
      else push('__unassigned__', UNASSIGNED_TITLE, conversation, {unassigned: true});
      continue;
    }
    if (groupBy === 'status') {
      const key = conversationStatusKey(conversation);
      push('status-' + key, STATUS_LABELS[key], conversation);
      continue;
    }
    const bucket = timeBucket(conversation.updated_at, now);
    push('time-' + bucket, TIME_BUCKET_TITLES[bucket], conversation);
  }
  if (withEmptyWorkspaces) {
    for (const [workspaceId, name] of workspaceNames) {
      if (!buckets.has(workspaceId)) {
        buckets.set(workspaceId, {id: workspaceId, title: name, workspaceId, conversations: []});
      }
    }
  }
  const groups = Array.from(buckets.values());
  if (groupBy === 'workspace') {
    return groups.sort((left, right) => {
      if (Boolean(left.expertId) !== Boolean(right.expertId)) return left.expertId ? 1 : -1;
      if (left.unassigned !== right.unassigned) return left.unassigned ? 1 : -1;
      return left.title.localeCompare(right.title, 'zh-CN');
    });
  }
  if (groupBy === 'status') {
    const rank = (group: NavGroup) => {
      const key = group.id.slice('status-'.length) as ConversationStatusKey;
      const index = STATUS_ORDER.indexOf(key);
      return index < 0 ? STATUS_ORDER.length : index;
    };
    return groups.sort((left, right) => rank(left) - rank(right));
  }
  const timeRank: Record<string, number> = {today: 0, yesterday: 1, earlier: 2};
  return groups.sort((left, right) => {
    const leftRank = timeRank[left.id.slice('time-'.length)] ?? 3;
    const rightRank = timeRank[right.id.slice('time-'.length)] ?? 3;
    return leftRank - rightRank;
  });
}
