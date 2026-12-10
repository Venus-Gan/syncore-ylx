import {StrictMode} from 'react';
import {act, cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {App} from './App';
import {clearLocalToken} from '../api/client';
import type {
  A2uiRecord,
  Bootstrap,
  Conversation,
  ConversationOwner,
  Expert,
  Provider,
  Run,
  RunEvent,
  Snapshot,
  Workspace,
  WorkspaceRuntimeConfig,
} from '../api/types';
import {WORKBENCH_CATALOG_ID} from '../features/a2ui/catalog';

const workspace: Workspace = {
  id: 'workspace-1',
  name: '默认工作区',
  root_path: '/tmp/workspace',
  kind: 'user',
  last_opened_at: '2026-01-01T00:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const owner: ConversationOwner = {
  kind: 'workspace',
  scope_kind: 'workspace',
  scope_id: workspace.id,
  workspace_id: workspace.id,
  expert_owner_id: null,
  name: 'Syncore Studio',
  provider_id: null,
  thinking: null,
  model: 'deepseek-chat',
  reasoning_level: null,
  runtime_revision: 1,
};

const expert: Expert = {
  id: 'expert-1',
  kind: 'custom',
  name: '调研专家',
  description: null,
  prompt: 'test',
  provider_id: null,
  model: 'deepseek-chat',
  thinking: null,
  reasoning_level: null,
  runtime_revision: 1,
  agent_home: '/tmp/data/experts/expert-1',
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const runtimeConfig: WorkspaceRuntimeConfig = {
  workspace_id: workspace.id,
  name: 'Syncore Studio',
  model: owner.model,
  provider_id: null,
  thinking: null,
  reasoning_level: null,
  prompt: 'test',
  runtime_revision: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
let activeRuntimeConfig = runtimeConfig;

function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return {
    id: 'conversation-1',
    workspace_id: workspace.id,
    expert_owner_id: null,
    title: '探索 Agent 工作台',
    title_source: 'auto',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function snapshotFor(active: Conversation, ownerOverride: ConversationOwner = owner) {
  return {
    owner: ownerOverride,
    conversation: active,
    runs: [],
    messages: [],
    a2ui_messages: [],
    artifacts: [],
    active_run_id: null,
    last_seq: 0,
    draft: '',
    approval: null,
  };
}

const active = conversation();
const snapshot = snapshotFor(active);

function runFor(id = 'run-1', conversationId = active.id): Run {
  return {
    id,
    conversation_id: conversationId,
    operation_id: 'operation-' + id,
    status: 'running',
    seq: 10,
    error: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };
}

function eventFor(
  type: RunEvent['type'],
  payload: Record<string, unknown>,
  seq: number,
  runId = 'run-1',
  conversationId = active.id,
): RunEvent {
  return {
    version: '1',
    run_id: runId,
    conversation_id: conversationId,
    operation_id: 'operation-' + runId,
    seq,
    type,
    payload,
  };
}

function a2uiFor(surfaceId: string, caption: string): A2uiRecord {
  return {
    id: 'a2ui-' + surfaceId,
    conversation_id: active.id,
    run_id: 'run-1',
    surface_id: surfaceId,
    created_at: '2026-01-01T00:00:00Z',
    payload: {
      version: '1.0',
      createSurface: {
        surfaceId,
        catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
        components: [
          {id: 'root', component: 'Column', children: ['metrics']},
          {
            id: 'metrics',
            component: 'WorkbenchTable',
            '@catalogId': WORKBENCH_CATALOG_ID,
            caption,
            columns: ['阶段', '状态'],
            rows: [['推理', '完成']],
          },
        ],
      },
    },
  };
}

/** 可手动推送 SSE 帧的响应；测试用它模拟切换后才到达的旧事件。 */
function controlledEventStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(value) {
      controller = value;
    },
  });
  const encoder = new TextEncoder();
  return {
    response: new Response(body, {status: 200, headers: {'Content-Type': 'text/event-stream'}}),
    push(event: RunEvent) {
      controller.enqueue(encoder.encode('data: ' + JSON.stringify(event) + '\n\n'));
    },
    close() {
      controller.close();
    },
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return {promise, resolve, reject};
}

const provider: Provider = {
  id: 'moss',
  name: 'moss',
  protocol: 'openai-responses',
  base_url: 'https://example.test/v1',
  models_path: null,
  default_headers: {},
  enabled: true,
  secret_ref: 'provider/moss/api_key',
  secret_configured: true,
  models: [
    {
      id: 'deepseek-flash',
      display_name: 'DeepSeek Flash',
      context_window: 128000,
      max_output_tokens: 128000,
      application_context_window: 0,
      application_max_output_tokens: 0,
      input_modalities: ['text'],
      thinking: null,
      metadata_source: 'discovered',
      fetched_at: null,
    },
    {
      id: 'kimi-k3.1-pro',
      display_name: 'Kimi K3.1 Pro',
      context_window: 256000,
      max_output_tokens: 128000,
      application_context_window: 0,
      application_max_output_tokens: 0,
      input_modalities: ['text'],
      thinking: true,
      metadata_source: 'manual',
      fetched_at: null,
    },
  ],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
const providerOwner: ConversationOwner = {...owner, provider_id: provider.id, model: 'deepseek-flash'};

const other: Workspace = {...workspace, id: 'workspace-2', name: '另一个工作区', root_path: '/tmp/other'};
const otherConversation = conversation({
  id: 'conversation-2',
  workspace_id: other.id,
  title: '另一个会话',
  updated_at: '2026-01-02T00:00:00Z',
});

function bootstrapWith(overrides: Partial<Bootstrap> = {}): Bootstrap {
  return {
    workspaces: [workspace],
    providers: [],
    current_workspace_id: workspace.id,
    experts: [],
    conversations: [active],
    snapshot,
    runtime: 'fake',
    model: 'deepseek-chat',
    ...overrides,
  };
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: {'Content-Type': 'application/json'},
  });
}

function errorResponse(status: number, message: string) {
  return new Response(JSON.stringify({error: {code: 'workspace_not_found', message, details: {}}}), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

type FetchHandler = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

/** token 端点独立旁路，业务 fetch 仍保持测试原有的调用序号与断言。 */
function stubFetch(handler: FetchHandler) {
  vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith('/api/workbench/local-token')) {
      return Promise.resolve(jsonResponse({token: 'test-local-token'}));
    }
    if (String(input).endsWith('/runtime-config') && (init?.method ?? 'GET') === 'GET') {
      return Promise.resolve(jsonResponse(activeRuntimeConfig));
    }
    if (String(input).endsWith('/api/workbench/experts') && (init?.method ?? 'GET') === 'GET') {
      return Promise.resolve(jsonResponse(bootstrapWith().experts));
    }
    return handler(input, init);
  }));
}

