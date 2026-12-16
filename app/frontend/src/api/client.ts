import type {components, paths} from '@syncore-ylx/contracts';
import type {
  ConversationParticipant,
  ConversationNextCompositionUpdate,
  Archive,
  Bootstrap,
  Conversation,
  ContextUsage,
  CredentialStatus,
  DiscoverModelsRequest,
  DiscoverModelsResponse,
  Expert,
  ExpertCreate,
  ExpertUpdate,
  MemoryCommit,
  MemoryCommitActor,
  MemoryCommitCopy,
  MemoryCommitCreate,
  MemoryCommitReview,
  MemoryOwnerKind,
  Provider,
  ProviderModel,
  ProviderPreset,
  ApprovalRequest,
  Run,
  RunEvent,
  RunTrace,
  SecretStoreStatus,
  Snapshot,
  Workspace,
  WorkspaceExpert,
  WorkspaceExpertCreate,
  WorkspaceExpertUpdate,
  WorkspaceRuntimeConfig,
  WorkspaceRuntimeConfigUpdate,
} from './types';

type ArtifactQuery = paths['/api/workbench/artifacts/{artifact_id}']['get']['parameters']['query'];

const API = '/api/workbench';
const TOKEN_HEADER = 'X-Syncore-Token';

let localToken: string | null = null;
let tokenRequest: Promise<string> | null = null;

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

async function readToken(): Promise<string> {
  const response = await fetch(API + '/local-token', {headers: {Accept: 'application/json'}});
  const body = await response.json().catch(() => null) as {token?: unknown} | null;
  if (!response.ok || typeof body?.token !== 'string' || !body.token.trim()) {
    throw new ApiError(
      response.status || 502,
      'local_token_unavailable',
      '无法读取本地访问令牌（' + (response.status || 502) + '）',
    );
  }
  return body.token;
}

/**
 * 本地 token 只驻留内存：并发请求共享同一个获取 Promise，失败后不缓存，
 * 下一次请求重新尝试；切换页面或测试卸载时由调用方显式清理。
 */
export function getLocalToken(): Promise<string> {
  if (localToken) return Promise.resolve(localToken);
  if (!tokenRequest) {
    const attempt = (async () => {
      let lastCause: unknown;
      for (let count = 0; count < 2; count += 1) {
        try {
          const token = await readToken();
          localToken = token;
          return token;
        } catch (cause) {
          lastCause = cause;
          if (count === 0) await new Promise(resolve => setTimeout(resolve, 150));
        }
      }
      throw lastCause instanceof Error ? lastCause : new Error('无法读取本地访问令牌');
    })();
    tokenRequest = attempt.catch(cause => {
      tokenRequest = null;
      throw cause;
    });
  }
  return tokenRequest;
}

export function clearLocalToken(): void {
  localToken = null;
  tokenRequest = null;
}

