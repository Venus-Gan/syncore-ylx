import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {ProviderSettings} from './ProviderSettings';
import type {Profile, Provider, ProviderPreset} from '../../api/types';

const profile: Profile = {
  id: 'profile-1',
  workspace_id: 'workspace-1',
  kind: 'default',
  name: 'Syncore Studio',
  provider_id: null,
  model: 'deepseek-chat',
  prompt: 'test',
  workspace: '/tmp/workspace',
  agent_home: '/tmp/data/agents/profile-1',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function provider(overrides: Partial<Provider> = {}): Provider {
  return {
    id: 'local-fake',
    name: '本地假服务',
    protocol: 'openai-chat',
    base_url: 'http://127.0.0.1:9/v1',
    models_path: null,
    default_headers: {},
    enabled: true,
    has_credential: false,
    credential_preview: null,
    models: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const preset: ProviderPreset = {
  id: 'deepseek',
  name: 'DeepSeek',
  protocol: 'openai-chat',
  base_url: 'https://api.deepseek.com',
  models_path: null,
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}});
}

function errorResponse(status: number, code: string, message: string) {
  return new Response(JSON.stringify({error: {code, message, details: {}}}), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

type Call = {url: string; method: string; body: unknown};

function router(handlers: Array<(call: Call) => Response | Promise<Response>>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const call: Call = {url, method: init?.method ?? 'GET', body: init?.body ? JSON.parse(String(init.body)) : undefined};
    calls.push(call);
    const handler = handlers[calls.length - 1];
    if (!handler) throw new Error('unexpected request ' + url);
    return handler(call);
  });
  vi.stubGlobal('fetch', fetchMock);
  return calls;
}

let onChanged: () => Promise<void>;