/** 新侧栏默认只显示当前工作区；需要跨工作区结构时先切到「全部工作区」。 */
function showAllWorkspaces(sidebar: HTMLElement) {
  fireEvent.change(within(sidebar).getByLabelText('工作区范围'), {target: {value: '__all__'}});
}

afterEach(() => {
  cleanup();
  activeRuntimeConfig = runtimeConfig;
  clearLocalToken();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.location.hash = '';
});

describe('App', () => {
  it('loads the real empty state and fills a suggested operation', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    expect(await screen.findByText('让想法')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /生成 A2UI 表格/}));
    expect(screen.getByText('本地 Harness')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/描述一个任务/)).toHaveValue('展示本次运行指标表格');
  });

  it('defaults to the light theme and switches in the appearance settings', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    // 没有本地保存的偏好时默认明亮主题；主题入口只在设置页。
    expect(document.documentElement.dataset.theme).toBe('light');
    fireEvent.click(await screen.findByRole('button', {name: '设置'}));
    fireEvent.click(await screen.findByRole('button', {name: '外观'}));
    fireEvent.click(await screen.findByRole('radio', {name: /深色/}));
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem('syncore-theme')).toBe('dark');
    fireEvent.click(screen.getByRole('radio', {name: /明亮/}));
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem('syncore-theme')).toBe('light');
  });

  it('opens the Expert management entry from settings', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '设置'}));
    fireEvent.click(await screen.findByRole('button', {name: '专家'}));
    expect(await screen.findByText(/用户专家拥有独立 Home 与记忆/)).toBeInTheDocument();
    expect(screen.getByText(/还没有用户 Expert/)).toBeInTheDocument();
    expect(window.location.hash).toBe('#/settings/experts');
  });

  it('saves ordinary Workspace runtime config from the settings entry', async () => {
    const updated = {
      ...runtimeConfig,
      prompt: '新的 Workspace 提示词',
      provider_id: provider.id,
      model: 'deepseek-flash',
      thinking: true,
      runtime_revision: 2,
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({providers: [provider]})))
      .mockResolvedValueOnce(jsonResponse(updated))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({providers: [provider]})));
    stubFetch(fetchMock);
    window.location.hash = '#/settings/runtime';
    render(<App />);

    const panel = await screen.findByRole('region', {name: 'Workspace 运行配置'});
    fireEvent.change(within(panel).getByLabelText('Workspace 提示词'), {
      target: {value: '新的 Workspace 提示词'},
    });
    fireEvent.change(within(panel).getByLabelText('Workspace Provider'), {
      target: {value: provider.id},
    });
    fireEvent.change(within(panel).getByLabelText('Workspace 思考模式'), {
      target: {value: 'on'},
    });
    fireEvent.click(within(panel).getByRole('button', {name: '保存运行配置'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-1/runtime-config');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
      prompt: '新的 Workspace 提示词',
      provider_id: provider.id,
      model: 'deepseek-flash',
      thinking: true,
      reasoning_level: null,
      expected_revision: 1,
    });
    expect(await within(panel).findByRole('status')).toHaveTextContent('已保存，revision 2');
    expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/profiles/'))).toBe(false);
  });

  it('groups conversations by workspace and marks the active one', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);
    expect(within(sidebar).getByRole('region', {name: '默认工作区'})).toBeInTheDocument();
    expect(sidebar.querySelector('.workspace-path')).toHaveTextContent('/tmp/workspace');
    expect(sidebar.querySelector('.conversation-item')).toHaveAttribute('aria-current', 'true');
  });

  it('creates a conversation in the active workspace and reports failures inline', async () => {
    const created = conversation({id: 'conversation-2', title: '未命名探索'});
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(created))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({conversations: [created], snapshot: snapshotFor(created)})))
      .mockResolvedValueOnce(jsonResponse(snapshotFor(created)))
      .mockResolvedValueOnce(errorResponse(404, 'Workspace 不存在'));
    stubFetch(fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建对话'}));

    await waitFor(() => expect(screen.getByText('未命名探索')).toBeInTheDocument());
    const createCall = fetchMock.mock.calls[1];
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/bootstrap');
    expect(createCall[0]).toBe('/api/workbench/conversations');
    expect(JSON.parse(createCall[1].body)).toEqual({title: '未命名探索', workspace_id: workspace.id});

    fireEvent.click(screen.getByRole('button', {name: '新建对话'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace 不存在');
  });

  it('keeps a conversation whose workspace is unknown in an unassigned group', async () => {
    const orphan = conversation({id: 'conversation-9', workspace_id: 'workspace-gone', title: '孤儿会话'});
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith({conversations: [active, orphan]}))));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);
    expect(within(sidebar).getByText('未归属')).toBeInTheDocument();
    expect(sidebar.querySelector('.nav-group[aria-label="未归属"] .conversation-item')).toHaveTextContent('孤儿会话');
  });

  it('keeps the active group expanded and lets other groups collapse', async () => {
    const other: Workspace = {...workspace, id: 'workspace-2', name: '另一个工作区', root_path: '/tmp/other'};
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith({
      workspaces: [workspace, other],
    }))));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);

    // 组头名称区域只负责切换当前工作区，chevron 单独负责折叠，两者互不兼做。
    expect(within(sidebar).getByRole('button', {name: '默认工作区'})).toHaveAttribute('aria-pressed', 'true');
    expect(within(sidebar).getByRole('button', {name: '另一个工作区'})).toHaveAttribute('aria-pressed', 'false');
    expect(within(sidebar).getByText('这个工作区还没有会话')).toBeInTheDocument();

    const otherToggle = within(sidebar).getByRole('button', {name: '折叠「另一个工作区」'});
    expect(otherToggle).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(otherToggle);
    expect(within(sidebar).getByRole('button', {name: '展开「另一个工作区」'})).toHaveAttribute('aria-expanded', 'false');
    expect(within(sidebar).queryByText('/tmp/other')).toBeNull();
    expect(localStorage.getItem('syncore-nav-collapsed-workspaces-v1')).toBe(JSON.stringify([other.id]));
  });

  it('shows read-only local information without fake controls', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    const toggle = within(sidebar).getByRole('button', {name: '本地运行信息'});
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(within(sidebar).queryByText('默认专家')).toBeNull();
    expect(within(sidebar).queryByText('Agent Home')).toBeNull();
    expect(within(sidebar).queryByText('运行数据目录')).toBeNull();
    expect(within(sidebar).queryByText(/即将上线/)).toBeNull();
  });

  it('shows unselected model and disables send without a usable provider', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith({
      providers: [],
      runtime: 'octop',
    }))));
    render(<App />);
    const picker = await screen.findByRole('button', {name: '未选择模型'});
    expect(picker).toBeInTheDocument();
    expect(screen.getAllByText('未选择模型').length).toBeGreaterThan(0);
    fireEvent.change(screen.getByPlaceholderText(/描述一个任务/), {target: {value: '没有模型不能发送'}});
    expect(screen.getByRole('button', {name: '发起运行'})).toBeDisabled();
  });

  it('saves model and thinking on the current conversation instead of the Expert', async () => {
    activeRuntimeConfig = {...runtimeConfig, provider_id: provider.id, model: 'deepseek-flash'};
    const base = bootstrapWith({
      providers: [provider],
      snapshot: {...snapshot, owner: providerOwner},
    });
    const selected = conversation({provider_id: 'moss', model: 'kimi-k3.1-pro', thinking: null});
    const thinking = {...selected, thinking: true};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(base))
      .mockResolvedValueOnce(jsonResponse(selected))
      .mockResolvedValueOnce(jsonResponse(thinking));
    stubFetch(fetchMock);
    render(<App />);

    fireEvent.click(await screen.findByRole('button', {name: /moss \/ deepseek-flash/}));
    fireEvent.click(screen.getByRole('button', {name: /Kimi K3.1 Pro/}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/conversations/conversation-1/model');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({
      provider_id: 'moss',
      model: 'kimi-k3.1-pro',
      thinking: null,
    });
    expect(screen.getByRole('button', {name: /moss \/ kimi-k3.1-pro/})).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/profiles/'))).toBe(false);

    fireEvent.click(screen.getByRole('button', {name: /moss \/ kimi-k3.1-pro/}));
    fireEvent.click(screen.getByRole('button', {name: '开启'}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toEqual({
      provider_id: 'moss',
      model: 'kimi-k3.1-pro',
      thinking: true,
      reasoning_level: null,
    });
  });

  it('keeps model selection isolated when switching conversations', async () => {
    activeRuntimeConfig = {...runtimeConfig, provider_id: provider.id, model: 'deepseek-flash'};
    const conversationB = conversation({
      id: 'conversation-b',
      title: '会话 B',
      updated_at: '2026-01-02T00:00:00Z',
    });
    const selectedA = {...active, provider_id: 'moss', model: 'deepseek-flash', thinking: null};
    const selectedB = {...conversationB, provider_id: 'moss', model: 'kimi-k3.1-pro', thinking: null};
    const snapshotB = {...snapshotFor(conversationB, providerOwner), conversation: conversationB};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        providers: [provider],
        conversations: [selectedA, conversationB],
        snapshot: {...snapshot, owner: providerOwner, conversation: selectedA},
      })))
      .mockResolvedValueOnce(jsonResponse(snapshotB))
      .mockResolvedValueOnce(jsonResponse(selectedB))
      .mockResolvedValueOnce(jsonResponse({
        ...snapshot,
        owner: providerOwner,
        conversation: selectedA,
      }));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByText('会话 B').closest('button')!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', {name: /moss \/ deepseek-flash/}));
    fireEvent.click(screen.getByRole('button', {name: /Kimi K3.1 Pro/}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));

    fireEvent.click(within(sidebar).getByText('探索 Agent 工作台').closest('button')!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(fetchMock.mock.calls[3][0]).toBe('/api/workbench/conversations/conversation-1/snapshot');
    expect(await screen.findByRole('button', {name: /moss \/ deepseek-flash/})).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /moss \/ kimi-k3.1-pro/})).toBeNull();
  });

  it('renders context usage from the conversation endpoint when history exists', async () => {
    const message = {
      id: 'message-1',
      conversation_id: active.id,
      run_id: 'run-1',
      role: 'user',
      content: '历史消息',
      status: 'completed',
      created_at: '2026-01-01T00:00:00Z',
    };
    const usage = {
      available: true,
      max_tokens: 128000,
      used_tokens: 12000,
      input_tokens: 9000,
      output_tokens: 2000,
      reasoning_tokens: 1000,
      source: 'run',
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        providers: [provider],
        snapshot: {...snapshotFor(active, providerOwner), messages: [message]},
      })))
      .mockResolvedValueOnce(jsonResponse(usage));
    stubFetch(fetchMock);
    render(<App />);

    expect(await screen.findByText('12K')).toBeInTheDocument();
    expect(screen.getByText('/ 128K tokens')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', {name: '上下文窗口占用'})).toHaveAttribute('aria-valuenow', '12000');
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/conversations/conversation-1/context-usage');
  });

  it('shows unknown context usage instead of a fake zero percentage', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    expect(await screen.findByText('未知')).toBeInTheDocument();
    expect(screen.getByText(/不能用 0% 代替/)).toBeInTheDocument();
    expect(screen.queryByRole('progressbar', {name: '上下文窗口占用'})).toBeNull();
  });

  it('opens a workspace directory through reveal and keeps copy fallback on failure', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(errorResponse(409, '无法打开系统文件管理器'))
      .mockResolvedValueOnce(new Response(null, {status: 204}));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '打开目录'}));
    const dialog = await screen.findByRole('dialog', {name: '工作区目录'});
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('无法打开系统文件管理器');
    expect(within(dialog).getByText('/tmp/workspace')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', {name: '复制路径'})).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-1/reveal');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');

    fireEvent.click(within(dialog).getByRole('button', {name: '打开目录'}));
    expect(await within(dialog).findByRole('status')).toHaveTextContent('已请求系统文件管理器打开该目录');
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('resizes and collapses panels with persisted layout state', async () => {
    stubFetch(vi.fn().mockResolvedValue(jsonResponse(bootstrapWith())));
    render(<App />);
    const handle = await screen.findByRole('separator', {name: '调整左栏宽度'});
    expect(handle).toHaveAttribute('aria-valuenow', '238');

    fireEvent.keyDown(handle, {key: 'ArrowRight'});
    await waitFor(() => expect(handle).toHaveAttribute('aria-valuenow', '252'));
    expect(JSON.parse(localStorage.getItem('syncore-workbench-layout') ?? '{}').left).toBe(252);

    fireEvent.doubleClick(handle);
    await waitFor(() => expect(handle).toHaveAttribute('aria-valuenow', '238'));

    fireEvent.click(screen.getByRole('button', {name: '收起左栏'}));
    expect(screen.getByRole('button', {name: '展开左栏'})).toHaveAttribute('aria-pressed', 'false');
    expect(JSON.parse(localStorage.getItem('syncore-workbench-layout') ?? '{}').leftCollapsed).toBe(true);
  });

  it('creates a workspace from the native directory picker and makes it current with an empty stage', async () => {
    const created: Workspace = {...other, name: 'new-project', root_path: '/tmp/new-project'};
    const seeded = conversation({
      id: 'seeded-conversation',
      workspace_id: created.id,
      title: '新的会话',
      updated_at: '2026-01-03T00:00:00Z',
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(new Response(JSON.stringify(created), {
        status: 201,
        headers: {'Content-Type': 'application/json'},
      }))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, created],
        current_workspace_id: created.id,
        conversations: [seeded, active],
        snapshot: snapshotFor(seeded, {...owner, workspace_id: created.id}),
      })));
    stubFetch(fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建工作区'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/pick');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    expect(fetchMock.mock.calls[1][1].body).toBeUndefined();

    const sidebar = screen.getByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);
    await waitFor(() =>
      expect(within(sidebar).getByRole('button', {name: 'new-project'})).toHaveAttribute('aria-pressed', 'true'),
    );
    // 新工作区由后端播种一条空会话：主区显示它，而不是残留旧工作区的快照。
    const seededRow = sidebar.querySelector('.workspace-group[aria-label="new-project"] .conversation-item');
    expect(seededRow).toHaveTextContent('新的会话');
    expect(seededRow).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('CONVERSATION / SEEDED-C')).toBeInTheDocument();
    expect(screen.getByText('让想法')).toBeInTheDocument();
  });

  it('does nothing when the native directory picker is cancelled', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(new Response(null, {status: 204}));
    stubFetch(fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建工作区'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('new-project')).not.toBeInTheDocument();
  });

  it('keeps a workspace creation failure visible in the navigation', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(errorResponse(409, '该目录已是工作区「默认工作区」'));
    stubFetch(fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', {name: '新建工作区'}));

    expect(await screen.findByRole('alert')).toHaveTextContent('该目录已是工作区「默认工作区」');
    expect(screen.queryByRole('dialog', {name: '新建工作区'})).not.toBeInTheDocument();
  });

  it('switches the current workspace by clicking its name and shows that workspace', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
        conversations: [active, otherConversation],
      })))
      .mockResolvedValueOnce(jsonResponse(other))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [other, workspace],
        current_workspace_id: other.id,
        conversations: [otherConversation, active],
        snapshot: snapshotFor(otherConversation),
      })));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);

    fireEvent.click(within(sidebar).getByRole('button', {name: '另一个工作区'}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-2/activate');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    await waitFor(() =>
      expect(within(sidebar).getByRole('button', {name: '另一个工作区'})).toHaveAttribute('aria-pressed', 'true'),
    );
    expect(sidebar.querySelector('.conversation-item')).toHaveTextContent('另一个会话');
    expect(sidebar.querySelector('.conversation-item')).toHaveAttribute('aria-current', 'true');
    // 名称只切换不折叠：chevron 的展开态保持不变。
    expect(within(sidebar).getByRole('button', {name: '折叠「默认工作区」'})).toHaveAttribute('aria-expanded', 'true');
  });

  it('renames a workspace through the row menu and reflects it immediately', async () => {
    const renamed: Workspace = {...workspace, name: '改名后的工作区'};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(renamed))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({workspaces: [renamed]})));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    expect(within(sidebar).getByRole('menuitem', {name: '查看目录路径'})).toBeInTheDocument();
    expect(within(sidebar).getByRole('menuitem', {name: '打开目录'})).toBeInTheDocument();
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '重命名工作区'}));
    const dialog = await screen.findByRole('dialog', {name: '重命名工作区'});
    fireEvent.change(within(dialog).getByLabelText('名称'), {target: {value: '改名后的工作区'}});
    fireEvent.click(within(dialog).getByRole('button', {name: '保存'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-1');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({name: '改名后的工作区'});
    expect(await within(sidebar).findByRole('button', {name: '「改名后的工作区」更多操作'})).toBeInTheDocument();
    expect(within(sidebar).getByRole('option', {name: '改名后的工作区'})).toBeInTheDocument();
    expect(within(sidebar).queryByRole('option', {name: '默认工作区'})).toBeNull();
  });

  it('blocks archiving the only workspace but keeps the current workspace archivable', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
      })));
    stubFetch(fetchMock);
    render(<App />);
    let sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    const onlyBlocked = within(sidebar).getByRole('menuitem', {name: /归档工作区/});
    expect(onlyBlocked).toBeDisabled();
    expect(onlyBlocked).toHaveTextContent('至少保留一个活跃工作区');

    cleanup();
    render(<App />);
    sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    fireEvent.click(within(sidebar).getByRole('button', {name: '「默认工作区」更多操作'}));
    const currentArchivable = within(sidebar).getByRole('menuitem', {name: /归档工作区/});
    expect(currentArchivable).toBeEnabled();

    // 两次渲染只各拉一次 bootstrap，没有任何请求发出。
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.some(call => call[1]?.method === 'POST')).toBe(false);
  });

  it('archives another workspace without touching the directory', async () => {
    const archivedOther: Workspace = {...other, archived_at: '2026-01-03T00:00:00Z'};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
        conversations: [active, otherConversation],
      })))
      .mockResolvedValueOnce(jsonResponse(archivedOther))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    showAllWorkspaces(sidebar);

    fireEvent.click(within(sidebar).getByRole('button', {name: '「另一个工作区」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '归档工作区'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/workspaces/workspace-2/archive');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    await waitFor(() => expect(within(sidebar).queryByRole('button', {name: '另一个工作区'})).toBeNull());
  });


  it('permanently deletes an archived workspace from the archive view', async () => {
    const archivedOther: Workspace = {...other, archived_at: '2026-01-03T00:00:00Z'};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        workspaces: [workspace, other],
      })))
      .mockResolvedValueOnce(jsonResponse({workspaces: [archivedOther], conversations: []}))
      .mockResolvedValueOnce(new Response(null, {status: 204}))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse({workspaces: [], conversations: []}));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '已归档'}));
    const section = await screen.findByRole('region', {name: '已归档工作区'});
    expect(within(section).getByText('另一个工作区')).toBeVisible();
    fireEvent.click(within(section).getByRole('button', {name: '永久删除'}));
    const dialog = await screen.findByRole('dialog', {name: '永久删除工作区'});
    expect(within(dialog).getByText(/本身不会被删除/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/Agent Home|运行目录|输入「/)).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', {name: '永久删除'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(5));
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/workspaces/workspace-2');
    expect(fetchMock.mock.calls[2][1].method).toBe('DELETE');
    expect(fetchMock.mock.calls[2][0]).not.toContain('delete_agent_home');
    expect(await screen.findByText('还没有归档内容')).toBeInTheDocument();
  });

  it('archives the active conversation and shows the newly seeded empty conversation', async () => {
    const seeded = conversation({id: 'seeded-2', title: '新的会话', updated_at: '2026-01-03T00:00:00Z'});
    const archivedActive: Conversation = {...active, archived_at: '2026-01-03T00:00:00Z'};
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(bootstrapWith()))
      .mockResolvedValueOnce(jsonResponse(archivedActive))
      .mockResolvedValueOnce(jsonResponse(bootstrapWith({
        conversations: [seeded],
        snapshot: snapshotFor(seeded),
      })));
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});

    fireEvent.click(within(sidebar).getByRole('button', {name: '「探索 Agent 工作台」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '归档会话'}));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/conversations/conversation-1/archive');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/bootstrap');
    await waitFor(() => expect(within(sidebar).queryByText('探索 Agent 工作台')).toBeNull());
    // 验收：归档最后一条会话后显示后端新播种的空会话，而不是空列表或旧快照。
    const rows = sidebar.querySelectorAll('.conversation-item');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('新的会话');
    expect(rows[0]).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('CONVERSATION / SEEDED-2')).toBeInTheDocument();
    expect(screen.getByText('让想法')).toBeInTheDocument();
  });

  it('ignores a late SSE delta from the conversation that was active before switching', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const conversationB = conversation({
      id: 'conversation-b',
      title: '会话 B',
      updated_at: '2026-01-02T00:00:00Z',
    });
    const snapshotB = {...snapshotFor(conversationB), draft: 'B 草稿'};
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          conversations: [active, conversationB],
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, draft: 'A 草稿'},
        })));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/conversations/conversation-b/snapshot')) return Promise.resolve(jsonResponse(snapshotB));
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    expect(await screen.findByRole('button', {name: '停止运行'})).toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    fireEvent.click(within(sidebar).getByText('会话 B').closest('button')!);
    const switchedDraft = await screen.findByRole('region', {name: '助手正在生成'});
    await waitFor(() => expect(switchedDraft).toHaveTextContent('B 草稿'));

    // 模拟旧 SSE 在 abort 之后仍已排队到达：旧 generation 的事件必须被丢弃。
    stream.push(eventFor('message.delta', {text: '旧会话迟到 token'}, 11));
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20));
    });
    expect(screen.getByRole('region', {name: '助手正在生成'})).toHaveTextContent('B 草稿');
    expect(screen.getByRole('region', {name: '助手正在生成'})).not.toHaveTextContent('旧会话迟到 token');
    stream.close();
  });

  it('ignores a previous conversation snapshot that resolves during a switch', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const lateSnapshot = deferred<Snapshot>();
    const conversationB = conversation({
      id: 'conversation-b',
      title: '会话 B',
      updated_at: '2026-01-02T00:00:00Z',
    });
    const snapshotB = {...snapshotFor(conversationB), draft: 'B 草稿'};
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          conversations: [active, conversationB],
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10},
        })));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/conversations/conversation-1/snapshot')) return lateSnapshot.promise.then(jsonResponse);
      if (url.endsWith('/conversations/conversation-b/snapshot')) return Promise.resolve(jsonResponse(snapshotB));
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    stream.push(eventFor('run.completed', {status: 'succeeded'}, 11));
    await waitFor(() => expect(fetchMock.mock.calls.some(call =>
      String(call[0]).endsWith('/conversations/conversation-1/snapshot'),
    )).toBe(true));

    fireEvent.click(within(sidebar).getByText('会话 B').closest('button')!);
    const switchedDraft = await screen.findByRole('region', {name: '助手正在生成'});
    await waitFor(() => expect(switchedDraft).toHaveTextContent('B 草稿'));

    await act(async () => {
      lateSnapshot.resolve({
        ...snapshot,
        runs: [{...run, status: 'succeeded'}],
        active_run_id: null,
        last_seq: 11,
        draft: 'A 刷新迟到',
      });
      await lateSnapshot.promise;
    });

    expect(screen.getByText('B 草稿')).toBeInTheDocument();
    expect(screen.queryByText('A 刷新迟到')).toBeNull();
    expect(within(sidebar).getByText('会话 B').closest('button')).toHaveAttribute('aria-current', 'true');
    stream.close();
  });

  it('does not resurrect a deleted conversation from a late refresh snapshot', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const lateSnapshot = deferred<Snapshot>();
    const seeded = conversation({id: 'seeded-3', title: '重建会话', updated_at: '2026-01-03T00:00:00Z'});
    let bootstrapCalls = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        bootstrapCalls += 1;
        return Promise.resolve(jsonResponse(bootstrapCalls === 1
          ? bootstrapWith({
              snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10},
            })
          : bootstrapWith({conversations: [seeded], snapshot: snapshotFor(seeded)})));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/conversations/conversation-1/snapshot')) return lateSnapshot.promise.then(jsonResponse);
      if (url.endsWith('/conversations/conversation-1/archive') && init?.method === 'POST') {
        return Promise.resolve(jsonResponse({...snapshot.conversation, archived_at: '2026-01-03T00:00:00Z'}));
      }
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    const sidebar = await screen.findByRole('complementary', {name: '工作区与会话'});
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    stream.push(eventFor('run.completed', {status: 'succeeded'}, 11));
    await waitFor(() => expect(fetchMock.mock.calls.some(call =>
      String(call[0]).endsWith('/conversations/conversation-1/snapshot'),
    )).toBe(true));

    fireEvent.click(within(sidebar).getByRole('button', {name: '「探索 Agent 工作台」更多操作'}));
    fireEvent.click(within(sidebar).getByRole('menuitem', {name: '归档会话'}));
    expect(await screen.findByText('CONVERSATION / SEEDED-3')).toBeInTheDocument();

    await act(async () => {
      lateSnapshot.resolve({
        ...snapshot,
        runs: [{...run, status: 'succeeded'}],
        active_run_id: null,
        last_seq: 11,
        draft: '已删除会话的迟到快照',
      });
      await lateSnapshot.promise;
    });

    expect(screen.getByText('CONVERSATION / SEEDED-3')).toBeInTheDocument();
    expect(screen.queryByText('已删除会话的迟到快照')).toBeNull();
    expect(within(sidebar).getByText('重建会话').closest('button')).toHaveAttribute('aria-current', 'true');
    stream.close();
  });

  it('treats run.interrupted as terminal and disconnects before the stream closes', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10},
        })));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/conversations/conversation-1/snapshot')) {
        return Promise.resolve(jsonResponse({
          ...snapshot,
          runs: [{...run, status: 'interrupted'}],
          active_run_id: null,
          last_seq: 11,
        }));
      }
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    stream.push(eventFor('run.interrupted', {status: 'interrupted'}, 11));
    expect((await screen.findAllByText('已中断')).length).toBeGreaterThan(0);
    expect(screen.queryByText('LOCAL RUNTIME READY')).toBeNull();
    stream.close();
  });

  it('applies run.reset atomically, ignores stale deltas and rebuilds A2UI', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const oldSurface = a2uiFor('reset-surface', 'Old surface');
    const newSurface = a2uiFor('reset-surface', 'Rebuilt surface');
    const resetSnapshot = {
      ...snapshot,
      runs: [run],
      active_run_id: run.id,
      last_seq: 12,
      draft: '权威快照草稿',
      a2ui_messages: [newSurface],
    };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, draft: '旧草稿', a2ui_messages: [oldSurface]},
        })));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    expect(await screen.findByRole('table', {name: 'Old surface'})).toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    stream.push(eventFor('run.reset', {reason: 'delta_gap', latest_seq: 12, snapshot: resetSnapshot}, 12));
    expect(await screen.findByText('权威快照草稿')).toBeInTheDocument();
    expect(screen.queryByText('旧草稿')).toBeNull();
    expect(await screen.findByRole('table', {name: 'Rebuilt surface'})).toBeInTheDocument();
    expect(screen.queryByRole('table', {name: 'Old surface'})).toBeNull();

    stream.push(eventFor('message.delta', {text: '旧 delta 不得拼回'}, 11));
    stream.push(eventFor('run.reset', {reason: 'delta_gap', latest_seq: 12, snapshot: resetSnapshot}, 12));
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20));
    });
    expect(screen.getByText('权威快照草稿')).toBeInTheDocument();
    expect(screen.queryByText('旧 delta 不得拼回')).toBeNull();
    expect(screen.getAllByRole('table', {name: 'Rebuilt surface'})).toHaveLength(1);
    stream.close();
  });

  it('recovers from a client-observed sequence gap without applying the skipped event', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    const recovered = {
      ...snapshot,
      runs: [{...run, status: 'succeeded' as const}],
      active_run_id: null,
      last_seq: 12,
      draft: '快照恢复草稿',
    };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, draft: '跳跃前'},
        })));
      }
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/conversations/conversation-1/snapshot')) return Promise.resolve(jsonResponse(recovered));
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes('/events'))).toBe(true));

    stream.push(eventFor('message.delta', {text: '跳跃 delta'}, 12));
    expect(await screen.findByText('快照恢复草稿')).toBeInTheDocument();
    expect(screen.queryByText('跳跃 delta')).toBeNull();
    await waitFor(() => expect(fetchMock.mock.calls.some(call =>
      String(call[0]).endsWith('/conversations/conversation-1/snapshot'),
    )).toBe(true));
    stream.close();
  });

  it('stops following when run.reset carries a terminal snapshot', async () => {
    const stream = controlledEventStream();
    const run = runFor();
    let eventCalls = 0;
    const terminalSnapshot = {
      ...snapshot,
      runs: [{...run, status: 'succeeded' as const}],
      active_run_id: null,
      last_seq: 11,
      draft: '最终快照',
    };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          snapshot: {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10},
        })));
      }
      if (url.includes('/runs/run-1/events')) {
        eventCalls += 1;
        return Promise.resolve(stream.response);
      }
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);
    await waitFor(() => expect(eventCalls).toBe(1));

    stream.push(eventFor('run.reset', {reason: 'delta_gap', latest_seq: 11, snapshot: terminalSnapshot}, 11));
    expect(await screen.findByText('运行完成')).toBeInTheDocument();
    expect(screen.getByText('最终快照')).toBeInTheDocument();
    expect(eventCalls).toBe(1);
    stream.close();
  });

  it('submits a non-empty respond decision with the approval identity and hash', async () => {
    const stream = controlledEventStream();
    const run = {...runFor(), status: 'waiting_for_approval' as const};
    const approval = {
      approval_id: 'hitl-1',
      title: 'Agent 需要你的回答',
      description: '请回答问题后继续。',
      action: 'ask_user_question',
      kind: 'question',
      tool_name: 'ask_user_question',
      parameters: {question: '选择哪个目录？', token: '[redacted]'},
      paths: ['/workspace/report.md'],
      risk: {level: 'low', reasons: ['human_decision']},
      allowed_decisions: ['respond'],
      action_hash: 'a'.repeat(64),
      expires_at: '2026-01-01T00:15:00Z',
    };
    const waiting = {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, approval};
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) return Promise.resolve(jsonResponse(bootstrapWith({snapshot: waiting})));
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/runs/run-1/approval')) return Promise.resolve(jsonResponse({...run, status: 'running'}));
      if (url.endsWith('/conversations/conversation-1/snapshot')) {
        return Promise.resolve(jsonResponse({
          ...waiting,
          approval: null,
          active_run_id: null,
          runs: [{...run, status: 'succeeded'}],
          last_seq: 11,
        }));
      }
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    expect(await screen.findByText('Agent 需要你的回答')).toBeInTheDocument();
    expect(screen.getByText('/workspace/report.md')).toBeInTheDocument();
    expect(screen.getByText(/human_decision/)).toBeInTheDocument();
    expect(screen.getByText(/选择哪个目录/).closest('pre')).toHaveTextContent('[redacted]');
    const submit = screen.getByRole('button', {name: '提交回答'});
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByPlaceholderText('输入非空回答后提交'), {target: {value: '选择 docs 目录'}});
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    await waitFor(() => expect(fetchMock.mock.calls.some(call =>
      String(call[0]).endsWith('/runs/run-1/approval'),
    )).toBe(true));
    const approvalCall = fetchMock.mock.calls.find(call => String(call[0]).endsWith('/runs/run-1/approval'))!;
    expect(JSON.parse(String(approvalCall[1]?.body))).toEqual({
      decision: 'respond',
      answer: '选择 docs 目录',
      expected_action_hash: 'a'.repeat(64),
      interrupt_id: 'hitl-1',
    });
    await waitFor(() => expect(screen.queryByText('Agent 需要你的回答')).toBeNull());
    stream.close();
  });

  it('keeps the approval card and shows the error when submission fails', async () => {
    const stream = controlledEventStream();
    const run = {...runFor(), status: 'waiting_for_approval' as const};
    const approval = {
      approval_id: 'hitl-2',
      title: '允许写入？',
      description: '检查参数',
      action: 'write_file',
      allowed_decisions: ['approve', 'reject'],
      parameters: {file_path: '/workspace/report.md'},
      paths: ['/workspace/report.md'],
      risk: {level: 'high', reasons: ['workspace_write']},
      action_hash: 'b'.repeat(64),
    };
    const waiting = {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, approval};
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) return Promise.resolve(jsonResponse(bootstrapWith({snapshot: waiting})));
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      if (url.endsWith('/runs/run-1/approval')) return Promise.resolve(errorResponse(409, '审批已过期'));
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    fireEvent.click(await screen.findByRole('button', {name: '批准继续'}));
    expect(await screen.findByRole('alert')).toHaveTextContent('审批已过期');
    expect(screen.getByText('允许写入？')).toBeInTheDocument();
    expect(screen.getByRole('button', {name: '批准继续'})).toBeEnabled();
    stream.close();
  });

  it('persists the Workspace A2UI switch and stops rendering surfaces when disabled', async () => {
    const a2ui = a2uiFor('toggle-surface', 'Toggle surface');
    const enabledWorkspace = {...workspace, a2ui_enabled: true};
    const disabledWorkspace = {...enabledWorkspace, a2ui_enabled: false};
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) {
        return Promise.resolve(jsonResponse(bootstrapWith({
          workspaces: [enabledWorkspace],
          snapshot: {...snapshot, a2ui_messages: [a2ui]},
        })));
      }
      if (url.endsWith('/workspaces/workspace-1') && init?.method === 'PATCH') {
        return Promise.resolve(jsonResponse(disabledWorkspace));
      }
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    expect(await screen.findByRole('table', {name: 'Toggle surface'})).toBeInTheDocument();
    const toggle = screen.getByRole('switch', {name: '启用 A2UI 界面'});
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(toggle);

    await waitFor(() => expect(screen.queryByRole('table', {name: 'Toggle surface'})).toBeNull());
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByText(/历史界面不会渲染/)).toBeInTheDocument();
    const patchCall = fetchMock.mock.calls.find(call => call[1]?.method === 'PATCH')!;
    expect(JSON.parse(String(patchCall[1]?.body))).toEqual({a2ui_enabled: false});
  });

  it('bootstraps the initial snapshot under StrictMode', async () => {
    const fetchMock = vi.fn((_input: RequestInfo | URL) => Promise.resolve(jsonResponse(bootstrapWith())));
    stubFetch(fetchMock);
    render(<StrictMode><App /></StrictMode>);
    expect(await screen.findByText('让想法')).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(call => String(call[0]).endsWith('/bootstrap'))).toHaveLength(1);
  });

  it('replaces the composer with the approval card and never skips it on Escape', async () => {
    const stream = controlledEventStream();
    const run = {...runFor(), status: 'waiting_for_approval' as const};
    const approval = {
      approval_id: 'hitl-3',
      title: '允许写入？',
      description: '检查参数',
      action: 'write_file',
      allowed_decisions: ['approve', 'reject'],
      risk: {level: 'high', reasons: ['workspace_write']},
      action_hash: 'c'.repeat(64),
    };
    const waiting = {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, approval};
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) return Promise.resolve(jsonResponse(bootstrapWith({snapshot: waiting})));
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    expect(await screen.findByText('允许写入？')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/描述一个任务/)).toBeNull();
    expect(screen.getByRole('button', {name: '批准继续'})).toBeInTheDocument();
    expect(screen.queryByRole('button', {name: /始终允许/})).toBeNull();
    fireEvent.keyDown(document, {key: 'Escape'});
    expect(screen.getByText('允许写入？')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/描述一个任务/)).toBeNull();
    stream.close();
  });

  it('switches inspector tabs and lists files from artifacts and the pending approval', async () => {
    const stream = controlledEventStream();
    const run = {...runFor(), status: 'waiting_for_approval' as const};
    const approval = {
      approval_id: 'hitl-4',
      title: '允许写入？',
      description: '检查参数',
      action: 'write_file',
      allowed_decisions: ['approve', 'reject'],
      paths: ['/workspace/pending.md'],
      risk: {level: 'high', reasons: []},
      action_hash: 'd'.repeat(64),
    };
    const artifact = {
      id: 'artifact-1',
      workspace_id: workspace.id,
      expert_owner_id: null,
      run_id: run.id,
      name: 'report.md',
      root_kind: 'workspace',
      relative_path: 'reports/report.md',
      content_type: 'text/markdown',
      size: 12,
      content_hash: 'e'.repeat(64),
      created_at: '2026-01-01T00:00:00Z',
    };
    const waiting = {...snapshot, runs: [run], active_run_id: run.id, last_seq: 10, approval, artifacts: [artifact]};
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) return Promise.resolve(jsonResponse(bootstrapWith({snapshot: waiting})));
      if (url.includes('/runs/run-1/events')) return Promise.resolve(stream.response);
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    const tablist = await screen.findByRole('tablist', {name: '检查器页签'});
    expect(within(tablist).getByRole('tab', {name: /运行/})).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('事件轨迹')).toBeInTheDocument();

    fireEvent.click(within(tablist).getByRole('tab', {name: /文件/}));
    const files = screen.getByRole('tabpanel');
    expect(within(files).getByText('reports/report.md')).toBeInTheDocument();
    expect(within(files).getByText('/workspace/pending.md')).toBeInTheDocument();
    expect(within(files).getAllByText('待审批')).toHaveLength(1);
    expect(within(files).getAllByText('产物')).toHaveLength(1);

    fireEvent.click(within(tablist).getByRole('tab', {name: /计划/}));
    expect(within(screen.getByRole('tabpanel')).getByText('下一轮组合')).toBeInTheDocument();
    expect(within(screen.getByRole('tabpanel')).getByText('Workspace 主 Agent')).toBeInTheDocument();

    fireEvent.keyDown(tablist, {key: 'ArrowRight'});
    expect(within(tablist).getByRole('tab', {name: /产物/})).toHaveAttribute('aria-selected', 'true');
    expect(within(screen.getByRole('tabpanel')).getByRole('button', {name: /report\.md/})).toBeInTheDocument();
    stream.close();
  });

  it('lists pending conversations in the topbar bell and jumps to the selected one', async () => {
    const pending = conversation({
      id: 'conversation-2',
      title: '等待回答的会话',
      active_run_status: 'waiting_for_approval',
      latest_run_status: 'waiting_for_approval',
      pending_approval_kind: 'question',
    });
    const target = snapshotFor(pending);
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/bootstrap')) return Promise.resolve(jsonResponse(bootstrapWith({conversations: [active, pending]})));
      if (url.endsWith('/conversations/conversation-2/snapshot')) return Promise.resolve(jsonResponse(target));
      return Promise.reject(new Error('unexpected request ' + url));
    });
    stubFetch(fetchMock);
    render(<App />);

    const bell = await screen.findByRole('button', {name: '待处理提醒 1 条'});
    fireEvent.click(bell);
    const dialog = screen.getByRole('dialog', {name: '待处理提醒'});
    expect(within(dialog).getByText('等待回答的会话')).toBeInTheDocument();
    expect(within(dialog).getByText(/待回答 · 默认工作区/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', {name: /等待回答的会话/}));

    await waitFor(() => expect(fetchMock.mock.calls.some(call =>
      String(call[0]).endsWith('/conversations/conversation-2/snapshot'),
    )).toBe(true));
    expect(screen.queryByRole('dialog', {name: '待处理提醒'})).toBeNull();
  });
});