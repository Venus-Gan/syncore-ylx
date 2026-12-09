import {useState} from 'react';
import {ApiError} from '../../api/client';
import type {Provider, ProviderModel, ProviderProtocol} from '../../api/types';
import {
  ModelCatalog,
  newModelDraft,
  normalizeDraft,
  toProviderModel,
  type DiscoveredItem,
  type ModelDraft,
} from './ModelEditor';

const PROTOCOLS: Array<{value: ProviderProtocol; label: string; format: string}> = [
  {value: 'openai-chat', label: 'OpenAI Chat', format: 'POST /chat/completions'},
  {value: 'openai-responses', label: 'OpenAI Responses', format: 'POST /responses'},
  {value: 'anthropic-messages', label: 'Anthropic Messages', format: 'POST /messages'},
];

export interface ProviderDraft {
  id?: string;
  name: string;
  protocol: ProviderProtocol;
  base_url: string;
  models_path: string;
  enabled: boolean;
}

export interface ProviderSavePayload {
  draft: ProviderDraft;
  models: ProviderModel[];
  /** 仅当用户输入了新密钥时才有值；undefined 表示沿用已保存密钥。 */
  credential?: string;
  /** 用户明确清空密钥并保存：删除已保存凭据。 */
  clearCredential: boolean;
}

export interface ProviderFormApi {
  save: (payload: ProviderSavePayload) => Promise<Provider>;
  discover: (payload: {
    provider_id?: string;
    protocol: ProviderProtocol;
    base_url: string;
    models_path: string | null;
    api_key?: string;
  }) => Promise<{models: readonly DiscoveredItem[]; warning?: string | null}>;
}

interface ProviderFormProps {
  initial: Provider | null;
  preset?: {name: string; protocol: ProviderProtocol; base_url: string; models_path?: string | null} | null;
  api: ProviderFormApi;
  onDone: (saved: Provider) => void;
  onCancel: () => void;
}

function fieldError(cause: unknown, field: string): string {
  if (!(cause instanceof ApiError)) return '';
  if (cause.status === 422 && cause.message.includes(field)) return cause.message;
  return '';
}

