import {describe, expect, it, vi} from 'vitest';
import {streamRun} from './client';
import type {RunEvent} from './types';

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

describe('streamRun', () => {
  it('parses named SSE events across chunk boundaries', async () => {
    const event = {
      version: '1',
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      operation_id: 'operation-12345678',
      seq: 1,
      type: 'run.completed',
      payload: {status: 'succeeded'},
    };
    const wire = 'event: run.completed\ndata: ' + JSON.stringify(event) + '\nretry: 1000\n\n';
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([wire.slice(0, 19), wire.slice(19)])));
    const received: RunEvent[] = [];
    await streamRun('run-1', 0, item => received.push(item), new AbortController().signal);
    expect(received).toEqual([event]);
  });

  it('rejects an unavailable event stream', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, {status: 503})));
    await expect(streamRun('run-1', 0, () => undefined, new AbortController().signal))
      .rejects.toThrow('无法订阅 Run 事件');
  });
});
