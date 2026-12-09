import {Plus, ServerCog} from 'lucide-react';
import {useCallback, useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {ApiError, workbenchApi} from '../../api/client';
import type {Provider, ProviderModel, ProviderPreset, SecretStoreStatus} from '../../api/types';
import {ProviderForm, type ProviderFormApi} from './ProviderForm';
import {providerIcon, providerIconFor} from './providerIcons';
import {useModalA11y} from '../../components/useModalA11y';

interface ProviderSettingsProps {
  open: boolean;
  onClose: () => void;
  /** 保存成功后让 App 重拉 Provider 与当前模型。 */
  onChanged: () => Promise<void>;
  /** 设置页使用：不渲染 portal、遮罩和抽屉壳。 */
  inline?: boolean;
}

type View =
  | {kind: 'list'}
  | {kind: 'create'; preset?: ProviderPreset | null}
  | {kind: 'edit'; provider: Provider};

export function ProviderSettings({open, onClose, onChanged, inline = false}: ProviderSettingsProps) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [presets, setPresets] = useState<ProviderPreset[]>([]);
  const [secretStore, setSecretStore] = useState<SecretStoreStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [view, setView] = useState<View>({kind: 'list'});
  const [savedNotice, setSavedNotice] = useState<Provider | null>(null);
  const [deleteError, setDeleteError] = useState('');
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

  const changeView = (next: View) => {
    setSavedNotice(null);
    setView(next);
  };

  useEffect(() => {
    if (!open) return;
    changeView({kind: 'list'});
    setDeleteError('');
    void load();
  }, [open, load]);

  useModalA11y(panelRef, onClose, {active: open && !inline});

  if (!open) return null;

  const remove = async (provider: Provider) => {
    setDeleteError('');
    try {
      await workbenchApi.deleteProvider(provider.id);
      await load();
    } catch (cause) {
      // 该 Provider 仍有活动 Run 时后端返回 409，必须让用户看到失败。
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

  const list = (
    <section className="provider-list" aria-label="Provider 列表">
      <div className="provider-list-head">
        <h3>模型服务</h3>
        <button type="button" className="dialog-button is-primary" onClick={() => changeView({kind: 'create', preset: null})}>
          添加 Provider
        </button>
      </div>
      {loading && <p className="model-empty">正在读取…</p>}
      {loadError && <p className="dialog-error" role="alert">{loadError}</p>}
      {!loading && !loadError && providers.length === 0 && (
        <p className="model-empty">还没有已保存的 Provider。点击“添加 Provider”，在同一个入口选择预设或自定义服务。</p>
      )}
      {deleteError && <p className="dialog-error" role="alert">{deleteError}</p>}
      <ul className="provider-cards">
        {providers.map(provider => (
          <li key={provider.id} className={'provider-card' + (view.kind === 'edit' && view.provider.id === provider.id ? ' is-selected' : '')}>
            <span className={'provider-card-icon' + (providerIconFor(provider) ? '' : ' is-letter')} aria-hidden="true">
              {providerIconFor(provider)
                ? <img src={providerIconFor(provider) ?? undefined} alt="" />
                : (provider.name || provider.id).slice(0, 1).toUpperCase()}
            </span>
            <div className="provider-card-main">
              <strong>{provider.name}</strong>
              <small>{provider.protocol} · {provider.base_url}</small>
              <span className="provider-card-meta">
                {provider.secret_configured ? '已保存密钥' : '未保存密钥'} · {provider.models?.length ?? 0} 个模型
              </span>
            </div>
            <div className="provider-card-actions">
              <button type="button" className="dialog-button" onClick={() => changeView({kind: 'edit', provider})}>编辑</button>
              <button type="button" className="dialog-button is-danger" onClick={() => void remove(provider)}>删除</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );

  const templatePicker = view.kind !== 'create' ? null : (
    <div className="provider-template-picker" aria-label="服务模板">
      <div className="provider-template-heading">
        <strong>选择服务模板</strong>
        <span>预设只填协议和端点，所有字段仍可修改</span>
      </div>
      <div className="provider-template-grid">
        <button
          type="button"
          className={'provider-template' + (view.preset ? '' : ' is-selected')}
          aria-pressed={!view.preset}
          onClick={() => changeView({kind: 'create', preset: null})}
        >
          <span className="preset-icon is-letter" aria-hidden="true"><Plus size={16} /></span>
          <span className="preset-copy"><strong>自定义服务</strong><small>OpenAI / Anthropic 兼容</small></span>
        </button>
        {presets.map(preset => {
          const icon = providerIcon(preset.icon);
          return (
            <button
              type="button"
              key={preset.id}
              className={'provider-template' + (view.preset?.id === preset.id ? ' is-selected' : '')}
              aria-pressed={view.preset?.id === preset.id}
              onClick={() => changeView({kind: 'create', preset})}
            >
              <span className={'preset-icon' + (icon ? '' : ' is-letter')} aria-hidden="true">
                {icon ? <img src={icon} alt="" /> : preset.name.slice(0, 1)}
              </span>
              <span className="preset-copy"><strong>{preset.name}</strong><small>{preset.protocol}</small></span>
            </button>
          );
        })}
      </div>
      {presets.length === 0 && <p className="model-empty">当前没有可用预设，可直接使用自定义服务。</p>}
    </div>
  );

  const editor = view.kind === 'list' ? null : (
    <section className="provider-editor" aria-label={view.kind === 'edit' ? '编辑 Provider' : '添加 Provider'}>
      <div className="provider-editor-head">
        <div>
          <h3>{view.kind === 'edit' ? '编辑 ' + view.provider.name : '添加 Provider'}</h3>
          <p>{view.kind === 'edit' ? '修改连接与模型能力；保存后立即影响后续运行。' : '先选模板，再修改任何字段；密钥、模型发现与能力校准仍需真实完成。'}</p>
        </div>
        <button type="button" className="dialog-button" onClick={() => changeView({kind: 'list'})}>返回列表</button>
      </div>
      {templatePicker}
      {savedNotice && (
        <div className="provider-save-success" role="status">
          <span>已保存 {savedNotice.name}，可返回对话并选择模型。</span>
          <button type="button" className="dialog-button is-primary" onClick={onClose}>返回对话并选择模型</button>
        </div>
      )}
      <ProviderForm
        key={view.kind === 'edit' ? 'edit:' + view.provider.id : 'create:' + (view.preset?.id ?? 'custom')}
        initial={view.kind === 'edit' ? view.provider : null}
        preset={view.kind === 'create' ? view.preset ?? null : null}
        api={formApi}
        onCancel={() => changeView({kind: 'list'})}
        onDone={saved => {
          setSavedNotice(saved);
          setView({kind: 'edit', provider: saved});
          void onChanged();
        }}
      />
    </section>
  );

  const landing = (
    <div className="provider-detail-empty">
      <span className="provider-detail-icon"><ServerCog size={25} aria-hidden="true" /></span>
      <h3>选择一个 Provider</h3>
      <p>从左侧选择已连接服务，或点击“添加 Provider”，在同一入口选择预设或自定义服务。</p>
      <div className="provider-detail-stats">
        <span><b>{providers.length}</b> 个服务</span>
        <span><b>{providers.reduce((count, provider) => count + (provider.models?.length ?? 0), 0)}</b> 个模型</span>
        <span><b>{presets.length}</b> 个预设</span>
      </div>
    </div>
  );

  if (inline) {
    return (
      <section className="settings-inline" aria-label="模型与密钥" tabIndex={-1} ref={panelRef}>
        {secretStore?.warning && <p className="dialog-warning" role="note">{secretStore.warning}</p>}
        <div className="provider-master-detail">
          <aside className="provider-master">{list}</aside>
          <section className="provider-detail">{editor ?? landing}</section>
        </div>
      </section>
    );
  }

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
          {secretStore?.warning && <p className="dialog-warning" role="note">{secretStore.warning}</p>}
          {view.kind === 'list' ? list : editor}
        </div>
      </aside>
    </div>,
    document.body,
  );
}
