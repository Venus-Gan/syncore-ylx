import {describe, expect, it} from 'vitest';
import type {Conversation} from '../api/types';
import {
  ALL_WORKSPACES,
  SIDEBAR_FILTERS,
  conversationOwnerName,
  conversationStatusKey,
  countByFilter,
  groupConversations,
  matchesFilter,
  searchConversations,
  sortConversations,
  timeBucket,
} from './sidebarView';

function conversation(overrides: Partial<Conversation> & Pick<Conversation, 'id' | 'title'>): Conversation {
  return {
    workspace_id: 'workspace-a',
    expert_owner_id: null,
    title_source: 'auto',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const names = new Map([
  ['workspace-a', '工作区 A'],
  ['workspace-b', '工作区 B'],
]);

const expertNames = new Map([['expert-a', '调研专家']]);

const now = new Date(2026, 0, 5, 12, 0);
const at = (day: number, hour: number) => new Date(2026, 0, day, hour, 0).toISOString();

describe('conversationStatusKey', () => {
  it('把 waiting_for_approval 按审批类型拆成待确认与待回答', () => {
    expect(conversationStatusKey(conversation({
      id: 'c1',
      title: '确认',
      active_run_status: 'waiting_for_approval',
      pending_approval_kind: 'approval',
    }))).toBe('confirm');
    expect(conversationStatusKey(conversation({
      id: 'c2',
      title: '提问',
      active_run_status: 'waiting_for_approval',
      pending_approval_kind: 'question',
    }))).toBe('question');
    expect(conversationStatusKey(conversation({
      id: 'c3',
      title: '缺省',
      active_run_status: 'waiting_for_approval',
    }))).toBe('confirm');
  });

  it('没有活动 Run 时回退到最近一次运行', () => {
    expect(conversationStatusKey(conversation({
      id: 'c4',
      title: '完成',
      active_run_status: null,
      latest_run_status: 'succeeded',
    }))).toBe('done');
    expect(conversationStatusKey(conversation({
      id: 'c5',
      title: '空',
      active_run_status: null,
      latest_run_status: null,
    }))).toBe('idle');
  });
});

describe('筛选与计数', () => {
  const list: Conversation[] = [
    conversation({id: 'run', title: '运行', active_run_status: 'running'}),
    conversation({id: 'confirm', title: '确认', active_run_status: 'waiting_for_approval', pending_approval_kind: 'approval'}),
    conversation({id: 'question', title: '提问', active_run_status: 'waiting_for_approval', pending_approval_kind: 'question'}),
    conversation({id: 'done', title: '完成', latest_run_status: 'succeeded'}),
    conversation({id: 'failed', title: '失败', latest_run_status: 'failed'}),
    conversation({id: 'interrupted', title: '中断', latest_run_status: 'interrupted'}),
    conversation({id: 'cancelled', title: '取消', latest_run_status: 'cancelled'}),
    conversation({id: 'idle', title: '空'}),
  ];

  it('七个 chip 都存在，且数量按当前列表统计', () => {
    expect(SIDEBAR_FILTERS.map(item => item.label)).toEqual([
      '全部', '进行中', '待确认', '待回答', '已完成', '失败', '已取消',
    ]);
    expect(countByFilter(list)).toEqual({
      all: 8,
      active: 3,
      confirm: 1,
      question: 1,
      done: 1,
      failed: 2,
      cancelled: 1,
    });
  });

  it('进行中包含排队、运行、取消中以及两种等待', () => {
    expect(matchesFilter('pending', 'active')).toBe(true);
    expect(matchesFilter('cancelling', 'active')).toBe(true);
    expect(matchesFilter('confirm', 'active')).toBe(true);
    expect(matchesFilter('question', 'active')).toBe(true);
    expect(matchesFilter('done', 'active')).toBe(false);
    expect(matchesFilter('idle', 'all')).toBe(true);
  });
});

describe('排序与搜索', () => {
  const older = conversation({id: 'older', title: 'Beta', updated_at: '2026-01-01T00:00:00Z'});
  const newer = conversation({id: 'newer', title: 'Alpha', updated_at: '2026-01-03T00:00:00Z'});

  it('默认按最近更新倒序，可切换为标题排序', () => {
    expect(sortConversations([older, newer], 'recent').map(item => item.id)).toEqual(['newer', 'older']);
    expect(sortConversations([newer, older], 'title').map(item => item.id)).toEqual(['newer', 'older']);
    expect(sortConversations([older, newer], 'title').map(item => item.id)).toEqual(['newer', 'older']);
  });

  it('搜索同时命中标题、工作区名与 Expert 名', () => {
    const inB = conversation({id: 'b', title: '无关标题', workspace_id: 'workspace-b'});
    const direct = conversation({
      id: 'direct',
      title: '直属会话',
      workspace_id: null,
      expert_owner_id: 'expert-a',
    });
    const list = [older, inB, direct];
    expect(searchConversations(list, 'beta', names).map(item => item.id)).toEqual(['older']);
    expect(searchConversations(list, '工作区 B', names).map(item => item.id)).toEqual(['b']);
    expect(searchConversations(list, '调研专家', names, expertNames).map(item => item.id)).toEqual(['direct']);
    expect(searchConversations(list, '  ', names)).toHaveLength(3);
  });
});

describe('分组', () => {
  const today = conversation({id: 'today', title: '今天', updated_at: at(5, 9)});
  const yesterday = conversation({id: 'yesterday', title: '昨天', updated_at: at(4, 9)});
  const earlier = conversation({id: 'earlier', title: '更早', updated_at: at(2, 9)});
  const inB = conversation({id: 'b', title: 'B', workspace_id: 'workspace-b', updated_at: at(5, 10)});
  const orphan = conversation({id: 'orphan', title: '孤儿', workspace_id: 'gone', updated_at: at(5, 8)});

  it('时间分桶按本地自然日计算', () => {
    expect(timeBucket(at(5, 9), now)).toBe('today');
    expect(timeBucket(at(4, 23), now)).toBe('yesterday');
    expect(timeBucket(at(2, 9), now)).toBe('earlier');
    expect(timeBucket('bad', now)).toBe('earlier');
  });

  it('按时间分组保持 今天/昨天/更早 顺序', () => {
    const groups = groupConversations([earlier, today, yesterday], 'time', names, now);
    expect(groups.map(group => group.title)).toEqual(['今天', '昨天', '更早']);
  });

  it('按工作区分组时未归属排最后', () => {
    const groups = groupConversations([orphan, inB, today], 'workspace', names, now);
    expect(groups.map(group => group.title)).toEqual(['工作区 A', '工作区 B', '未归属']);
    expect(groups[2].unassigned).toBe(true);
    expect(groups[0].workspaceId).toBe('workspace-a');
  });

  it('Expert 直属会话按专家单独成组且显示专家名', () => {
    const direct = conversation({
      id: 'expert-direct',
      title: '专家直属',
      workspace_id: null,
      expert_owner_id: 'expert-a',
    });
    const groups = groupConversations([direct, today], 'workspace', names, now, {}, expertNames);
    expect(groups.map(group => group.title)).toEqual(['工作区 A', '专家 · 调研专家']);
    expect(groups[1].expertId).toBe('expert-a');
    expect(groups[1].unassigned).toBeUndefined();
    expect(conversationOwnerName(direct, names, expertNames)).toBe('专家 · 调研专家');
  });

  it('按状态分组时等待审批排在终态之前', () => {
    const done = conversation({id: 'done', title: '完成', latest_run_status: 'succeeded'});
    const asking = conversation({id: 'asking', title: '提问', active_run_status: 'waiting_for_approval', pending_approval_kind: 'question'});
    const groups = groupConversations([done, asking], 'status', names, now);
    expect(groups.map(group => group.title)).toEqual(['待回答', '已完成']);
  });

  it('按工作区分组时可选保留没有会话的工作区空组', () => {
    const groups = groupConversations([today], 'workspace', names, now, {includeEmptyWorkspaces: true});
    expect(groups.map(group => group.title)).toEqual(['工作区 A', '工作区 B']);
    expect(groups[1].conversations).toEqual([]);
    expect(groups[1].workspaceId).toBe('workspace-b');
    expect(groupConversations([], 'workspace', names, now, {includeEmptyWorkspaces: true})).toHaveLength(2);
    expect(groupConversations([], 'workspace', names, now)).toEqual([]);
  });

  it('不分组时只有一组，空列表不产生分组', () => {
    expect(groupConversations([today, inB], 'none', names, now)).toHaveLength(1);
    expect(groupConversations([], 'time', names, now)).toEqual([]);
  });

  it('全部工作区常量不与真实工作区 ID 冲突的语义由调用方保证', () => {
    expect(ALL_WORKSPACES).toBe('__all__');
  });
});
