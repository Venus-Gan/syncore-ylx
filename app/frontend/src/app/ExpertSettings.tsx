import {useEffect, useMemo, useState} from 'react';
import type {
  Conversation,
  Expert,
  ExpertCreate,
  ExpertUpdate,
  Provider,
  Workspace,
} from '../api/types';

interface ExpertSettingsProps {
  experts: readonly Expert[];
  conversations: readonly Conversation[];
  providers: readonly Provider[];
  workspaces: readonly Workspace[];
  currentWorkspaceId: string;
  onCreate: (body: ExpertCreate) => Promise<void>;
  onUpdate: (expertId: string, body: ExpertUpdate) => Promise<void>;
  onArchive: (expertId: string) => Promise<void>;
  onUnarchive: (expertId: string) => Promise<void>;
  onCreateConversation: (expertId: string) => Promise<void>;
  onOpenConversation: (conversationId: string) => void;
}

type Editing = {kind: 'create'} | {kind: 'edit'; expert: Expert};

interface FormState {
  name: string;
  description: string;
  prompt: string;
  sourceWorkspaceId: string;
  providerId: string;
  model: string;
  thinking: 'inherit' | 'on' | 'off';
  reasoningLevel: string;
}

const EMPTY_FORM: FormState = {
  name: '',
  description: '',
  prompt: '',
  sourceWorkspaceId: '',
  providerId: '',
  model: '',
  thinking: 'inherit',
  reasoningLevel: '',
};

function formFor(expert: Expert): FormState {
  return {
    name: expert.name,
    description: expert.description ?? '',
    prompt: expert.prompt,
    sourceWorkspaceId: '',
    providerId: expert.provider_id ?? '',
    model: expert.model,
    thinking: expert.thinking === null ? 'inherit' : expert.thinking ? 'on' : 'off',
    reasoningLevel: expert.reasoning_level ?? '',
  };
}

