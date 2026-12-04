import type {
  Bootstrap,
  Conversation,
  ContextUsage,
  CredentialStatus,
  DiscoverModelsRequest,
  DiscoverModelsResponse,
  Profile,
  Provider,
  ProviderModel,
  ProviderPreset,
  Run,
  RunEvent,
  Snapshot,
  Workspace,
} from './types';

const API = '/api/workbench';

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API + path, {
    ...init,
    headers: {'Content-Type': 'application/json', ...init?.headers},
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (response.status === 422 && Array.isArray(body?.detail)) {
      // FastAPI 校验错误没有 error 包装，逐条取出可读文案，避免只显示「请求失败（422）」。
      const detail = body.detail
        .map((item: {loc?: unknown[]; msg?: string}) => {
          const field = Array.isArray(item.loc) ? item.loc.filter(part => part !== 'body').join('.') : '';
          return field ? field + '：' + (item.msg ?? '无效') : (item.msg ?? '无效');
        })
        .join('；');
      throw new ApiError(422, 'validation_error', detail || '提交内容无效');
    }
    throw new ApiError(
      response.status,
      body?.error?.code ?? 'request_failed',
      body?.error?.message ?? '请求失败（' + response.status + '）',
    );
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const workbenchApi = {
  bootstrap: () => request<Bootstrap>('/bootstrap'),
  snapshot: (conversationId: string) =>
    request<Snapshot>('/conversations/' + conversationId + '/snapshot'),
  createConversation: (title: string, workspaceId: string) =>
    request<Conversation>('/conversations', {
      method: 'POST',
      body: JSON.stringify({title, workspace_id: workspaceId}),
    }),
  renameConversation: (conversationId: string, title: string) =>
    request<Conversation>('/conversations/' + conversationId, {
      method: 'PATCH',
      body: JSON.stringify({title}),
    }),
  deleteConversation: (conversationId: string) =>
    request<void>('/conversations/' + conversationId, {method: 'DELETE'}),
  updateConversationModel: (
    conversationId: string,
    body: {provider_id: string; model: string; thinking: boolean | null},
  ) =>
    request<Conversation>('/conversations/' + conversationId + '/model', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  contextUsage: (conversationId: string) =>
    request<ContextUsage>('/conversations/' + conversationId + '/context-usage'),
  revealWorkspace: (workspaceId: string) =>
    request<void>('/workspaces/' + workspaceId + '/reveal', {method: 'POST'}),
  createWorkspace: (rootPath: string, name?: string) =>
    request<Workspace>('/workspaces', {
      method: 'POST',
      body: JSON.stringify(name ? {name, root_path: rootPath} : {root_path: rootPath}),
    }),
  renameWorkspace: (workspaceId: string, name: string) =>
    request<Workspace>('/workspaces/' + workspaceId, {
      method: 'PATCH',
      body: JSON.stringify({name}),
    }),
  activateWorkspace: (workspaceId: string) =>
    request<Workspace>('/workspaces/' + workspaceId + '/activate', {method: 'POST'}),
  deleteWorkspace: (workspaceId: string, deleteAgentHome: boolean) =>
    request<void>('/workspaces/' + workspaceId + '?delete_agent_home=' + String(deleteAgentHome), {
      method: 'DELETE',
    }),
  createRun: (conversationId: string, message: string, operationId: string) =>
    request<{run: Run; idempotent_replay: boolean}>('/conversations/' + conversationId + '/runs', {
      method: 'POST',
      body: JSON.stringify({message, operation_id: operationId}),
    }),
  cancel: (runId: string) => request<Run>('/runs/' + runId + '/cancel', {method: 'POST'}),
  approve: (runId: string, decision: 'approve' | 'reject') =>
    request<Run>('/runs/' + runId + '/approval', {
      method: 'POST',
      body: JSON.stringify({decision}),
    }),
  listProviders: () => request<Provider[]>('/providers'),
  providerPresets: () => request<ProviderPreset[]>('/providers/presets'),
  createProvider: (body: {
    id?: string;
    name: string;
    protocol: Provider['protocol'];
    base_url: string;
    models_path?: string | null;
    default_headers?: Record<string, string>;
    enabled: boolean;
    models: ProviderModel[];
    credential?: string;
  }) => request<Provider>('/providers', {method: 'POST', body: JSON.stringify(body)}),
  updateProvider: (
    providerId: string,
    body: {
      name?: string;
      protocol?: Provider['protocol'];
      base_url?: string;
      models_path?: string | null;
      default_headers?: Record<string, string> | null;
      enabled?: boolean;
      models?: ProviderModel[];
    },
  ) => request<Provider>('/providers/' + providerId, {method: 'PATCH', body: JSON.stringify(body)}),
  deleteProvider: (providerId: string) => request<void>('/providers/' + providerId, {method: 'DELETE'}),
  setProviderCredential: (providerId: string, secret: string) =>
    request<CredentialStatus>('/providers/' + providerId + '/credential', {
      method: 'PUT',
      body: JSON.stringify({secret}),
    }),
  deleteProviderCredential: (providerId: string) =>
    request<CredentialStatus>('/providers/' + providerId + '/credential', {method: 'DELETE'}),
  discoverModels: (body: DiscoverModelsRequest) =>
    request<DiscoverModelsResponse>('/providers/discover-models', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateProfile: (profileId: string, body: {provider_id?: string | null; model?: string | null; thinking?: boolean | null}) =>
    request<Profile>('/profiles/' + profileId, {method: 'PATCH', body: JSON.stringify(body)}),
  action: (conversationId: string, action: unknown, operationId: string) =>
    request<{run: Run; idempotent_replay: boolean}>('/conversations/' + conversationId + '/actions', {
      method: 'POST',
      body: JSON.stringify({action, operation_id: operationId}),
    }),
};

export async function streamRun(
  runId: string,
  after: number,
  onEvent: (event: RunEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(API + '/runs/' + runId + '/events?after=' + after, {signal});
  if (!response.ok || !response.body) throw new Error('无法订阅 Run 事件');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let eventType = '';
  let data = '';

  const dispatch = () => {
    if (!data) return;
    const event = JSON.parse(data) as RunEvent;
    onEvent(event);
    data = '';
    eventType = '';
  };

  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, {stream: true});
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const line of lines) {
      if (line.startsWith('event:')) eventType = line.slice(6).trim();
      else if (line.startsWith('data:')) data += line.slice(5).trim();
      else if (line === '') dispatch();
    }
  }
  dispatch();
}

export function newOperationId(): string {
  return crypto.randomUUID();
}