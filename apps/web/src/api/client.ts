import type {
  Bootstrap,
  Conversation,
  Run,
  RunEvent,
  Snapshot,
} from './types';

const API = '/api/workbench';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API + path, {
    ...init,
    headers: {'Content-Type': 'application/json', ...init?.headers},
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.error?.message ?? '请求失败（' + response.status + '）');
  }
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
