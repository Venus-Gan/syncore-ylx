import {useCallback, useEffect, useRef, useState} from 'react';
import {ApiError, workbenchApi} from '../../api/client';
import type {Profile, Provider, ProviderModel, ProviderPreset} from '../../api/types';
import {ProviderForm, type ProviderFormApi} from './ProviderForm';

interface ProviderSettingsProps {
  open: boolean;
  profile: Profile | null;
  fallbackModel: string;
  onClose: () => void;
  /** 保存/绑定成功后让 App 重拉 bootstrap，刷新左栏与顶部模型显示。 */
  onChanged: () => Promise<void>;
}

type View =
  | {kind: 'list'}
  | {kind: 'create'; preset?: ProviderPreset | null}
  | {kind: 'edit'; provider: Provider};

export function ProviderSettings({open, profile, fallbackModel, onClose, onChanged}: ProviderSettingsProps) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [presets, setPresets] = useState<ProviderPreset[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [view, setView] = useState<View>({kind: 'list'});
  const [bindingError, setBindingError] = useState('');
  const [bindingBusy, setBindingBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [presetOpen, setPresetOpen] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const [providerList, presetList] = await Promise.all([
        workbenchApi.listProviders(),
        workbenchApi.providerPresets(),
      ]);
      setProviders(providerList);
      setPresets(presetList);
    } catch (cause) {
      setLoadError(cause instanceof ApiError ? cause.message : '无法读取 Provider 列表');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setView({kind: 'list'});
    setBindingError('');
    setDeleteError('');
    void load();
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const boundProvider = providers.find(item => item.id === profile?.provider_id) ?? null;

  const bind = async (providerId: string | null, model: string | null) => {
    if (!profile) return;
    setBindingBusy(true);
    setBindingError('');
    try {
      await workbenchApi.updateProfile(profile.id, {provider_id: providerId, model});
      await onChanged();
      await load();
    } catch (cause) {
      setBindingError(cause instanceof ApiError ? cause.message : '绑定失败');
    } finally {
      setBindingBusy(false);
    }
  };

  const remove = async (provider: Provider) => {
    setDeleteError('');
    try {
      await workbenchApi.deleteProvider(provider.id);
      await load();
    } catch (cause) {
      // 被专家使用时后端返回 409，这里必须让用户看到失败，而不是假装删除成功。
      setDeleteError(cause instanceof ApiError ? cause.message : '删除失败');
    }
  };

  const formApi: ProviderFormApi = {
    save: async payload => {
      const body = {
        name: payload.draft.name,
        protocol: payload.draft.protocol,
        base_url: payload.draft.base_url,
        models_path: payload.draft.models_path || null,
        enabled: payload.draft.enabled,
        models: payload.models as ProviderModel[],
      };
      let saved: Provider;
      if (view.kind === 'edit') {
        saved = await workbenchApi.updateProvider(view.provider.id, body);
      } else {
        saved = await workbenchApi.createProvider({
          ...body,
          id: payload.draft.id,
        });
      }
      if (payload.credential) {
        await workbenchApi.setProviderCredential(saved.id, payload.credential);
        saved = {...saved, has_credential: true};
      } else if (payload.clearCredential) {
        await workbenchApi.deleteProviderCredential(saved.id);
        saved = {...saved, has_credential: false, credential_preview: null};
      }
      await load();
      return saved;
    },
    discover: async payload => {
      const result = await workbenchApi.discoverModels(payload);
      return {models: result.models, warning: result.warning ?? null};
    },
  };

  return (
    <div className="settings-backdrop" role="presentation">
      <aside className="settings-drawer" role="dialog" aria-modal="true" aria-label="模型与密钥">
        <header className="settings-head">
          <div>
            <h2>模型与密钥</h2>
            <p>配置模型服务与 API Key，并绑定当前专家使用的模型。</p>
          </div>
          <button type="button" className="settings-close" ref={closeRef} onClick={onClose} aria-label="关闭模型与密钥">
            关闭
          </button>
        </header>

        <div className="settings-body">
          <section className="binding-summary" aria-label="当前专家绑定">
            <h3>当前专家绑定</h3>
            {profile ? (
              <dl className="binding-list">
                <div>
                  <dt>专家</dt>
                  <dd>{profile.name}</dd>
                </div>
                <div>
                  <dt>Provider</dt>
                  <dd>{boundProvider ? boundProvider.name : '未绑定（使用环境默认）'}</dd>
                </div>
                <div>
                  <dt>模型</dt>
                  <dd>{profile.model || fallbackModel}</dd>
                </div>
              </dl>
            ) : (
              <p className="model-empty">当前工作区没有默认专家。</p>
            )}
            {profile && boundProvider && (
              <div className="binding-actions">
                <label className="dialog-field">
                  <span>切换模型</span>
                  <select
                    aria-label="切换模型"
                    value={profile.model}
                    disabled={bindingBusy}
                    onChange={event => void bind(boundProvider.id, event.target.value)}
                  >
                    {boundProvider.models?.map(model => (
                      <option key={model.id} value={model.id}>{model.display_name || model.id}</option>
                    ))}
                    {!boundProvider.models?.some(model => model.id === profile.model) && (
                      <option value={profile.model}>{profile.model}</option>
                    )}
                  </select>
                </label>
                <button type="button" className="dialog-button" onClick={() => void bind(null, null)} disabled={bindingBusy}>
                  清除绑定
                </button>
              </div>
            )}
            {bindingError && <p className="dialog-error" role="alert">{bindingError}</p>}
          </section>

          {view.kind === 'list' ? (
            <section className="provider-list" aria-label="Provider 列表">
              <div className="provider-list-head">
                <h3>Provider</h3>
                <button type="button" className="dialog-button is-primary" onClick={() => setView({kind: 'create', preset: null})}>
                  添加自定义服务
                </button>
              </div>
              {loading && <p className="model-empty">正在读取…</p>}
              {loadError && <p className="dialog-error" role="alert">{loadError}</p>}
              {!loading && !loadError && providers.length === 0 && (
                <p className="model-empty">还没有已保存的 Provider。添加自定义服务或从预设开始。</p>
              )}
              {deleteError && <p className="dialog-error" role="alert">{deleteError}</p>}
              <ul className="provider-cards">
                {providers.map(provider => (
                  <li key={provider.id} className="provider-card">
                    <div className="provider-card-main">
                      <strong>{provider.name}</strong>
                      <small>{provider.protocol} · {provider.base_url}</small>
                      <span className="provider-card-meta">
                        {provider.has_credential ? '已保存密钥 ' + (provider.credential_preview ?? '') : '未保存密钥'} · {provider.models?.length ?? 0} 个模型
                        {profile?.provider_id === provider.id ? ' · 当前专家使用中' : ''}
                      </span>
                    </div>
                    <div className="provider-card-actions">
                      <button type="button" className="dialog-button" onClick={() => setView({kind: 'edit', provider})}>编辑</button>
                      {profile?.provider_id !== provider.id && (
                        <button
                          type="button"
                          className="dialog-button is-primary"
                          onClick={() => void bind(provider.id, provider.models?.[0]?.id ?? null)}
                          disabled={bindingBusy || !provider.models?.length}
                          title={provider.models?.length ? undefined : '先添加模型再绑定'}
                        >
                          {provider.models?.length ? '绑定到当前专家' : '先添加模型'}
                        </button>
                      )}
                      <button type="button" className="dialog-button is-danger" onClick={() => void remove(provider)}>删除</button>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="preset-entry">
                <button type="button" className="preset-toggle" aria-expanded={presetOpen} onClick={() => setPresetOpen(previous => !previous)}>
                  从预设添加
                </button>
                {presetOpen && (
                  <ul className="preset-list">
                    {presets.map(preset => (
                      <li key={preset.id}>
                        <button type="button" onClick={() => setView({kind: 'create', preset})}>
                          <strong>{preset.name}</strong>
                          <small>{preset.protocol} · {preset.base_url}</small>
                        </button>
                      </li>
                    ))}
                    {presets.length === 0 && <li className="model-empty">没有可用预设。</li>}
                  </ul>
                )}
              </div>
            </section>
          ) : (
            <section className="provider-editor" aria-label={view.kind === 'edit' ? '编辑 Provider' : '添加 Provider'}>
              <h3>{view.kind === 'edit' ? '编辑 ' + view.provider.name : '添加自定义服务'}</h3>
              <ProviderForm
                initial={view.kind === 'edit' ? view.provider : null}
                preset={view.kind === 'create' ? view.preset ?? null : null}
                api={formApi}
                onCancel={() => setView({kind: 'list'})}
                onDone={() => {
                  setView({kind: 'list'});
                  void onChanged();
                }}
              />
            </section>
          )}
        </div>
      </aside>
    </div>
  );
}