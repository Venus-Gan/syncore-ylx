import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {clearLocalToken, getLocalToken, streamRun, workbenchApi} from './client';
import type {RunEvent} from './types';

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

function sseResponse(chunks: string[]) {
  const encoder = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(stream, {status: 200});
}

function installFetch(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith('/api/workbench/local-token')) {
      return Promise.resolve(jsonResponse({token: 'local-secret'}));
    }
    return handler(url, init);
  });
  vi.stubGlobal('fetch', mock);
  return mock;
}

function headerOf(init: RequestInit | undefined, name: string) {
  return new Headers(init?.headers).get(name);
}

beforeEach(() => clearLocalToken());
afterEach(() => {
  clearLocalToken();
  vi.unstubAllGlobals();
});

describe('local token authorization', () => {
  it('deduplicates concurrent token reads and keeps the token out of request URLs', async () => {
    let release!: (value: Response) => void;
    const pending = new Promise<Response>(resolve => { release = resolve; });
    const fetchMock = vi.fn((input: RequestInfo | URL) =>
      String(input).endsWith('/api/workbench/local-token')
        ? pending
        : Promise.resolve(jsonResponse({})));

    vi.stubGlobal('fetch', fetchMock);
    const first = getLocalToken();
    const second = getLocalToken();
    release(jsonResponse({token: 'deduped-token'}));
    await expect(Promise.all([first, second])).resolves.toEqual(['deduped-token', 'deduped-token']);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/workbench/local-token');
  });

  it('retries a failed token read once and does not cache the failure', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({error: 'down'}, 503))
      .mockResolvedValueOnce(jsonResponse({token: 'retry-token'}))
      .mockResolvedValueOnce(jsonResponse({error: 'down'}, 503))
      .mockResolvedValueOnce(jsonResponse({error: 'down'}, 503))
      .mockResolvedValueOnce(jsonResponse({token: 'later-token'}));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getLocalToken()).resolves.toBe('retry-token');
    expect(fetchMock).toHaveBeenCalledTimes(2);

    clearLocalToken();
    await expect(getLocalToken()).rejects.toThrow('无法读取本地访问令牌');
    expect(fetchMock).toHaveBeenCalledTimes(4);
    await expect(getLocalToken()).resolves.toBe('later-token');
    expect(fetchMock).toHaveBeenCalledTimes(5);
  });

  it('adds the token header to API and SSE requests', async () => {
    const event = {
      version: '1',
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      operation_id: 'operation-12345678',
      seq: 1,
      type: 'run.completed',
      payload: {status: 'succeeded'},
    };
    const fetchMock = installFetch(async (url, init) => {
      if (url.includes('/runs/run-1/events')) {
        const wire = 'event: run.completed\ndata: ' + JSON.stringify(event) + '\n\n';
        return sseResponse([wire.slice(0, 19), wire.slice(19)]);
      }
      return jsonResponse({bootstrap: true});
    });
    const received: RunEvent[] = [];
    await streamRun('run-1', 0, item => received.push(item), new AbortController().signal);
    await workbenchApi.bootstrap();

    expect(received).toEqual([event]);
    expect(headerOf(fetchMock.mock.calls[1][1], 'X-Syncore-Token')).toBe('local-secret');
    expect(headerOf(fetchMock.mock.calls[2][1], 'X-Syncore-Token')).toBe('local-secret');
    expect(String(fetchMock.mock.calls[2][0])).not.toContain('local-secret');
  });

  it('preserves execution IDs and sequence across split SSE chunks', async () => {
    const ids = {execution_id: 'execution-1', attempt_id: 'attempt-1', tool_call_id: 'tool-1'};
    const envelope = {
      version: '1' as const,
      run_id: 'run-1',
      operation_id: 'operation-12345678',
      conversation_id: 'conversation-1',
      attempt_id: ids.attempt_id,
    };
    const events: RunEvent[] = [
      {...envelope, seq: 2, type: 'execution.started', payload: {...ids, identity: null}},
      {...envelope, seq: 3, type: 'execution.stdout', payload: {...ids, sequence: 2, data: 'ok'}},
      {...envelope, seq: 4, type: 'execution.stderr', payload: {...ids, sequence: 3, data: 'warning'}},
      {
        ...envelope,
        seq: 5,
        type: 'execution.exited',
        payload: {
          ...ids, exit_code: 0, duration_ms: 10, timed_out: false, cancelled: false,
          unknown_side_effects: false, output_limit_reached: false, output_truncated: false, artifact_ids: [],
        },
      },
    ];
    const wire = events.map(event => 'event: ' + event.type + '\ndata: ' + JSON.stringify(event) + '\n\n').join('');
    installFetch(async () => sseResponse([wire.slice(0, 72), wire.slice(72)]));
    const received: RunEvent[] = [];
    await streamRun('run-1', 1, item => received.push(item), new AbortController().signal);
    expect(received).toEqual(events);
  });

  it('refreshes an invalid token exactly once after a 401', async () => {
    let tokenReads = 0;
    let apiCalls = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/local-token')) {
        tokenReads += 1;
        return Promise.resolve(jsonResponse({token: 'token-' + tokenReads}));
      }
      apiCalls += 1;
      return Promise.resolve(apiCalls === 1 ? jsonResponse({}, 401) : jsonResponse({ok: true}));
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(workbenchApi.bootstrap()).resolves.toEqual({ok: true});
    expect(tokenReads).toBe(2);
    expect(apiCalls).toBe(2);
    expect(headerOf(fetchMock.mock.calls[3][1], 'X-Syncore-Token')).toBe('token-2');
  });

  it('manages experts and their direct conversations through the new APIs', async () => {
    const calls: Array<{url: string; init?: RequestInit}> = [];
    installFetch(async (url, init) => {
      calls.push({url, init});
      if (url.endsWith('/conversations')) return jsonResponse({id: 'conversation-1', expert_owner_id: 'expert-1'});
      if (url.includes('/conversations?')) return jsonResponse([{id: 'conversation-1'}]);
      if (url.endsWith('/archive') || url.endsWith('/unarchive')) return jsonResponse({id: 'expert-1'});
      if (url.endsWith('/experts/expert-1?confirm=true')) return new Response(null, {status: 204});
      if (url.endsWith('/experts')) {
        return jsonResponse((init?.method ?? 'GET') === 'POST' ? {id: 'expert-2'} : [{id: 'expert-1'}]);
      }
      return jsonResponse({id: 'expert-1'});
    });

    await expect(workbenchApi.listExperts()).resolves.toEqual([{id: 'expert-1'}]);
    await expect(workbenchApi.getExpert('expert-1')).resolves.toEqual({id: 'expert-1'});
    await expect(workbenchApi.createExpert({
      name: '新专家',
      prompt: '提示词',
      source_workspace_id: 'workspace-1',
    })).resolves.toEqual({id: 'expert-2'});
    await expect(workbenchApi.updateExpert('expert-1', {name: '新名称'})).resolves.toEqual({id: 'expert-1'});
    await expect(workbenchApi.archiveExpert('expert-1')).resolves.toEqual({id: 'expert-1'});
    await expect(workbenchApi.unarchiveExpert('expert-1')).resolves.toEqual({id: 'expert-1'});
    await expect(workbenchApi.deleteExpert('expert-1')).resolves.toBeUndefined();
    await expect(workbenchApi.createExpertConversation('expert-1', '直属会话')).resolves.toEqual({
      id: 'conversation-1',
      expert_owner_id: 'expert-1',
    });
    await expect(workbenchApi.listConversations({expertOwnerId: 'expert-1'})).resolves.toEqual([
      {id: 'conversation-1'},
    ]);

    expect(calls.map(call => String(call.url))).toEqual([
      '/api/workbench/experts',
      '/api/workbench/experts/expert-1',
      '/api/workbench/experts',
      '/api/workbench/experts/expert-1',
      '/api/workbench/experts/expert-1/archive',
      '/api/workbench/experts/expert-1/unarchive',
      '/api/workbench/experts/expert-1?confirm=true',
      '/api/workbench/experts/expert-1/conversations',
      '/api/workbench/conversations?expert_owner_id=expert-1',
    ]);
    expect(calls[2].init?.method).toBe('POST');
    expect(JSON.parse(String(calls[2].init?.body))).toEqual({
      name: '新专家',
      prompt: '提示词',
      source_workspace_id: 'workspace-1',
    });
    expect(calls[3].init?.method).toBe('PATCH');
    expect(JSON.parse(String(calls[3].init?.body))).toEqual({name: '新名称'});
    expect(calls[4].init?.method).toBe('POST');
  });

  it('scopes spool downloads and zero-based byte pages to the current conversation', async () => {
    const fetchMock = installFetch(async () => new Response(new Uint8Array([0, 255]), {
      headers: {'Content-Type': 'application/octet-stream', 'X-Artifact-Size': '9'},
    }));
    await workbenchApi.artifactBlob('spool-1', {conversation_id: 'owner:1'});
    const page = await workbenchApi.artifactBlob('spool-1', {conversation_id: 'owner:1', offset: 0, limit: 2});
    expect(fetchMock.mock.calls[1][0]).toBe('/api/workbench/artifacts/spool-1?conversation_id=owner%3A1');
    expect(fetchMock.mock.calls[2][0]).toBe('/api/workbench/artifacts/spool-1?conversation_id=owner%3A1&offset=0&limit=2');
    expect(headerOf(fetchMock.mock.calls[2][1], 'X-Syncore-Token')).toBe('local-secret');
    const buffer = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result as ArrayBuffer);
      reader.onerror = () => reject(reader.error);
      reader.readAsArrayBuffer(page);
    });
    expect(new Uint8Array(buffer)).toEqual(new Uint8Array([0, 255]));
  });

  it('downloads an artifact as an authorized Blob', async () => {
    const fetchMock = installFetch(async (url) => {
      if (url.endsWith('/artifacts/artifact-1')) {
        return new Response(new Blob(['report']), {status: 200, headers: {'Content-Type': 'text/markdown'}});
      }
      return jsonResponse({}, 404);
    });
    const blob = await workbenchApi.artifactBlob('artifact-1');
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.size).toBeGreaterThan(0);
    expect(headerOf(fetchMock.mock.calls[1][1], 'X-Syncore-Token')).toBe('local-secret');
  });
});


it('sends the selected attempt and an independent operation for cancel', async () => {
  const body = {attempt_id: 'attempt-A', operation_id: 'cancel-operation', source: 'web'} as const;
  installFetch(async (url, init) => {
    expect(url).toBe('/api/workbench/runs/run-1/cancel');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual(body);
    return jsonResponse({});
  });
  await workbenchApi.cancel('run-1', body);
});
