import {ChevronDown, ChevronRight} from 'lucide-react';
import {useState} from 'react';
import type {ProviderModel} from '../../api/types';

export interface ModelDraft extends ProviderModel {
  /** 本地标记：三项元数据是否被手工改过；重新获取时不覆盖。 */
  manualFields: string[];
  /** 获取列表里存在、当前被勾选（仅编辑态用）。 */
  selected: boolean;
}

export interface DiscoveredItem {
  id: string;
  display_name: string;
  context_window?: number;
  max_output_tokens?: number;
  application_context_window?: number;
  application_max_output_tokens?: number;
  input_modalities?: readonly string[];
  thinking?: boolean | null;
  metadata_source?: ProviderModel['metadata_source'];
  fetched_at?: string | null;
}

const MODALITIES = ['text', 'image', 'audio', 'video'];

export function newModelDraft(id: string, displayName = id, source: ProviderModel['metadata_source'] = 'manual'): ModelDraft {
  return {
    id,
    display_name: displayName,
    context_window: 0,
    max_output_tokens: 0,
    application_context_window: 0,
    application_max_output_tokens: 0,
    input_modalities: source === 'manual' ? ['text'] : [],
    thinking: null,
    metadata_source: source,
    fetched_at: null,
    manualFields: [],
    selected: true,
  };
}

/** 把发现结果带入草稿；手工字段由调用方保留。 */
export function fromDiscovered(item: DiscoveredItem): ModelDraft {
  return {
    ...newModelDraft(item.id, item.display_name, 'discovered'),
    context_window: item.context_window ?? 0,
    max_output_tokens: item.max_output_tokens ?? 0,
    application_context_window: item.application_context_window ?? 0,
    application_max_output_tokens: item.application_max_output_tokens ?? 0,
    input_modalities: [...(item.input_modalities ?? [])],
    thinking: item.thinking ?? null,
    metadata_source: item.metadata_source ?? 'discovered',
    fetched_at: item.fetched_at ?? null,
  };
}

/** 旧草稿可能缺字段；统一补齐，避免渲染时出现 undefined。 */
export function normalizeDraft(value: Partial<ModelDraft> & {id: string}): ModelDraft {
  return {
    id: value.id,
    display_name: value.display_name ?? value.id,
    context_window: value.context_window ?? 0,
    max_output_tokens: value.max_output_tokens ?? 0,
    application_context_window: value.application_context_window ?? 0,
    application_max_output_tokens: value.application_max_output_tokens ?? 0,
    input_modalities: value.input_modalities ?? [],
    thinking: value.thinking ?? null,
    metadata_source: value.metadata_source ?? 'manual',
    fetched_at: value.fetched_at ?? null,
    manualFields: value.manualFields ?? [],
    selected: value.selected ?? true,
  };
}

export function toProviderModel(draft: ModelDraft): ProviderModel {
  return {
    id: draft.id,
    display_name: draft.display_name,
    context_window: draft.context_window,
    max_output_tokens: draft.max_output_tokens,
    application_context_window: draft.application_context_window,
    application_max_output_tokens: draft.application_max_output_tokens,
    input_modalities: draft.input_modalities,
    thinking: draft.thinking ?? null,
    metadata_source: draft.manualFields.length > 0 ? 'manual' : draft.metadata_source,
    fetched_at: draft.fetched_at ?? null,
  };
}

interface ModelRowProps {
  draft: ModelDraft;
  onChange: (next: ModelDraft) => void;
}

