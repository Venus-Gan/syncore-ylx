import {useEffect, useMemo, useState} from 'react';
import type {
  Conversation,
  Expert,
  ExpertCreate,
  ExpertUpdate,
  Provider,
  Workspace,
  WorkspaceExpert,
  WorkspaceExpertCreate,
} from '../api/types';
import {Dialog} from '../components/Dialog';

interface ExpertSettingsProps {
  experts: readonly Expert[];
  conversations: readonly Conversation[];
  providers: readonly Provider[];
  workspaces: readonly Workspace[];
  workspaceExperts: readonly WorkspaceExpert[];
  currentWorkspaceId: string;
  onCreate: (body: ExpertCreate) => Promise<void>;
  onUpdate: (expertId: string, body: ExpertUpdate) => Promise<void>;
  onArchive: (expertId: string) => Promise<void>;
  onUnarchive: (expertId: string) => Promise<void>;
  onDelete: (expertId: string) => Promise<void>;
  onCreateWorkspaceExpert: (body: WorkspaceExpertCreate) => Promise<void>;
  onSyncWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
  onArchiveWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
  onDeleteWorkspaceExpert: (workspaceExpertId: string) => Promise<void>;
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
  workspaceExperts,
  currentWorkspaceId,
  onCreate,
  onUpdate,
  onArchive,
  onUnarchive,
  onDelete,
  onCreateWorkspaceExpert,
  onSyncWorkspaceExpert,
  onArchiveWorkspaceExpert,
  onDeleteWorkspaceExpert,
  onCreateConversation,
  onOpenConversation,
}: ExpertSettingsProps) {
  const [editing, setEditing] = useState<Editing | null>(null);
  const [form, setForm] = useState<FormState>({...EMPTY_FORM, sourceWorkspaceId: currentWorkspaceId});
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [workspaceExpertId, setWorkspaceExpertId] = useState('');
  const [pendingDelete, setPendingDelete] = useState<WorkspaceExpert | null>(null);
  const [pendingDeleteExpert, setPendingDeleteExpert] = useState<Expert | null>(null);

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
  const currentWorkspaceInstances = useMemo(
    () => workspaceExperts
      .filter(instance => instance.workspace_id === currentWorkspaceId)
      .sort((left, right) => right.updated_at.localeCompare(left.updated_at)),
    [workspaceExperts, currentWorkspaceId],
  );
  const activeWorkspaceInstances = currentWorkspaceInstances.filter(
    instance => instance.archived_at === null,
  );
  const archivedWorkspaceInstances = currentWorkspaceInstances.filter(
    instance => instance.archived_at !== null,
  );
  const availableExperts = activeExperts.filter(
    expert => !activeWorkspaceInstances.some(instance => instance.expert_id === expert.id),
  );
  const expertByName = useMemo(
    () => new Map(experts.map(expert => [expert.id, expert] as const)),
    [experts],
  );
  const expertNames = useMemo(
    () => new Map(experts.map(expert => [expert.id, expert.name] as const)),
    [experts],
  );

  useEffect(() => {
    if (!availableExperts.some(expert => expert.id === workspaceExpertId)) {
      setWorkspaceExpertId(availableExperts[0]?.id ?? '');
    }
  }, [availableExperts, workspaceExpertId]);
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

  const deleteExpert = async (expert: Expert) => {
    setBusy('delete-expert-' + expert.id);
    setError('');
    setMessage('');
    try {
      await onDelete(expert.id);
      setMessage('Expert 已永久删除；Workspace、WorkspaceExpert 记忆与用户文件保留。');
      if (editing?.kind === 'edit' && editing.expert.id === expert.id) {
        setEditing(null);
      }
      return true;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '永久删除 Expert 失败');
      return false;
    } finally {
      setBusy('');
    }
  };

  const confirmDeleteExpert = async () => {
    if (!pendingDeleteExpert) return;
    const deleted = await deleteExpert(pendingDeleteExpert);
    if (deleted) setPendingDeleteExpert(null);
  };

  const addToWorkspace = async () => {
    if (!workspaceExpertId) return;
    setBusy('workspace-add');
    setError('');
    setMessage('');
    try {
      await onCreateWorkspaceExpert({
        workspace_id: currentWorkspaceId,
        expert_id: workspaceExpertId,
        config_overrides: {},
      });
      setMessage('专家实例已加入当前 Workspace；runtime 与 checkpoint 独立。');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '加入 Workspace 失败');
    } finally {
      setBusy('');
    }
  };

  const syncWorkspaceInstance = async (instance: WorkspaceExpert) => {
    setBusy('workspace-sync-' + instance.id);
    setError('');
    setMessage('');
    try {
      await onSyncWorkspaceExpert(instance.id);
      setMessage('实例已显式同步到 Expert 最新 revision；既有历史 Run 不变。');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '同步实例失败');
    } finally {
      setBusy('');
    }
  };

  const archiveWorkspaceInstance = async (instance: WorkspaceExpert) => {
    setBusy('workspace-archive-' + instance.id);
    setError('');
    setMessage('');
    try {
      await onArchiveWorkspaceExpert(instance.id);
      setMessage('实例已归档；历史仍可读取。');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '归档实例失败');
    } finally {
      setBusy('');
    }
  };

  const deleteWorkspaceInstance = async (instance: WorkspaceExpert) => {
    setBusy('workspace-delete-' + instance.id);
    setError('');
    setMessage('');
    try {
      await onDeleteWorkspaceExpert(instance.id);
      setMessage('已删除实例 runtime 与执行状态；Workspace 共享记忆、文件和 Expert 保留。');
      return true;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '删除实例失败');
      return false;
    } finally {
      setBusy('');
    }
  };

  const confirmDeleteWorkspaceInstance = async () => {
    if (!pendingDelete) return;
    const deleted = await deleteWorkspaceInstance(pendingDelete);
    if (deleted) setPendingDelete(null);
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

      <section className="workspace-expert-settings" aria-label="WorkspaceExpert 实例">
        <div className="appearance-heading">
          <div>
            <h2>当前工作区专家实例</h2>
            <p>实例固定加入时的 Expert revision，只使用 Workspace 共享长期记忆；Expert 更新不会自动同步。</p>
          </div>
        </div>
        <div className="workspace-expert-add">
          <label className="runtime-field">
            <span>加入 Expert</span>
            <select
              aria-label="加入工作区的 Expert"
              value={workspaceExpertId}
              disabled={availableExperts.length === 0 || busy === 'workspace-add'}
              onChange={event => setWorkspaceExpertId(event.target.value)}
            >
              {availableExperts.length === 0 ? (
                <option value="">没有可加入的活跃 Expert</option>
              ) : availableExperts.map(expert => (
                <option key={expert.id} value={expert.id}>{expert.name}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="dialog-button is-primary"
            disabled={!workspaceExpertId || busy === 'workspace-add'}
            onClick={() => void addToWorkspace()}
          >
            加入当前工作区
          </button>
        </div>
        {activeWorkspaceInstances.length === 0 ? (
          <p className="runtime-settings-empty">当前 Workspace 还没有活跃专家实例。</p>
        ) : (
          <ul className="workspace-expert-list" aria-label="活跃 WorkspaceExpert">
            {activeWorkspaceInstances.map(instance => {
              const owner = expertByName.get(instance.expert_id);
              const ownerArchived = Boolean(owner?.archived_at);
              return (
                <li key={instance.id} className="workspace-expert-row">
                  <div>
                    <strong>{expertNames.get(instance.expert_id) ?? instance.expert_id} · 实例</strong>
                    <small>
                      Expert revision {instance.expert_revision} · 运行目录独立
                      {ownerArchived ? ' · Expert 已归档，不能同步 revision' : ''}
                    </small>
                  </div>
                  <div className="workspace-expert-actions">
                    <button
                      type="button"
                      className="dialog-button"
                      disabled={busy === 'workspace-sync-' + instance.id || ownerArchived}
                      title={ownerArchived ? 'Expert 已归档，既有实例保留固定 revision' : undefined}
                      onClick={() => void syncWorkspaceInstance(instance)}
                    >
                      同步 revision
                    </button>
                    <button
                      type="button"
                      className="dialog-button"
                      disabled={busy === 'workspace-archive-' + instance.id}
                      onClick={() => void archiveWorkspaceInstance(instance)}
                    >
                      归档实例
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {archivedWorkspaceInstances.length > 0 && (
          <div className="workspace-expert-archived" aria-label="已归档 WorkspaceExpert">
            <h3>已归档实例</h3>
            <ul className="workspace-expert-list">
              {archivedWorkspaceInstances.map(instance => (
                <li key={instance.id} className="workspace-expert-row is-archived">
                  <div>
                    <strong>{expertNames.get(instance.expert_id) ?? instance.expert_id} · 已归档实例</strong>
                    <small>Expert revision {instance.expert_revision} · 历史只读</small>
                  </div>
                  <button
                    type="button"
                    className="dialog-button"
                    disabled={busy === 'workspace-delete-' + instance.id}
                    onClick={() => setPendingDelete(instance)}
                  >
                    删除实例
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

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
                  <>
                    <button
                      type="button"
                      className="dialog-button"
                      disabled={busy === 'unarchive-' + expert.id}
                      onClick={() => void unarchive(expert)}
                    >
                      恢复
                    </button>
                    <button
                      type="button"
                      className="dialog-button is-danger"
                      disabled={busy === 'delete-expert-' + expert.id}
                      onClick={() => setPendingDeleteExpert(expert)}
                    >
                      永久删除
                    </button>
                  </>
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
      {pendingDeleteExpert && (
        <Dialog
          title="永久删除 Expert"
          description="该操作不可恢复：直属会话、消息、Run、事件、产物、checkpoint 与 Expert Home 会被永久删除。"
          busy={busy === 'delete-expert-' + pendingDeleteExpert.id}
          onClose={() => {
            if (busy !== 'delete-expert-' + pendingDeleteExpert.id) setPendingDeleteExpert(null);
          }}
          footer={(
            <button
              type="button"
              className="dialog-button is-danger"
              disabled={busy === 'delete-expert-' + pendingDeleteExpert.id}
              onClick={() => void confirmDeleteExpert()}
            >
              确认永久删除
            </button>
          )}
        >
          <p>
            Workspace、WorkspaceExpert 共享记忆与其他用户文件保留；仍被 WorkspaceExpert 引用时删除会被拒绝。
          </p>
        </Dialog>
      )}
      {pendingDelete && (
        <Dialog
          title="永久删除 WorkspaceExpert"
          description="该操作不可恢复：实例的 runtime、checkpoint 与执行状态会被永久删除。"
          busy={busy === 'workspace-delete-' + pendingDelete.id}
          onClose={() => {
            if (busy !== 'workspace-delete-' + pendingDelete.id) setPendingDelete(null);
          }}
          footer={(
            <button
              type="button"
              className="dialog-button is-danger"
              disabled={busy === 'workspace-delete-' + pendingDelete.id}
              onClick={() => void confirmDeleteWorkspaceInstance()}
            >
              确认永久删除
            </button>
          )}
        >
          <p>
            Expert 定义、Workspace 共享记忆和用户文件不会被删除；仅移除该实例的执行目录与执行状态。
          </p>
        </Dialog>
      )}
    </section>
  );
}