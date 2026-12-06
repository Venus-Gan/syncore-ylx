import {useCallback, useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {ApiError, workbenchApi} from '../../api/client';
import type {Provider, ProviderModel, ProviderPreset, SecretStoreStatus} from '../../api/types';
import {ProviderForm, type ProviderFormApi} from './ProviderForm';
import {useModalA11y} from '../../components/useModalA11y';

interface ProviderSettingsProps {
  open: boolean;
  onClose: () => void;
  /** 保存成功后让 App 重拉 Provider 与当前模型。 */
  onChanged: () => Promise<void>;
}

type View =
  | {kind: 'list'}
  | {kind: 'create'; preset?: ProviderPreset | null}
  | {kind: 'edit'; provider: Provider};

export function ProviderSettings({open, onClose, onChanged}: ProviderSettingsProps) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [presets, setPresets] = useState<ProviderPreset[]>([]);
  const [secretStore, setSecretStore] = useState<SecretStoreStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [view, setView] = useState<View>({kind: 'list'});
  const [deleteError, setDeleteError] = useState('');
  const [presetOpen, setPresetOpen] = useState(false);
  const panelRef = useRef<HTMLElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const [providerList, presetList, secretStoreStatus] = await Promise.all([
        workbenchApi.listProviders(),
        workbenchApi.providerPresets(),
        workbenchApi.secretStoreStatus(),
      ]);
      setProviders(providerList);
      setPresets(presetList);
      setSecretStore(secretStoreStatus);
    } catch (cause) {
      setLoadError(cause instanceof ApiError ? cause.message : '无法读取 Provider 列表');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setView({kind: 'list'});
    setDeleteError('');
    void load();
  }, [open, load]);

  useModalA11y(panelRef, onClose, {active: open});

  if (!open) return null;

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
        saved = {...saved, secret_configured: true};
      } else if (payload.clearCredential) {
        await workbenchApi.deleteProviderCredential(saved.id);
        saved = {...saved, secret_configured: false};
      }
      await load();
      return saved;
    },
    discover: async payload => {
      const result = await workbenchApi.discoverModels(payload);
      return {models: result.models, warning: result.warning ?? null};
    },
  };

  return createPortal(
    <div className="settings-backdrop" role="presentation">
      <aside className="settings-drawer" role="dialog" aria-modal="true" aria-label="模型与密钥" tabIndex={-1} ref={panelRef}>
        <header className="settings-head">
          <div>
            <h2>模型与密钥</h2>
            <p>配置模型服务、API Key 和模型目录；在主对话输入区选择具体模型。</p>
          </div>
          <button type="button" className="settings-close" onClick={onClose} aria-label="关闭模型与密钥">
            关闭
          </button>
        </header>

        <div className="settings-body">
          {secretStore?.warning && (
            <p className="dialog-warning" role="note">{secretStore.warning}</p>
          )}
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
                        {provider.secret_configured ? '已保存密钥' : '未保存密钥'} · {provider.models?.length ?? 0} 个模型
                      </span>
                    </div>
                    <div className="provider-card-actions">
                      <button type="button" className="dialog-button" onClick={() => setView({kind: 'edit', provider})}>编辑</button>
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
    </div>,
    document.body,
  );
}