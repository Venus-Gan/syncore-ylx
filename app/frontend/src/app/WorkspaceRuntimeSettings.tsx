import {useEffect, useState} from 'react';
import type {
  Provider,
  WorkspaceRuntimeConfig,
  WorkspaceRuntimeConfigUpdate,
} from '../api/types';

interface WorkspaceRuntimeSettingsProps {
  workspaceId: string;
  config: WorkspaceRuntimeConfig | null;
  providers: readonly Provider[];
  onSave: (body: WorkspaceRuntimeConfigUpdate) => Promise<void>;
}

/** 普通 Workspace 的默认运行配置；与 Expert 配置分开，只读写 runtime-config API。 */
export function WorkspaceRuntimeSettings({
  workspaceId,
  config,
  providers,
  onSave,
}: WorkspaceRuntimeSettingsProps) {
  const [prompt, setPrompt] = useState('');
  const [providerId, setProviderId] = useState('');
  const [model, setModel] = useState('');
  const [thinking, setThinking] = useState<'inherit' | 'on' | 'off'>('inherit');
  const [reasoningLevel, setReasoningLevel] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [savedRevision, setSavedRevision] = useState<number | null>(null);

  useEffect(() => {
    if (!config) return;
    setPrompt(config.prompt);
    setProviderId(config.provider_id ?? '');
    setModel(config.model);
    setThinking(config.thinking === null ? 'inherit' : config.thinking ? 'on' : 'off');
    setReasoningLevel(config.reasoning_level ?? '');
    setError('');
  }, [config?.runtime_revision, config?.workspace_id]);

  useEffect(() => {
    setSavedRevision(null);
  }, [config?.workspace_id]);

  const selectedProvider = providers.find(item => item.id === providerId) ?? null;
  const models = selectedProvider?.models ?? [];
  const selectedModel = models.find(item => item.id === model) ?? null;
  const reasoningLevels = selectedModel?.reasoning_levels ?? [];

  const save = async () => {
    if (!config) return;
    setSaving(true);
    setError('');
    try {
      const nextRevision = config.runtime_revision + 1;
      await onSave({
        prompt,
        provider_id: providerId || null,
        model: model.trim() || null,
        thinking: thinking === 'inherit' ? null : thinking === 'on',
        reasoning_level: reasoningLevels.length > 0 ? reasoningLevel || null : null,
        expected_revision: config.runtime_revision,
      });
      setSavedRevision(nextRevision);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存 Workspace 运行配置失败');
    } finally {
      setSaving(false);
    }
  };

  if (!config) {
    return (
      <section className="appearance-panel" aria-label="Workspace 运行配置">
        <p className="runtime-settings-empty">正在读取工作区运行配置…</p>
      </section>
    );
  }

  return (
    <section className="appearance-panel runtime-settings" aria-label="Workspace 运行配置">
      <div className="appearance-heading">
        <div>
          <h2>默认运行配置</h2>
          <p>仅作用于 Workspace {workspaceId.slice(0, 8)} 的新 Run；历史 Run 快照保持不变。</p>
        </div>
        <span className="runtime-revision">revision {config.runtime_revision}</span>
      </div>

      <form
        className="runtime-settings-form"
        onSubmit={event => {
          event.preventDefault();
          void save();
        }}
      >
        <label className="runtime-field runtime-field-wide">
          <span>系统提示词</span>
          <textarea
            aria-label="Workspace 提示词"
            rows={6}
            value={prompt}
            onChange={event => setPrompt(event.target.value)}
          />
        </label>

        <label className="runtime-field">
          <span>Provider</span>
          <select
            aria-label="Workspace Provider"
            value={providerId}
            onChange={event => {
              const nextId = event.target.value;
              setProviderId(nextId);
              const nextProvider = providers.find(item => item.id === nextId);
              setModel(nextProvider?.models?.[0]?.id ?? model);
              setReasoningLevel('');
            }}
          >
            <option value="">未绑定 Provider</option>
            {providers.map(item => (
              <option key={item.id} value={item.id}>{item.name}</option>
            ))}
          </select>
        </label>

        <label className="runtime-field">
          <span>模型</span>
          {selectedProvider ? (
            <select
              aria-label="Workspace 模型"
              value={model}
              onChange={event => {
                setModel(event.target.value);
                setReasoningLevel('');
              }}
            >
              {models.map(item => (
                <option key={item.id} value={item.id}>{item.display_name || item.id}</option>
              ))}
            </select>
          ) : (
            <input
              aria-label="Workspace 模型"
              value={model}
              onChange={event => setModel(event.target.value)}
            />
          )}
        </label>

        <label className="runtime-field">
          <span>思考模式</span>
          <select
            aria-label="Workspace 思考模式"
            value={thinking}
            onChange={event => setThinking(event.target.value as 'inherit' | 'on' | 'off')}
          >
            <option value="inherit">跟随模型默认值</option>
            <option value="on">启用</option>
            <option value="off">停用</option>
          </select>
        </label>

        <label className="runtime-field">
          <span>Reasoning 档位</span>
          <select
            aria-label="Workspace Reasoning 档位"
            value={reasoningLevel}
            disabled={reasoningLevels.length === 0}
            onChange={event => setReasoningLevel(event.target.value)}
          >
            <option value="">跟随模型默认值</option>
            {reasoningLevels.map(level => (
              <option key={level} value={level}>{level}</option>
            ))}
          </select>
        </label>

        <div className="runtime-settings-actions">
          <button type="submit" className="dialog-button is-primary" disabled={saving} aria-busy={saving}>
            {saving ? '保存中…' : '保存运行配置'}
          </button>
          {savedRevision !== null && (
            <span className="runtime-save-success" role="status">
              已保存，revision {savedRevision}
            </span>
          )}
          {error && <span className="runtime-save-error" role="alert">{error}</span>}
        </div>
      </form>
    </section>
  );
}