function ModelRow({draft, onChange}: ModelRowProps) {
  const [open, setOpen] = useState(false);
  const patchManual = (field: string, next: Partial<ModelDraft>) => {
    onChange({
      ...draft,
      ...next,
      manualFields: draft.manualFields.includes(field) ? draft.manualFields : [...draft.manualFields, field],
    });
  };
  const toggleModality = (modality: string) => {
    const current = draft.input_modalities ?? [];
    const next = current.includes(modality) ? current.filter(item => item !== modality) : [...current, modality];
    patchManual('input_modalities', {input_modalities: next});
  };
  return (
    <li className="model-row">
      <div className="model-row-head">
        <button
          type="button"
          className="model-row-toggle"
          aria-expanded={open}
          aria-label={'展开「' + draft.id + '」的参数'}
          onClick={() => setOpen(previous => !previous)}
        >
          {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
        </button>
        <span className="model-row-id" title={draft.id}>{draft.display_name || draft.id}</span>
        {draft.manualFields.length > 0 ? (
          <span className="model-tag is-manual">手动</span>
        ) : (
          <span className="model-tag">{draft.metadata_source === 'discovered' ? '已获取' : draft.metadata_source === 'preset' ? '预设' : '手动'}</span>
        )}
        {draft.manualFields.length > 0 && draft.metadata_source !== 'manual' && (
          <span className="model-tag is-manual">已改 {draft.manualFields.length} 项</span>
        )}
        {(draft.context_window === 0 || draft.max_output_tokens === 0) && <span className="model-tag">上限未知</span>}
        {(draft.input_modalities ?? []).length === 0 && <span className="model-tag">输入能力未知</span>}
        <button
          type="button"
          className="model-row-remove"
          aria-label={'移除模型「' + draft.id + '」'}
          onClick={() => onChange({...draft, selected: false})}
        >
          移除
        </button>
      </div>
      {open && (
        <div className="model-row-body">
          <label className="model-field">
            <span>显示名</span>
            <input
              value={draft.display_name}
              aria-label={'模型「' + draft.id + '」显示名'}
              onChange={event => onChange({...draft, display_name: event.target.value})}
            />
          </label>
          <label className="model-field">
            <span>上下文窗口</span>
            <input
              type="number"
              min={0}
              value={draft.context_window === 0 ? '' : draft.context_window}
              placeholder="未知"
              aria-label={'模型「' + draft.id + '」上下文窗口'}
              onChange={event => patchManual('context_window', {context_window: Math.max(0, Number(event.target.value) || 0)})}
            />
          </label>
          <label className="model-field">
            <span>最大输出</span>
            <input
              type="number"
              min={0}
              value={draft.max_output_tokens === 0 ? '' : draft.max_output_tokens}
              placeholder="未知"
              aria-label={'模型「' + draft.id + '」最大输出'}
              onChange={event => patchManual('max_output_tokens', {max_output_tokens: Math.max(0, Number(event.target.value) || 0)})}
            />
          </label>
          <label className="model-field">
            <span>思考</span>
            <select
              value={draft.thinking === null || draft.thinking === undefined ? 'auto' : String(draft.thinking)}
              aria-label={'模型「' + draft.id + '」思考'}
              onChange={event => patchManual('thinking', {
                thinking: event.target.value === 'auto' ? null : event.target.value === 'true',
              })}
            >
              <option value="auto">未知（跟随服务）</option>
              <option value="true">开启</option>
              <option value="false">关闭</option>
            </select>
          </label>
          <fieldset className="model-modalities">
            <legend>输入类型</legend>
            {MODALITIES.map(modality => (
              <label key={modality} className="model-modality">
                <input
                  type="checkbox"
                  checked={(draft.input_modalities ?? []).includes(modality)}
                  aria-label={'模型「' + draft.id + '」输入类型 ' + modality}
                  onChange={() => toggleModality(modality)}
                />
                <span>{modality}</span>
              </label>
            ))}
          </fieldset>
        </div>
      )}
    </li>
  );
}

interface ModelCatalogProps {
  drafts: ModelDraft[];
  discovered: readonly DiscoveredItem[];
  onChange: (next: ModelDraft[]) => void;
  onAddManual: (modelId: string) => void;
}

/** 模型目录：已配置项可展开编辑；获取到的模型可搜索勾选；未列出的已配置模型始终保留。 */
export function ModelCatalog({drafts, discovered, onChange, onAddManual}: ModelCatalogProps) {
  const [query, setQuery] = useState('');
  const [manualId, setManualId] = useState('');
  const filtered = discovered.filter(item => {
    const text = (item.id + ' ' + item.display_name).toLowerCase();
    return text.includes(query.trim().toLowerCase());
  });
  const configured = drafts.filter(draft => draft.selected);
  const update = (next: ModelDraft) => onChange(drafts.map(draft => (draft.id === next.id ? next : draft)));
  const toggleDiscovered = (id: string, displayName: string) => {
    const existing = drafts.find(draft => draft.id === id);
    if (existing) update({...existing, selected: !existing.selected});
    else onChange([...drafts, {...fromDiscovered({id, display_name: displayName}), selected: true}]);
  };
  return (
    <div className="model-catalog">
      <div className="model-catalog-head">
        <h4>模型目录</h4>
        <span className="model-count">已配置 {configured.length} 个</span>
      </div>
      {configured.length === 0 ? (
        <p className="model-empty">还没有模型。获取可用模型，或手动添加模型 ID。</p>
      ) : (
        <ul className="model-list">
          {configured.map(draft => (
            <ModelRow key={draft.id} draft={draft} onChange={update} />
          ))}
        </ul>
      )}
      {discovered.length > 0 && (
        <div className="model-discovered">
          <label className="model-search">
            <span>搜索获取到的模型</span>
            <input
              value={query}
              placeholder="按模型 ID 或显示名过滤"
              aria-label="搜索获取到的模型"
              onChange={event => setQuery(event.target.value)}
            />
          </label>
          <ul className="model-discovered-list">
            {filtered.map(item => {
              const existing = drafts.find(draft => draft.id === item.id);
              return (
                <li key={item.id}>
                  <label className="model-discovered-item">
                    <input
                      type="checkbox"
                      checked={Boolean(existing?.selected)}
                      aria-label={'选择模型「' + item.id + '」'}
                      onChange={() => toggleDiscovered(item.id, item.display_name)}
                    />
                    <span title={item.id}>{item.display_name}</span>
                    <small>{item.id}</small>
                  </label>
                </li>
              );
            })}
            {filtered.length === 0 && <li className="model-empty">没有匹配的模型。</li>}
          </ul>
        </div>
      )}
      <div className="model-manual">
        <label className="model-search">
          <span>手动添加模型 ID</span>
          <input
            value={manualId}
            placeholder="例如 gpt-4.1-mini"
            aria-label="手动添加模型 ID"
            onChange={event => setManualId(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter') {
                event.preventDefault();
                if (manualId.trim()) onAddManual(manualId.trim());
                setManualId('');
              }
            }}
          />
        </label>
        <button
          type="button"
          className="model-manual-add"
          disabled={!manualId.trim()}
          onClick={() => {
            onAddManual(manualId.trim());
            setManualId('');
          }}
        >
          添加
        </button>
      </div>
    </div>
  );
}