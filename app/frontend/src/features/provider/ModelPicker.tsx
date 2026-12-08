import {Check, ChevronDown, Cpu, Search, Settings2} from 'lucide-react';
import {useEffect, useMemo, useRef, useState} from 'react';
import type {Provider} from '../../api/types';

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

interface ModelPickerProps {
  providers: readonly Provider[];
  providerId: string | null;
  model: string;
  thinking: boolean | null;
  reasoningLevel: string | null;
  busy: boolean;
  allowModelWithoutProvider?: boolean;
  onSelect: (providerId: string, model: string) => Promise<void>;
  onThinking: (thinking: boolean | null) => Promise<void>;
  onReasoningLevel: (level: string | null) => Promise<void>;
  onOpenSettings: () => void;
}

const THINKING: Array<{value: boolean | null; label: string}> = [
  {value: null, label: '自动'},
  {value: true, label: '开启'},
  {value: false, label: '关闭'},
];

export function ModelPicker({
  providers,
  providerId,
  model,
  thinking,
  reasoningLevel,
  busy,
  allowModelWithoutProvider = false,
  onSelect,
  onThinking,
  onReasoningLevel,
  onOpenSettings,
}: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const root = useRef<HTMLDivElement>(null);
  const availableProviders: readonly Provider[] = Array.isArray(providers) ? providers : [];
  const currentProvider = availableProviders.find(provider => provider.id === providerId) ?? null;
  const usableProvider = currentProvider && currentProvider.enabled && currentProvider.secret_configured
    ? currentProvider
    : null;
  const triggerLabel = usableProvider
    ? usableProvider.name + ' / ' + model
    : allowModelWithoutProvider && model
      ? model
      : '未选择模型';
  const canConfigureThinking = Boolean(usableProvider && model);
  const currentModel = usableProvider?.models?.find(item => item.id === model) ?? null;
  const reasoningLevels = currentModel?.reasoning_levels ?? [];
  const effectiveReasoningLevel = reasoningLevel ?? currentModel?.default_reasoning_level ?? '';
  const models = useMemo(
    () =>
      availableProviders
        .filter(provider => provider.enabled && provider.secret_configured)
        .map(provider => ({
          provider,
          models: (provider.models ?? []).filter(item => {
            const text = (item.id + ' ' + item.display_name).toLowerCase();
            return text.includes(query.trim().toLowerCase());
          }),
        }))
        .filter(group => group.models.length > 0),
    [availableProviders, query],
  );

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const choose = (nextProvider: Provider, nextModel: string) => {
    void onSelect(nextProvider.id, nextModel).then(() => setOpen(false)).catch(() => undefined);
  };

  return (
    <div className="model-picker" ref={root}>
      <button
        type="button"
        className={cx('model-picker-trigger', open && 'is-open')}
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={busy}
        onClick={() => setOpen(previous => !previous)}
      >
        <Cpu size={14} aria-hidden="true" />
        <span>{triggerLabel}</span>
        <ChevronDown size={13} aria-hidden="true" />
      </button>
      {open && (
        <div className="model-picker-panel" role="dialog" aria-label="选择模型">
          <div className="model-picker-head">
            <strong>模型</strong>
            <button type="button" className="model-picker-settings" onClick={() => { setOpen(false); onOpenSettings(); }}>
              <Settings2 size={13} /> 配置服务
            </button>
          </div>
          <label className="model-picker-search">
            <Search size={13} aria-hidden="true" />
            <input
              value={query}
              autoFocus
              aria-label="搜索模型"
              placeholder="搜索模型"
              onChange={event => setQuery(event.target.value)}
            />
          </label>
          <div className="model-picker-thinking">
            <span>{reasoningLevels.length ? 'Reasoning' : '思考'}</span>
            {reasoningLevels.length ? (
              <select
                aria-label="Reasoning 档位"
                value={effectiveReasoningLevel}
                disabled={busy || !canConfigureThinking}
                onChange={event => {
                  void onReasoningLevel(event.target.value || null).catch(() => undefined);
                }}
              >
                <option value="">自动</option>
                {reasoningLevels.map(level => <option key={level} value={level}>{level}</option>)}
              </select>
            ) : (
              <div role="group" aria-label="思考模式">
                {THINKING.map(option => (
                  <button
                    key={String(option.value)}
                    type="button"
                    className={cx(thinking === option.value && 'is-selected')}
                    aria-pressed={thinking === option.value}
                    disabled={busy || !canConfigureThinking}
                    title={canConfigureThinking ? undefined : '先选择模型'}
                    onClick={() => {
                      void onThinking(option.value).catch(() => undefined);
                    }}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            )}
          </div>
          <div className="model-picker-list">
            {models.length === 0 && (
              <div className="model-picker-empty">
                <p>还没有可用模型。</p>
                <button type="button" onClick={() => { setOpen(false); onOpenSettings(); }}>配置模型服务</button>
              </div>
            )}
            {models.map(group => (
              <section key={group.provider.id} aria-label={group.provider.name}>
                <div className="model-picker-provider">{group.provider.name}</div>
                {group.models.map(item => {
                  const selected = group.provider.id === providerId && item.id === model;
                  return (
                    <button
                      key={group.provider.id + '/' + item.id}
                      type="button"
                      className={cx('model-picker-item', selected && 'is-selected')}
                      onClick={() => choose(group.provider, item.id)}
                    >
                      <span>
                        <strong>{item.display_name || item.id}</strong>
                        <small>{item.id}</small>
                      </span>
                      {selected && <Check size={14} aria-hidden="true" />}
                    </button>
                  );
                })}
              </section>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}