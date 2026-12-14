import {useCallback, useEffect, useMemo, useState} from 'react';
import {BookOpen, Check, RotateCcw, Trash2, X} from 'lucide-react';
import {workbenchApi} from '../api/client';
import type {Expert, MemoryCommit, MemoryOwnerKind} from '../api/types';

interface MemorySettingsProps {
  currentWorkspaceId: string;
  experts: readonly Expert[];
}

interface OwnerOption {
  key: string;
  kind: MemoryOwnerKind;
  id: string;
  label: string;
}

const STATUS_LABEL: Record<MemoryCommit['review_status'], string> = {
  pending: '待审查',
  approved: '已通过',
  rejected: '已拒绝',
};

function messageOf(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback;
}

/** 最小长期记忆入口：按 owner 列表、显式提交、审查、撤销与软删除。 */
export function MemorySettings({currentWorkspaceId, experts}: MemorySettingsProps) {
  const owners = useMemo<OwnerOption[]>(() => [
    {key: 'workspace:' + currentWorkspaceId, kind: 'workspace', id: currentWorkspaceId, label: '当前 Workspace 共享记忆'},
    ...experts.map(expert => ({
      key: 'expert:' + expert.id,
      kind: 'expert' as const,
      id: expert.id,
      label: 'Expert · ' + expert.name + (expert.archived_at ? '（已归档）' : ''),
    })),
  ], [currentWorkspaceId, experts]);
  const [ownerKey, setOwnerKey] = useState('workspace:' + currentWorkspaceId);
  const owner = owners.find(item => item.key === ownerKey) ?? owners[0];
  const [items, setItems] = useState<MemoryCommit[]>([]);
  const [content, setContent] = useState('');
  const [sourceConversationId, setSourceConversationId] = useState('');
  const [includeRevoked, setIncludeRevoked] = useState(false);
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [busy, setBusy] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  useEffect(() => {
    if (!owners.some(item => item.key === ownerKey)) {
      setOwnerKey('workspace:' + currentWorkspaceId);
    }
  }, [owners, ownerKey, currentWorkspaceId]);

  const load = useCallback(async (cancelled?: () => boolean) => {
    if (!owner) return;
    setLoading(true);
    setError('');
    try {
      const next = await workbenchApi.listMemoryCommits({
        ownerKind: owner.kind,
        ownerId: owner.id,
        includeRevoked,
        includeDeleted,
      });
      if (!cancelled?.()) setItems(next);
    } catch (cause) {
      if (!cancelled?.()) setError(messageOf(cause, '读取长期记忆失败'));
    } finally {
      if (!cancelled?.()) setLoading(false);
    }
  }, [owner, includeRevoked, includeDeleted]);

  useEffect(() => {
    let active = true;
    void load(() => !active);
    return () => {
      active = false;
    };
  }, [load]);

  const submit = async () => {
    if (!owner || !content.trim()) return;
    setBusy('create');
    setError('');
    setMessage('');
    try {
      await workbenchApi.createMemoryCommit({
        owner_kind: owner.kind,
        owner_id: owner.id,
        source_conversation_id: sourceConversationId.trim() || null,
        actor_kind: 'user',
        actor_id: 'local-user',
        content,
      });
      setContent('');
      setSourceConversationId('');
      setMessage('长期记忆已显式提交，默认进入待审查状态。');
      await load();
    } catch (cause) {
      setError(messageOf(cause, '提交长期记忆失败'));
    } finally {
      setBusy('');
    }
  };

  const review = async (commit: MemoryCommit, decision: 'approved' | 'rejected') => {
    if (!owner) return;
    setBusy('review-' + commit.id);
    setError('');
    setMessage('');
    try {
      const updated = await workbenchApi.reviewMemoryCommit(commit.id, owner.kind, owner.id, {
        decision,
        actor_kind: 'user',
        actor_id: 'local-user',
      });
      setItems(current => current.map(item => item.id === updated.id ? updated : item));
      setMessage(decision === 'approved' ? '长期记忆已通过审查。' : '长期记忆已拒绝。');
    } catch (cause) {
      setError(messageOf(cause, '审查长期记忆失败'));
    } finally {
      setBusy('');
    }
  };

  const revoke = async (commit: MemoryCommit) => {
    if (!owner) return;
    setBusy('revoke-' + commit.id);
    setError('');
    setMessage('');
    try {
      const updated = await workbenchApi.revokeMemoryCommit(commit.id, owner.kind, owner.id);
      setItems(current => includeRevoked
        ? current.map(item => item.id === updated.id ? updated : item)
        : current.filter(item => item.id !== updated.id));
      setMessage('长期记忆已撤销；来源链与内容 hash 保留。');
    } catch (cause) {
      setError(messageOf(cause, '撤销长期记忆失败'));
    } finally {
      setBusy('');
    }
  };

  const remove = async (commit: MemoryCommit) => {
    if (!owner) return;
    setBusy('delete-' + commit.id);
    setError('');
    setMessage('');
    try {
      await workbenchApi.deleteMemoryCommit(commit.id, owner.kind, owner.id);
      setItems(current => includeDeleted ? current.map(item => (
        item.id === commit.id ? {...item, deleted: true, deleted_at: new Date().toISOString()} : item
      )) : current.filter(item => item.id !== commit.id));
      setMessage('长期记忆已软删除；备份和来源链仍可审计。');
    } catch (cause) {
      setError(messageOf(cause, '删除长期记忆失败'));
    } finally {
      setBusy('');
    }
  };

  return (
    <section className="appearance-panel memory-settings" aria-label="长期记忆">
      <div className="appearance-heading">
        <BookOpen size={18} aria-hidden="true" />
        <div>
          <h2>长期记忆</h2>
          <p>只有 MemoryCommit 能写入 Expert 或 Workspace 长期记忆；checkpoint 不自动入库。</p>
        </div>
      </div>

      <div className="memory-owner-row">
        <label className="runtime-field">
          <span>记忆 owner</span>
          <select
            aria-label="记忆 owner"
            value={owner?.key ?? ''}
            onChange={event => setOwnerKey(event.target.value)}
          >
            {owners.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
          </select>
        </label>
        <label className="memory-history-toggle">
          <input
            type="checkbox"
            checked={includeRevoked}
            onChange={event => setIncludeRevoked(event.target.checked)}
          />
          显示已撤销
        </label>
        <label className="memory-history-toggle">
          <input
            type="checkbox"
            checked={includeDeleted}
            onChange={event => setIncludeDeleted(event.target.checked)}
          />
          显示已删除
        </label>
      </div>

      <form
        className="memory-create"
        onSubmit={event => {
          event.preventDefault();
          void submit();
        }}
      >
        <label className="runtime-field runtime-field-wide">
          <span>显式提交内容</span>
          <textarea
            aria-label="长期记忆内容"
            rows={3}
            maxLength={100000}
            required
            value={content}
            onChange={event => setContent(event.target.value)}
          />
        </label>
        <label className="runtime-field runtime-field-wide">
          <span>来源 Conversation ID（可选）</span>
          <input
            aria-label="来源 Conversation ID"
            value={sourceConversationId}
            onChange={event => setSourceConversationId(event.target.value)}
          />
        </label>
        <div className="memory-create-foot">
          <small>提交后为待审查；runtime 候选事实必须携带来源 Conversation。</small>
          <button type="submit" className="dialog-button is-primary" disabled={busy === 'create' || !content.trim()}>
            提交 MemoryCommit
          </button>
        </div>
      </form>

      {error && <p className="runtime-save-error" role="alert">{error}</p>}
      {message && <p className="runtime-save-success" role="status">{message}</p>}
      {loading ? (
        <p className="runtime-settings-empty">正在读取长期记忆…</p>
      ) : items.length === 0 ? (
        <p className="runtime-settings-empty">该 owner 还没有长期记忆提交。</p>
      ) : (
        <ul className="memory-list" aria-label="长期记忆列表">
          {items.map(commit => (
            <li key={commit.id} className={'memory-row' + (commit.revoked || commit.deleted ? ' is-inactive' : '')}>
              <div className="memory-row-head">
                <span className={'memory-status is-' + commit.review_status}>{STATUS_LABEL[commit.review_status]}</span>
                <span>revision {commit.revision}</span>
                <time dateTime={commit.created_at}>{new Date(commit.created_at).toLocaleString()}</time>
                {commit.revoked && <span className="memory-flag">已撤销</span>}
                {commit.deleted && <span className="memory-flag">已删除</span>}
              </div>
              <p>{commit.content}</p>
              <div className="memory-row-meta">
                <code>{commit.content_hash.slice(0, 12)}…</code>
                <span>来源 {commit.source_conversation_id ? 'Conversation ' + commit.source_conversation_id : '未记录'}</span>
                {commit.supersedes_id && <span>替代 {commit.supersedes_id}</span>}
                {commit.copied_from_id && <span>复制自 {commit.copied_from_id}</span>}
              </div>
              {!commit.deleted && (
                <div className="memory-row-actions">
                  {commit.review_status === 'pending' && !commit.revoked && (
                    <>
                      <button
                        type="button"
                        className="dialog-button"
                        disabled={busy === 'review-' + commit.id}
                        onClick={() => void review(commit, 'approved')}
                      >
                        <Check size={14} aria-hidden="true" /> 通过
                      </button>
                      <button
                        type="button"
                        className="dialog-button"
                        disabled={busy === 'review-' + commit.id}
                        onClick={() => void review(commit, 'rejected')}
                      >
                        <X size={14} aria-hidden="true" /> 拒绝
                      </button>
                    </>
                  )}
                  {!commit.revoked && (
                    <button
                      type="button"
                      className="dialog-button"
                      disabled={busy === 'revoke-' + commit.id}
                      onClick={() => void revoke(commit)}
                    >
                      <RotateCcw size={14} aria-hidden="true" /> 撤销
                    </button>
                  )}
                  <button
                    type="button"
                    className="dialog-button is-danger"
                    disabled={busy === 'delete-' + commit.id}
                    onClick={() => void remove(commit)}
                  >
                    <Trash2 size={14} aria-hidden="true" /> 删除
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