/** 最小 Expert 管理：列表、创建/编辑、归档恢复和直属多会话入口。 */
export function ExpertSettings({
  experts,
  conversations,
  providers,
  workspaces,
  currentWorkspaceId,
  onCreate,
  onUpdate,
  onArchive,
  onUnarchive,
  onCreateConversation,
  onOpenConversation,
}: ExpertSettingsProps) {
  const [editing, setEditing] = useState<Editing | null>(null);
  const [form, setForm] = useState<FormState>({...EMPTY_FORM, sourceWorkspaceId: currentWorkspaceId});
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  useEffect(() => {
    if (editing?.kind === 'edit') {
      setForm(formFor(editing.expert));
    }
  }, [editing]);

  const selectedProvider = providers.find(provider => provider.id === form.providerId) ?? null;
  const models = selectedProvider?.models ?? [];
  const selectedModel = models.find(model => model.id === form.model) ?? null;
  const reasoningLevels = selectedModel?.reasoning_levels ?? [];
  const activeExperts = useMemo(
    () => experts.filter(expert => expert.archived_at === null),
    [experts],
  );
  const editingExpert = editing?.kind === 'edit' ? editing.expert : null;
  const directConversations = useMemo(
    () => editingExpert
      ? conversations
        .filter(conversation => conversation.expert_owner_id === editingExpert.id)
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at))
      : [],
    [conversations, editingExpert],
  );

  const startCreate = () => {
    setEditing({kind: 'create'});
    setForm({...EMPTY_FORM, sourceWorkspaceId: currentWorkspaceId});
    setError('');
    setMessage('');
  };

  const startEdit = (expert: Expert) => {
    setEditing({kind: 'edit', expert});
    setForm(formFor(expert));
    setError('');
    setMessage('');
  };

  const cancel = () => {
    setEditing(null);
    setError('');
  };

  const submit = async () => {
    if (!editing) return;
    setBusy('save');
    setError('');
    setMessage('');
    const payload = {
      name: form.name.trim(),
      description: form.description.trim() || null,
      prompt: form.prompt,
      provider_id: form.providerId || null,
      model: form.model.trim() || undefined,
      thinking: form.thinking === 'inherit' ? null : form.thinking === 'on',
      reasoning_level: reasoningLevels.length > 0 ? form.reasoningLevel || null : null,
    };
    try {
      if (editing.kind === 'create') {
        await onCreate({
          ...payload,
          source_workspace_id: form.sourceWorkspaceId || currentWorkspaceId,
        });
        setMessage('Expert 已创建，独立 Home 已生成');
        setEditing(null);
      } else {
        await onUpdate(editing.expert.id, payload);
        setMessage('Expert 已更新；执行配置变化会生成新的 runtime revision');
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存 Expert 失败');
    } finally {
      setBusy('');
    }
  };

  const archive = async (expert: Expert) => {
    setBusy('archive-' + expert.id);
    setError('');
    setMessage('');
    try {
      await onArchive(expert.id);
      setMessage('Expert 已归档；历史直属会话仍可读取');
      if (editing?.kind === 'edit' && editing.expert.id === expert.id) {
        setEditing({kind: 'edit', expert: {...expert, archived_at: new Date().toISOString()}});
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '归档 Expert 失败');
    } finally {
      setBusy('');
    }
  };

  const unarchive = async (expert: Expert) => {
    setBusy('unarchive-' + expert.id);
    setError('');
    setMessage('');
    try {
      await onUnarchive(expert.id);
      setMessage('Expert 已恢复');
      if (editing?.kind === 'edit' && editing.expert.id === expert.id) {
        setEditing({kind: 'edit', expert: {...expert, archived_at: null}});
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '恢复 Expert 失败');
    } finally {
      setBusy('');
    }
  };

  const createConversation = async () => {
    if (!editingExpert || editingExpert.archived_at) return;
    setBusy('conversation');
    setError('');
    setMessage('');
    try {
      await onCreateConversation(editingExpert.id);
      setMessage('直属会话已创建');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '创建直属会话失败');
    } finally {
      setBusy('');
    }
  };

  return (
    <section className="appearance-panel expert-settings" aria-label="Expert 管理">
      <div className="appearance-heading">
        <div>
          <h2>专家</h2>
          <p>用户专家拥有独立 Home 与记忆；归档不会删除历史直属会话。</p>
        </div>
        <button type="button" className="dialog-button is-primary" onClick={startCreate}>
          新建 Expert
        </button>
      </div>

      {error && <p className="runtime-save-error" role="alert">{error}</p>}
      {message && <p className="runtime-save-success" role="status">{message}</p>}

      <div className="expert-layout">
        <div className="expert-list" aria-label="Expert 列表">
          {experts.length === 0 ? (
            <p className="runtime-settings-empty">还没有用户 Expert。创建后会在这里出现。</p>
          ) : experts.map(expert => (
            <article
              key={expert.id}
              className={'expert-card' + (expert.archived_at ? ' is-archived' : '')}
            >
              <button type="button" className="expert-card-main" onClick={() => startEdit(expert)}>
                <strong>{expert.name}</strong>
                <small>{expert.description || '未填写描述'}</small>
                <span>
                  {expert.model} · revision {expert.runtime_revision}
                  {expert.archived_at ? ' · 已归档' : ''}
                </span>
              </button>
              <div className="expert-card-actions">
                {expert.archived_at ? (
                  <button
                    type="button"
                    className="dialog-button"
                    disabled={busy === 'unarchive-' + expert.id}
                    onClick={() => void unarchive(expert)}
                  >
                    恢复
                  </button>
                ) : (
                  <button
                    type="button"
                    className="dialog-button"
                    disabled={busy === 'archive-' + expert.id}
                    onClick={() => void archive(expert)}
                  >
                    归档
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>

        <div className="expert-editor">
          {!editing ? (
            <div className="runtime-settings-empty">
              <p>选择左侧 Expert 编辑，或新建一个 Expert。</p>
              <p>{activeExperts.length} 个活跃 Expert，共 {experts.length} 个定义。</p>
            </div>
          ) : (
            <form
              className="runtime-settings-form"
              onSubmit={event => {
                event.preventDefault();
                void submit();
              }}
            >
              <div className="appearance-heading">
                <div>
                  <h2>{editing.kind === 'create' ? '新建 Expert' : editing.expert.name}</h2>
                  <p>名称与描述不改变执行 revision；提示词、Provider 与模型会改变执行配置。</p>
                </div>
                <button type="button" className="dialog-button" onClick={cancel}>取消</button>
              </div>

              <label className="runtime-field">
                <span>名称</span>
                <input
                  aria-label="Expert 名称"
                  required
                  maxLength={120}
                  value={form.name}
                  onChange={event => setForm({...form, name: event.target.value})}
                />
              </label>

              <label className="runtime-field runtime-field-wide">
                <span>描述</span>
                <input
                  aria-label="Expert 描述"
                  maxLength={2000}
                  value={form.description}
                  onChange={event => setForm({...form, description: event.target.value})}
                />
              </label>

              <label className="runtime-field runtime-field-wide">
                <span>系统提示词</span>
                <textarea
                  aria-label="Expert 提示词"
                  required
                  rows={6}
                  value={form.prompt}
                  onChange={event => setForm({...form, prompt: event.target.value})}
                />
              </label>

              {editing.kind === 'create' && (
                <label className="runtime-field">
                  <span>来源 Workspace</span>
                  <select
                    aria-label="Expert 来源 Workspace"
                    value={form.sourceWorkspaceId || currentWorkspaceId}
                    onChange={event => setForm({...form, sourceWorkspaceId: event.target.value})}
                  >
                    {workspaces.map(workspace => (
                      <option key={workspace.id} value={workspace.id}>
                        {workspace.name}{workspace.archived_at ? '（已归档）' : ''}
                      </option>
                    ))}
                  </select>
                </label>
              )}

              <label className="runtime-field">
                <span>Provider</span>
                <select
                  aria-label="Expert Provider"
                  value={form.providerId}
                  onChange={event => {
                    const nextId = event.target.value;
                    const nextProvider = providers.find(provider => provider.id === nextId);
                    setForm({
                      ...form,
                      providerId: nextId,
                      model: nextProvider?.models?.[0]?.id ?? form.model,
                      reasoningLevel: '',
                    });
                  }}
                >
                  <option value="">未绑定 Provider</option>
                  {providers.map(provider => (
                    <option key={provider.id} value={provider.id}>{provider.name}</option>
                  ))}
                </select>
              </label>

              <label className="runtime-field">
                <span>模型</span>
                {selectedProvider ? (
                  <select
                    aria-label="Expert 模型"
                    value={form.model}
                    onChange={event => setForm({...form, model: event.target.value, reasoningLevel: ''})}
                  >
                    {models.map(model => (
                      <option key={model.id} value={model.id}>{model.display_name || model.id}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    aria-label="Expert 模型"
                    value={form.model}
                    placeholder="留空使用默认模型"
                    onChange={event => setForm({...form, model: event.target.value})}
                  />
                )}
              </label>

              <label className="runtime-field">
                <span>思考模式</span>
                <select
                  aria-label="Expert 思考模式"
                  value={form.thinking}
                  onChange={event => setForm({
                    ...form,
                    thinking: event.target.value as FormState['thinking'],
                  })}
                >
                  <option value="inherit">跟随模型默认值</option>
                  <option value="on">启用</option>
                  <option value="off">停用</option>
                </select>
              </label>

              <label className="runtime-field">
                <span>Reasoning 档位</span>
                <select
                  aria-label="Expert Reasoning 档位"
                  value={form.reasoningLevel}
                  disabled={reasoningLevels.length === 0}
                  onChange={event => setForm({...form, reasoningLevel: event.target.value})}
                >
                  <option value="">跟随模型默认值</option>
                  {reasoningLevels.map(level => (
                    <option key={level} value={level}>{level}</option>
                  ))}
                </select>
              </label>

              <div className="runtime-settings-actions">
                <button type="submit" className="dialog-button is-primary" disabled={busy === 'save'}>
                  {busy === 'save' ? '保存中…' : editing.kind === 'create' ? '创建 Expert' : '保存修改'}
                </button>
              </div>

              {editing.kind === 'edit' && (
                <section className="expert-conversations" aria-label="Expert 直属会话">
                  <div className="appearance-heading">
                    <div>
                      <h2>直属会话</h2>
                      <p>同一 Expert 的多个会话共享指定记忆，checkpoint 相互独立。</p>
                    </div>
                    <button
                      type="button"
                      className="dialog-button"
                      disabled={Boolean(editing.expert.archived_at) || busy === 'conversation'}
                      onClick={() => void createConversation()}
                    >
                      新建直属会话
                    </button>
                  </div>
                  {directConversations.length === 0 ? (
                    <p className="runtime-settings-empty">还没有直属会话。</p>
                  ) : (
                    <ul className="expert-conversation-list">
                      {directConversations.map(conversation => (
                        <li key={conversation.id}>
                          <button
                            type="button"
                            className="expert-conversation-open"
                            onClick={() => onOpenConversation(conversation.id)}
                          >
                            {conversation.title}
                          </button>
                          <span>{conversation.updated_at.slice(0, 10)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  {editing.expert.archived_at && (
                    <p className="runtime-settings-empty">Expert 已归档，历史会话仍可打开，但不能新建会话或发起 Run。</p>
                  )}
                </section>
              )}
            </form>
          )}
        </div>
      </div>
    </section>
  );
}
