import {ChevronDown, RefreshCw, UserPlus, Users} from 'lucide-react';
import {useEffect, useMemo, useState} from 'react';
import {workbenchApi} from '../../api/client';
import type {Conversation, WorkspaceExpert} from '../../api/types';

interface ConversationCompositionProps {
  conversation: Conversation;
  busy: boolean;
  onAttach: (workspaceExpertId: string) => Promise<void>;
  onDetach: (workspaceExpertId: string) => Promise<void>;
  onChangePrimary: (workspaceExpertId: string | null) => Promise<void>;
}

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

export function ConversationComposition({
  conversation,
  busy,
  onAttach,
  onDetach,
  onChangePrimary,
}: ConversationCompositionProps) {
  const [expanded, setExpanded] = useState(false);
  const [candidates, setCandidates] = useState<WorkspaceExpert[]>([]);
  const [expertNames, setExpertNames] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [optimistic, setOptimistic] = useState<Record<string, boolean>>({});
  const [error, setError] = useState('');
  const workspaceId = conversation.workspace_id;
  const participants = conversation.participants ?? [];
  const composition = conversation.next_composition ?? null;
  const participantByInstance = new Map(participants.map(item => [item.workspace_expert_id, item]));
  const activeParticipants = participants.filter(item => !item.workspace_expert_archived_at);
  const primary = activeParticipants.find(
    item => item.workspace_expert_id === composition?.primary_workspace_expert_id,
  ) ?? null;
  const attachedIds = useMemo(
    () => new Set(participants.map(item => item.workspace_expert_id)),
    [participants],
  );
  const activeCandidates = useMemo(
    () => candidates.filter(item => !item.archived_at && item.workspace_id === workspaceId),
    [candidates, workspaceId],
  );
  const archivedParticipants = participants.filter(item => item.workspace_expert_archived_at);
  const archivedOnly = archivedParticipants.filter(
    item => !activeCandidates.some(candidate => candidate.id === item.workspace_expert_id),
  );

  const loadCandidates = async () => {
    if (!workspaceId) return;
    setLoading(true);
    setError('');
    try {
      const instances = await workbenchApi.listWorkspaceExperts(workspaceId);
      setCandidates(instances);
      try {
        const experts = await workbenchApi.listExperts();
        setExpertNames(Object.fromEntries(experts.map(item => [item.id, item.name])));
      } catch {
        // 实例仍可选择；名称读取失败时退回 Expert ID，不阻断组合编辑。
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法读取 Workspace 专家实例');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (expanded && workspaceId) void loadCandidates();
    // 只在展开时读取候选实例；收起后保留最近一次结果，避免每次渲染发请求。
  }, [expanded, workspaceId]);

  if (!workspaceId) {
    return (
      <section className="inspector-section conversation-composition" aria-label="下一轮组合">
        <div className="section-heading"><span><Users size={14} /> 下一轮组合</span><span>OWNER</span></div>
        <p className="empty-note">专家直属会话由会话所有者执行，不使用 Workspace 参与者。</p>
      </section>
    );
  }

  const mutate = async (workspaceExpertId: string, action: 'attach' | 'detach') => {
    if (busy || pendingId) return;
    setPendingId(workspaceExpertId);
    setError('');
    try {
      if (action === 'attach') await onAttach(workspaceExpertId);
      else await onDetach(workspaceExpertId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '参与者调整失败');
    } finally {
      setPendingId(null);
      setOptimistic(previous => {
        const next = {...previous};
        delete next[workspaceExpertId];
        return next;
      });
    }
  };

  const changePrimary = async (workspaceExpertId: string | null) => {
    if (busy || pendingId) return;
    setPendingId('primary');
    setError('');
    try {
      await onChangePrimary(workspaceExpertId);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '主执行者切换失败');
    } finally {
      setPendingId(null);
    }
  };

  const expertName = (expertId: string) => expertNames[expertId] ?? expertId;


  return (
    <section className="inspector-section conversation-composition" aria-label="下一轮组合">
      <div className="section-heading">
        <span><Users size={14} aria-hidden="true" /> 下一轮组合</span>
        <span>{composition ? 'DRAFT' : 'WORKSPACE'}</span>
      </div>
      <div className="composition-summary">
        <div>
          <strong>{primary?.expert_name ?? 'Workspace 主 Agent'}</strong>
          <small>主执行者 · {participants.length} 位参与者</small>
        </div>
        <button
          type="button"
          className="section-icon-button"
          onClick={() => setExpanded(value => !value)}
          aria-expanded={expanded}
          aria-label={expanded ? '收起参与者选择器' : '调整参与者'}
          title={expanded ? '收起参与者选择器' : '调整参与者'}
        >
          <ChevronDown className={cx('section-icon', expanded && 'is-open')} size={14} />
        </button>
      </div>

      {participants.length === 0 ? (
        <p className="empty-note">没有参与者时仍由 Workspace 主 Agent 执行。</p>
      ) : (
        <ul className="composition-participants" aria-label="参与者摘要">
          {participants.map(item => (
            <li key={item.id}>
              <span>{item.expert_name}</span>
              <small>{item.workspace_expert_archived_at ? '已归档（历史保留）' : item.role}</small>
            </li>
          ))}
        </ul>
      )}
      <p className="composition-note">草稿只影响下一次 Run；活动 Run 与历史 Attempt 不变。</p>
      {busy && <p className="composition-note is-busy">活动 Run 进行中，完成或停止后才能调整组合。</p>}

      {expanded && (
        <div className="composition-editor">
          <label className="composition-field">
            <span>主执行者</span>
            <select
              aria-label="主执行者"
              value={primary?.workspace_expert_id ?? ''}
              disabled={busy || pendingId !== null || activeParticipants.length === 0}
              onChange={event => void changePrimary(event.target.value || null)}
            >
              <option value="">Workspace 主 Agent</option>
              {activeParticipants.map(item => (
                <option key={item.id} value={item.workspace_expert_id}>{item.expert_name}</option>
              ))}
            </select>
          </label>

          <div className="composition-field">
            <span>参与者</span>
            {loading ? (
              <p className="empty-note"><RefreshCw className="section-icon spin" size={13} /> 正在读取 Workspace 专家…</p>
            ) : activeCandidates.length === 0 ? (
              <p className="empty-note">当前 Workspace 还没有活跃专家实例，请先在设置中加入。</p>
            ) : (
              <ul className="composition-picker">
                {activeCandidates.map(item => {
                  const checked = optimistic[item.id] ?? attachedIds.has(item.id);
                  const name = expertName(item.expert_id);
                  return (
                    <li key={item.id}>
                      <label>
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={busy || pendingId !== null}
                          onChange={event => {
                            const checked = event.target.checked;
                            setOptimistic(previous => ({...previous, [item.id]: checked}));
                            void mutate(item.id, checked ? 'attach' : 'detach');
                          }}
                          aria-label={'参与者 ' + name}
                        />
                        <span>{name}</span>
                        <small>{checked ? '已加入' : '可加入'}</small>
                      </label>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {archivedOnly.length > 0 && (
            <ul className="composition-participants is-archived" aria-label="已归档参与者">
              {archivedOnly.map(item => (
                <li key={item.id}>
                  <span>{item.expert_name}</span>
                  <small>已归档，不能再次加入</small>
                </li>
              ))}
            </ul>
          )}
          {error && <p className="composition-error" role="alert">{error}</p>}
          <p className="composition-note"><UserPlus size={12} /> 勾选后先加入参与者，空白主执行者表示仍由 Workspace 主 Agent 执行。</p>
        </div>
      )}
    </section>
  );
}