async function authorizedFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const send = async (token: string) => {
    const headers = new Headers(init.headers);
    headers.set(TOKEN_HEADER, token);
    return fetch(input, {...init, headers});
  };
  let response = await send(await getLocalToken());
  // 401 只重取一次 token，避免失效 token 造成永久失败或无限重试。
  if (response.status === 401) {
    clearLocalToken();
    response = await send(await getLocalToken());
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await authorizedFetch(API + path, {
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
  archive: () => request<Archive>('/archive'),
  archiveWorkspace: (workspaceId: string) =>
    request<Workspace>('/workspaces/' + workspaceId + '/archive', {method: 'POST'}),
  unarchiveWorkspace: (workspaceId: string) =>
    request<Workspace>('/workspaces/' + workspaceId + '/unarchive', {method: 'POST'}),
  archiveConversation: (conversationId: string) =>
    request<Conversation>('/conversations/' + conversationId + '/archive', {method: 'POST'}),
  unarchiveConversation: (conversationId: string) =>
    request<Conversation>('/conversations/' + conversationId + '/unarchive', {method: 'POST'}),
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
    body: {provider_id: string; model: string; thinking: boolean | null; reasoning_level?: string | null},
  ) =>
    request<Conversation>('/conversations/' + conversationId + '/model', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  conversationParticipants: (conversationId: string) =>
    request<ConversationParticipant[]>('/conversations/' + conversationId + '/participants'),
  attachConversationParticipant: (conversationId: string, workspaceExpertId: string) =>
    request<ConversationParticipant>('/conversations/' + conversationId + '/participants', {
      method: 'POST',
      body: JSON.stringify({workspace_expert_id: workspaceExpertId}),
    }),
  detachConversationParticipant: (conversationId: string, workspaceExpertId: string) =>
    request<void>('/conversations/' + conversationId + '/participants/' + workspaceExpertId, {
      method: 'DELETE',
    }),
  updateConversationNextComposition: (
    conversationId: string,
    body: ConversationNextCompositionUpdate,
  ) =>
    request<Conversation>('/conversations/' + conversationId + '/next-composition', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  contextUsage: (conversationId: string) =>
    request<ContextUsage>('/conversations/' + conversationId + '/context-usage'),
  revealWorkspace: (workspaceId: string) =>
    request<void>('/workspaces/' + workspaceId + '/reveal', {method: 'POST'}),
  pickWorkspace: () =>
    request<Workspace | undefined>('/workspaces/pick', {method: 'POST'}),
  renameWorkspace: (workspaceId: string, name: string) =>
    request<Workspace>('/workspaces/' + workspaceId, {
      method: 'PATCH',
      body: JSON.stringify({name}),
    }),
  updateWorkspaceA2UI: (workspaceId: string, enabled: boolean) =>
    request<Workspace>('/workspaces/' + workspaceId, {
      method: 'PATCH',
      body: JSON.stringify({a2ui_enabled: enabled}),
    }),
  activateWorkspace: (workspaceId: string) =>
    request<Workspace>('/workspaces/' + workspaceId + '/activate', {method: 'POST'}),
  runtimeConfig: (workspaceId: string) =>
    request<WorkspaceRuntimeConfig>('/workspaces/' + workspaceId + '/runtime-config'),
  updateRuntimeConfig: (workspaceId: string, body: WorkspaceRuntimeConfigUpdate) =>
    request<WorkspaceRuntimeConfig>('/workspaces/' + workspaceId + '/runtime-config', {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  deleteWorkspace: (workspaceId: string) =>
    request<void>('/workspaces/' + workspaceId, {
      method: 'DELETE',
    }),
  createRun: (conversationId: string, message: string, operationId: string) =>
    request<{run: Run; idempotent_replay: boolean}>('/conversations/' + conversationId + '/runs', {
      method: 'POST',
      body: JSON.stringify({message, operation_id: operationId}),
    }),
  cancel: (runId: string, body: components['schemas']['RunControlRequest']) =>
    request<Run>('/runs/' + runId + '/cancel', {method: 'POST', body: JSON.stringify(body)}),
  runTrace: (runId: string) => request<RunTrace>('/runs/' + runId + '/trace'),
  approve: (runId: string, body: ApprovalRequest) =>
    request<Run>('/runs/' + runId + '/approval', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listProviders: () => request<Provider[]>('/providers'),
  providerPresets: () => request<ProviderPreset[]>('/providers/presets'),
  secretStoreStatus: () => request<SecretStoreStatus>('/providers/secret-store'),
  listExperts: () => request<Expert[]>('/experts'),
  getExpert: (expertId: string) => request<Expert>('/experts/' + expertId),
  createExpert: (body: ExpertCreate) =>
    request<Expert>('/experts', {method: 'POST', body: JSON.stringify(body)}),
  updateExpert: (expertId: string, body: ExpertUpdate) =>
    request<Expert>('/experts/' + expertId, {method: 'PATCH', body: JSON.stringify(body)}),
  archiveExpert: (expertId: string) =>
    request<Expert>('/experts/' + expertId + '/archive', {method: 'POST'}),
  unarchiveExpert: (expertId: string) =>
    request<Expert>('/experts/' + expertId + '/unarchive', {method: 'POST'}),
  deleteExpert: (expertId: string) =>
    request<void>('/experts/' + expertId + '?confirm=true', {method: 'DELETE'}),
  createExpertConversation: (expertId: string, title: string) =>
    request<Conversation>('/experts/' + expertId + '/conversations', {
      method: 'POST',
      body: JSON.stringify({title}),
    }),
  listWorkspaceExperts: (workspaceId: string, archived = false) => {
    const params = new URLSearchParams({workspace_id: workspaceId});
    if (archived) params.set('archived', 'true');
    return request<WorkspaceExpert[]>('/workspace-experts?' + params.toString());
  },
  createWorkspaceExpert: (body: WorkspaceExpertCreate) =>
    request<WorkspaceExpert>('/workspace-experts', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateWorkspaceExpert: (workspaceExpertId: string, body: WorkspaceExpertUpdate) =>
    request<WorkspaceExpert>('/workspace-experts/' + workspaceExpertId, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  syncWorkspaceExpert: (workspaceExpertId: string) =>
    request<WorkspaceExpert>('/workspace-experts/' + workspaceExpertId + '/sync', {
      method: 'POST',
    }),
  archiveWorkspaceExpert: (workspaceExpertId: string) =>
    request<WorkspaceExpert>('/workspace-experts/' + workspaceExpertId + '/archive', {
      method: 'POST',
    }),
  deleteWorkspaceExpert: (workspaceExpertId: string) =>
    request<void>('/workspace-experts/' + workspaceExpertId, {method: 'DELETE'}),
  listMemoryCommits: (query: {
    ownerKind: MemoryOwnerKind;
    ownerId: string;
    reviewStatus?: MemoryCommit['review_status'];
    includeRevoked?: boolean;
    includeDeleted?: boolean;
    limit?: number;
    offset?: number;
  }) => {
    const params = new URLSearchParams({
      owner_kind: query.ownerKind,
      owner_id: query.ownerId,
    });
    if (query.reviewStatus) params.set('review_status', query.reviewStatus);
    if (query.includeRevoked) params.set('include_revoked', 'true');
    if (query.includeDeleted) params.set('include_deleted', 'true');
    if (query.limit) params.set('limit', String(query.limit));
    if (query.offset) params.set('offset', String(query.offset));
    return request<MemoryCommit[]>('/memory-commits?' + params.toString());
  },
  createMemoryCommit: (body: MemoryCommitCreate) =>
    request<MemoryCommit>('/memory-commits', {method: 'POST', body: JSON.stringify(body)}),
  reviewMemoryCommit: (
    commitId: string,
    ownerKind: MemoryOwnerKind,
    ownerId: string,
    body: MemoryCommitReview,
  ) => {
    const params = new URLSearchParams({owner_kind: ownerKind, owner_id: ownerId});
    return request<MemoryCommit>('/memory-commits/' + commitId + '/review?' + params.toString(), {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },
  revokeMemoryCommit: (
    commitId: string,
    ownerKind: MemoryOwnerKind,
    ownerId: string,
    body: MemoryCommitActor = {actor_kind: 'user', actor_id: 'local-user'},
  ) => {
    const params = new URLSearchParams({owner_kind: ownerKind, owner_id: ownerId});
    return request<MemoryCommit>('/memory-commits/' + commitId + '/revoke?' + params.toString(), {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },
  deleteMemoryCommit: (commitId: string, ownerKind: MemoryOwnerKind, ownerId: string) => {
    const params = new URLSearchParams({
      owner_kind: ownerKind,
      owner_id: ownerId,
      actor_kind: 'user',
      actor_id: 'local-user',
    });
    return request<void>('/memory-commits/' + commitId + '?' + params.toString(), {method: 'DELETE'});
  },
  copyMemoryCommit: (commitId: string, body: MemoryCommitCopy) =>
    request<MemoryCommit>('/memory-commits/' + commitId + '/copy', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listConversations: (query: {
    workspaceId?: string;
    expertOwnerId?: string;
    archived?: boolean;
  } = {}) => {
    const params = new URLSearchParams();
    if (query.workspaceId) params.set('workspace_id', query.workspaceId);
    if (query.expertOwnerId) params.set('expert_owner_id', query.expertOwnerId);
    if (query.archived) params.set('archived', 'true');
    const queryString = params.toString();
    return request<Conversation[]>('/conversations' + (queryString ? '?' + queryString : ''));
  },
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
  action: (conversationId: string, action: unknown, operationId: string) =>
    request<{run: Run; idempotent_replay: boolean}>('/conversations/' + conversationId + '/actions', {
      method: 'POST',
      body: JSON.stringify({action, operation_id: operationId}),
    }),
  artifactBlob: async (artifactId: string, query: ArtifactQuery = {}) => {
    const params = new URLSearchParams();
    if (query.conversation_id != null) params.set('conversation_id', query.conversation_id);
    if (query.offset != null) params.set('offset', String(query.offset));
    if (query.limit != null) params.set('limit', String(query.limit));
    const url = API + '/artifacts/' + encodeURIComponent(artifactId);
    const response = await authorizedFetch(params.size ? url + '?' + params : url);
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new ApiError(
        response.status,
        body?.error?.code ?? 'artifact_unavailable',
        body?.error?.message ?? '无法下载产物（' + response.status + '）',
      );
    }
    return response.blob();
  },
};

export async function streamRun(
  runId: string,
  after: number,
  onEvent: (event: RunEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await authorizedFetch(API + '/runs/' + runId + '/events?after=' + after, {signal});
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