beforeEach(() => {
  onChanged = vi.fn(async () => undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function openDrawer() {
  render(
    <ProviderSettings open profile={profile} fallbackModel="deepseek-chat" onClose={() => undefined} onChanged={onChanged} />,
  );
  return screen.findByRole('dialog', {name: '模型与密钥'});
}

describe('ProviderSettings', () => {
  it('creates a provider from a custom service and never shows the secret back', async () => {
    const saved = provider({has_credential: true, credential_preview: 'sk-…9f2a'});
    const calls = router([
      () => jsonResponse([]),
      () => jsonResponse([preset]),
      () => jsonResponse(saved, 201),
      () => jsonResponse({has_credential: true, preview: 'sk-…9f2a'}),
      () => jsonResponse([saved]),
      () => jsonResponse([preset]),
    ]);
    const drawer = await openDrawer();

    fireEvent.click(within(drawer).getByRole('button', {name: '添加自定义服务'}));
    fireEvent.change(within(drawer).getByLabelText('显示名'), {target: {value: '本地假服务'}});
    fireEvent.change(within(drawer).getByLabelText('Base URL'), {target: {value: 'http://127.0.0.1:9/v1'}});
    fireEvent.change(within(drawer).getByLabelText('API Key'), {target: {value: 'sk-secret-value'}});
    fireEvent.click(within(drawer).getByRole('button', {name: '保存'}));

    await waitFor(() => expect(calls.length).toBe(6));
    expect(calls[2]).toMatchObject({
      url: '/api/workbench/providers',
      method: 'POST',
      body: {name: '本地假服务', protocol: 'openai-chat', base_url: 'http://127.0.0.1:9/v1', enabled: true},
    });
    // 密钥单独走凭据接口，绝不出现在创建请求体里。
    expect(JSON.stringify(calls[2].body)).not.toContain('sk-secret-value');
    expect(calls[3]).toMatchObject({
      url: '/api/workbench/providers/local-fake/credential',
      method: 'PUT',
      body: {secret: 'sk-secret-value'},
    });
    expect(await within(drawer).findByText(/已保存密钥/)).toBeInTheDocument();

    // 保存后只能看到脱敏预览，密钥不回显、不可复制。
    fireEvent.click(within(drawer).getByRole('button', {name: '编辑'}));
    expect(within(drawer).getByText('使用已保存密钥')).toBeInTheDocument();
    expect(within(drawer).getByText('sk-…9f2a')).toBeInTheDocument();
    expect((within(drawer).getByLabelText('API Key') as HTMLInputElement).value).toBe('');
    expect((within(drawer).getByLabelText('API Key') as HTMLInputElement).type).toBe('password');
    expect(drawer.textContent).not.toContain('sk-secret-value');
  });

  it('keeps the API key write-only and deletes the credential only when cleared', async () => {
    const saved = provider({has_credential: true, credential_preview: 'sk-…1111'});
    const calls = router([
      () => jsonResponse([saved]),
      () => jsonResponse([preset]),
      () => jsonResponse(saved),
      () => jsonResponse({has_credential: false, preview: null}),
      () => jsonResponse([provider()]),
      () => jsonResponse([preset]),
    ]);
    const drawer = await openDrawer();
    fireEvent.click(await within(drawer).findByRole('button', {name: '编辑'}));

    const keyInput = within(drawer).getByLabelText('API Key') as HTMLInputElement;
    expect(keyInput.type).toBe('password');
    expect(keyInput.value).toBe('');
    expect(within(drawer).getByText('sk-…1111')).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', {name: '清空并保存 = 删除凭据'}));
    expect(within(drawer).getByRole('status')).toHaveTextContent('保存后将删除已保存的密钥');
    fireEvent.click(within(drawer).getByRole('button', {name: '保存'}));

    await waitFor(() => expect(calls.length).toBe(6));
    expect(calls[2]).toMatchObject({url: '/api/workbench/providers/local-fake', method: 'PATCH'});
    expect(calls[3]).toMatchObject({
      url: '/api/workbench/providers/local-fake/credential',
      method: 'DELETE',
    });
  });

  it('edits model metadata manually, marks it manual and refuses to overwrite on re-discovery', async () => {
    const discovered = provider({
      models: [
        {
          id: 'model-a',
          display_name: 'Model A',
          context_window: 0,
          max_output_tokens: 0,
          input_modalities: ['text'],
          metadata_source: 'discovered',
          fetched_at: null,
        },
      ],
    });
    const calls = router([
      () => jsonResponse([discovered]),
      () => jsonResponse([preset]),
      // 重新获取：返回的元数据不同，但手工改过的字段不能被覆盖。
      () => jsonResponse({models: [{id: 'model-a', display_name: 'Model A Remote'}], warning: null}),
      () => jsonResponse(discovered),
    ]);
    const drawer = await openDrawer();
    fireEvent.click(await within(drawer).findByRole('button', {name: '编辑'}));

    fireEvent.click(within(drawer).getByRole('button', {name: '展开「model-a」的参数'}));
    fireEvent.change(within(drawer).getByLabelText('模型「model-a」上下文窗口'), {target: {value: '128000'}});
    expect(within(drawer).getByText('手动')).toBeInTheDocument();
    expect(within(drawer).getByText('已改 1 项')).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', {name: '获取可用模型'}));
    await waitFor(() => expect(calls.length).toBe(3));
    expect(calls[2]).toMatchObject({url: '/api/workbench/providers/discover-models', method: 'POST'});
    expect(await within(drawer).findByLabelText('模型「model-a」上下文窗口')).toHaveValue(128000);

    fireEvent.click(within(drawer).getByRole('button', {name: '保存'}));
    await waitFor(() => expect(calls.length).toBe(4));
    const body = calls[3].body as {models: Array<{context_window: number; metadata_source: string}>};
    expect(body.models[0].context_window).toBe(128000);
    expect(body.models[0].metadata_source).toBe('manual');
  });

  it('adds a model by hand when the service does not support model listing', async () => {
    const calls = router([
      () => jsonResponse([]),
      () => jsonResponse([preset]),
      () => jsonResponse({models: [], warning: '该服务不支持模型列表，请手动添加模型'}),
      () => jsonResponse(provider({models: [{id: 'manual-model', display_name: 'manual-model', context_window: 0, max_output_tokens: 0, input_modalities: ['text'], metadata_source: 'manual', fetched_at: null}]}), 201),
      () => jsonResponse([provider()]),
      () => jsonResponse([preset]),
    ]);
    const drawer = await openDrawer();
    fireEvent.click(within(drawer).getByRole('button', {name: '添加自定义服务'}));
    fireEvent.change(within(drawer).getByLabelText('显示名'), {target: {value: '本地假服务'}});
    fireEvent.change(within(drawer).getByLabelText('Base URL'), {target: {value: 'http://127.0.0.1:9/v1'}});

    fireEvent.click(within(drawer).getByRole('button', {name: '获取可用模型'}));
    expect(await within(drawer).findByRole('status')).toHaveTextContent('该服务不支持模型列表，请手动添加模型');
    // 不伪造空列表：没有可勾选项，只能手动添加。
    expect(within(drawer).queryByLabelText('搜索获取到的模型')).toBeNull();

    fireEvent.change(within(drawer).getByLabelText('手动添加模型 ID'), {target: {value: 'manual-model'}});
    fireEvent.click(within(drawer).getByRole('button', {name: '添加'}));
    expect(within(drawer).getByText('已配置 1 个')).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', {name: '保存'}));
    await waitFor(() => expect(calls.length).toBe(6));
    expect((calls[3].body as {models: Array<{id: string}>}).models[0].id).toBe('manual-model');
  });

  it('binds the current profile and keeps a 409 delete failure visible', async () => {
    const bound = provider({
      models: [{id: 'model-a', display_name: 'Model A', context_window: 0, max_output_tokens: 0, input_modalities: ['text'], metadata_source: 'manual', fetched_at: null}],
    });
    const calls = router([
      () => jsonResponse([bound]),
      () => jsonResponse([preset]),
      () => jsonResponse({...profile, provider_id: 'local-fake', model: 'model-a'}),
      () => jsonResponse([bound]),
      () => jsonResponse([preset]),
      () => errorResponse(409, 'provider_in_use', 'Provider 仍被专家使用，不能删除'),
    ]);
    const drawer = await openDrawer();

    fireEvent.click(await within(drawer).findByRole('button', {name: '绑定到当前专家'}));
    await waitFor(() => expect(calls.length).toBe(5));
    expect(calls[2]).toMatchObject({
      url: '/api/workbench/profiles/profile-1',
      method: 'PATCH',
      body: {provider_id: 'local-fake', model: 'model-a'},
    });
    expect(onChanged).toHaveBeenCalled();

    const deleteButton = await within(drawer).findByRole('button', {name: '删除'});
    fireEvent.click(deleteButton);
    const alert = await within(drawer).findByRole('alert');
    expect(alert).toHaveTextContent('Provider 仍被专家使用，不能删除');
    // 删除失败后卡片仍然存在，不能让用户以为删除成功。
    expect(within(drawer).getByText('本地假服务')).toBeInTheDocument();
    expect(calls.some(call => call.method === 'DELETE')).toBe(true);
  });
});