export function ProviderForm({initial, preset, api, onDone, onCancel}: ProviderFormProps) {
  const [draft, setDraft] = useState<ProviderDraft>({
    id: initial?.id,
    name: initial?.name ?? preset?.name ?? '',
    protocol: initial?.protocol ?? preset?.protocol ?? 'openai-chat',
    base_url: initial?.base_url ?? preset?.base_url ?? '',
    models_path: initial?.models_path ?? preset?.models_path ?? '',
    enabled: initial?.enabled ?? true,
  });
  const [models, setModels] = useState<ModelDraft[]>(() =>
    (initial?.models ?? []).map(model => normalizeDraft({
      ...model,
      selected: true,
      manualFields: model.metadata_source === 'manual'
        ? [
            'display_name',
            'context_window',
            'max_output_tokens',
            'input_modalities',
            'thinking',
            'reasoning_levels',
            'default_reasoning_level',
          ]
        : [],
    })),
  );
  const [secret, setSecret] = useState('');
  const [clearCredential, setClearCredential] = useState(false);
  const [discovered, setDiscovered] = useState<readonly DiscoveredItem[]>([]);
  const [discoverWarning, setDiscoverWarning] = useState('');
  const [discoverError, setDiscoverError] = useState('');
  const [discovering, setDiscovering] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState(false);

  const hasSavedCredential = Boolean(initial?.secret_configured);
  const presetLocked = Boolean(preset) && !initial;

  const discover = async () => {
    setDiscovering(true);
    setDiscoverError('');
    setDiscoverWarning('');
    try {
      const result = await api.discover({
        provider_id: draft.id,
        protocol: draft.protocol,
        base_url: draft.base_url.trim(),
        models_path: draft.models_path.trim() || null,
        api_key: secret.trim() ? secret.trim() : undefined,
      });
      setDiscovered(result.models);
      setDiscoverWarning(result.warning ?? '');
      // 重新获取不覆盖手工改过的字段：已存在的模型只补充未手工修改的显示名。
      setModels(previous => previous.map(model => {
        const found = result.models.find(item => item.id === model.id);
        if (!found) return model;
        const manual = new Set(model.manualFields);
        return {
          ...model,
          display_name: manual.has('display_name') ? model.display_name : (found.display_name || model.display_name),
          context_window: manual.has('context_window') ? model.context_window : (found.context_window ?? 0),
          max_output_tokens: manual.has('max_output_tokens') ? model.max_output_tokens : (found.max_output_tokens ?? 0),
          input_modalities: manual.has('input_modalities') ? model.input_modalities : [...(found.input_modalities ?? [])],
          thinking: manual.has('thinking') ? model.thinking : (found.thinking ?? null),
          reasoning_levels: manual.has('reasoning_levels') ? model.reasoning_levels : [...(found.reasoning_levels ?? [])],
          default_reasoning_level: manual.has('default_reasoning_level')
            ? model.default_reasoning_level
            : (found.default_reasoning_level ?? null),
          metadata_source: model.manualFields.length > 0 ? 'manual' : 'discovered',
          metadata_sources: {...(found.metadata_sources ?? {})},
          fetched_at: found.fetched_at ?? model.fetched_at,
        };
      }));
    } catch (cause) {
      setDiscovered([]);
      setDiscoverError(cause instanceof ApiError ? cause.message : '获取模型失败');
    } finally {
      setDiscovering(false);
    }
  };

  const submit = async () => {
    setSaving(true);
    setSaveError('');
    setFieldErrors({});
    setSaved(false);
    try {
      const savedProvider = await api.save({
        draft: {...draft, base_url: draft.base_url.trim(), models_path: draft.models_path.trim()},
        models: models.filter(model => model.selected).map(toProviderModel),
        credential: secret.trim() ? secret.trim() : undefined,
        clearCredential: clearCredential && !secret.trim(),
      });
      setSaved(true);
      setSecret('');
      setClearCredential(false);
      onDone(savedProvider);
    } catch (cause) {
      const message = cause instanceof ApiError ? cause.message : '保存失败';
      setSaveError(message);
      setFieldErrors({
        name: fieldError(cause, 'name'),
        base_url: fieldError(cause, 'base_url'),
        protocol: fieldError(cause, 'protocol'),
      });
    } finally {
      setSaving(false);
    }
  };

  const addManual = (modelId: string) => {
    setModels(previous => {
      const existing = previous.find(model => model.id === modelId);
      if (existing) return previous.map(model => (model.id === modelId ? {...model, selected: true} : model));
      return [...previous, newModelDraft(modelId)];
    });
  };

  return (
    <form
      className="provider-form"
      onSubmit={event => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="provider-form-grid">
        <label className="dialog-field">
          <span>显示名</span>
          <input
            value={draft.name}
            aria-label="显示名"
            placeholder="例如 DeepSeek 官方"
            onChange={event => setDraft({...draft, name: event.target.value})}
            disabled={saving}
          />
          {fieldErrors.name && <em className="field-error">{fieldErrors.name}</em>}
        </label>
        <label className="dialog-field">
          <span>Provider ID{initial ? '（创建后只读）' : '（可选，留空按显示名生成）'}</span>
          <input
            value={draft.id ?? ''}
            aria-label="Provider ID"
            readOnly={Boolean(initial)}
            placeholder={initial ? undefined : '留空自动生成'}
            onChange={event => setDraft({...draft, id: event.target.value || undefined})}
            disabled={saving}
          />
        </label>
      </div>

      {presetLocked ? (
        <div className="provider-preset-lock">
          <span className="provider-preset-tag">PRESET</span>
          <div>
            <strong>协议与端点已由服务预设填写</strong>
            <small>{PROTOCOLS.find(option => option.value === draft.protocol)?.label} · {draft.base_url}</small>
          </div>
        </div>
      ) : (
        <fieldset className="provider-protocols">
          <legend>协议（请求格式）</legend>
          {PROTOCOLS.map(option => (
            <label key={option.value} className="provider-protocol">
              <input
                type="radio"
                name="protocol"
                value={option.value}
                checked={draft.protocol === option.value}
                aria-label={option.label}
                onChange={() => setDraft({...draft, protocol: option.value})}
                disabled={saving}
              />
              <span>{option.label}</span>
              <small>{option.format}</small>
            </label>
          ))}
          {fieldErrors.protocol && <em className="field-error">{fieldErrors.protocol}</em>}
        </fieldset>
      )}

      <div className="provider-form-grid">
        <label className="dialog-field">
          <span>Base URL</span>
          <input
            value={draft.base_url}
            aria-label="Base URL"
            placeholder="https://api.example.com"
            onChange={event => setDraft({...draft, base_url: event.target.value})}
            disabled={saving}
          />
          {fieldErrors.base_url && <em className="field-error">{fieldErrors.base_url}</em>}
        </label>
        <label className="dialog-field">
          <span>模型列表路径（可选）</span>
          <input
            value={draft.models_path}
            aria-label="模型列表路径"
            placeholder="默认 /models"
            onChange={event => setDraft({...draft, models_path: event.target.value})}
            disabled={saving}
          />
        </label>
      </div>

      <section className="provider-credential">
        <h4>API Key</h4>
        {hasSavedCredential && !clearCredential && (
          <p className="credential-preview">
            <span>使用已保存密钥</span>
            <small>密钥保存在系统钥匙串或受限 SecretStore，界面不回显。</small>
          </p>
        )}
        {hasSavedCredential && clearCredential && (
          <p className="credential-clearing" role="status">保存后将删除已保存的密钥。</p>
        )}
        <label className="dialog-field">
          <span>{hasSavedCredential ? '输入或粘贴新密钥即替换' : '密钥'}</span>
          <input
            type="password"
            value={secret}
            aria-label="API Key"
            autoComplete="off"
            placeholder={hasSavedCredential ? '留空则继续使用已保存密钥' : 'sk-…'}
            onChange={event => {
              setSecret(event.target.value);
              if (event.target.value) setClearCredential(false);
            }}
            disabled={saving}
          />
        </label>
        {hasSavedCredential && (
          <button
            type="button"
            className="credential-clear"
            onClick={() => {
              setSecret('');
              setClearCredential(previous => !previous);
            }}
            disabled={saving}
          >
            {clearCredential ? '保留已保存密钥' : '清空并保存 = 删除凭据'}
          </button>
        )}
        {secret.trim() && <p className="credential-draft-note">草稿中的密钥仅在保存前可见，保存后不再回显。</p>}
      </section>

      <section className="provider-discover">
        <div className="provider-discover-head">
          <h4>获取模型与能力</h4>
          <button
            type="button"
            className="discover-button"
            onClick={() => void discover()}
            disabled={discovering || saving || !draft.base_url.trim()}
          >
            {discovering ? '获取中…' : '获取模型与能力'}
          </button>
        </div>
        {discoverError && <p className="dialog-error" role="alert">{discoverError}</p>}
        {discoverWarning && <p className="discover-warning" role="status">{discoverWarning}</p>}
        {discovered.length === 0 && !discoverError && !discoverWarning && (
          <p className="model-empty">尚未获取。服务不支持模型列表时，可手动添加模型。</p>
        )}
      </section>

      <ModelCatalog drafts={models} discovered={discovered} onChange={setModels} onAddManual={addManual} />

      {saveError && <p className="dialog-error" role="alert">{saveError}</p>}
      {saved && !saveError && <p className="save-ok" role="status">已保存</p>}

      <div className="dialog-actions">
        <button type="button" className="dialog-button" onClick={onCancel} disabled={saving}>取消</button>
        <button type="submit" className="dialog-button is-primary" disabled={saving} aria-busy={saving}>
          {saving ? '保存中…' : '保存'}
        </button>
      </div>
    </form>
  );
}