// Desktop D0 只复用工作台 API，不创建桌面专属业务契约。
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';

const endpoint = process.env.YUNLINGXI_DESKTOP_URL;
assert(endpoint?.startsWith('http://127.0.0.1:'), '只接受回环 Host 地址');
const controller = new AbortController();
const timer = setTimeout(() => controller.abort(), 60_000);
const headers = token => ({ 'X-Syncore-Token': token });
const fetchJson = async (path, options = {}) => {
  const result = await fetch(new URL(path, endpoint), { ...options, signal: controller.signal });
  const text = await result.text();
  assert.ok(result.ok, path + ' HTTP ' + result.status + ': ' + text);
  return JSON.parse(text);
};
try {
  assert.deepEqual(await fetchJson('/api/health'), { status: 'ok' });
  const { token } = await fetchJson('/api/workbench/local-token');
  assert.match(token, /^[A-Za-z0-9_-]{43}$/);
  const bootstrap = await fetchJson('/api/workbench/bootstrap', { headers: headers(token) });
  assert.ok(Array.isArray(bootstrap.workspaces));
  assert.equal(bootstrap.workspaces.length, 1);
  const conversation = bootstrap.snapshot.conversation;
  assert.ok(conversation?.id);
  const { run } = await fetchJson('/api/workbench/conversations/' + conversation.id + '/runs', {
    method: 'POST',
    headers: { ...headers(token), 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: 'Desktop D0 隔离 SSE 验证',
      operation_id: 'desktop-d0-' + crypto.randomUUID(),
    }),
  });
  const eventResponse = await fetch(new URL('/api/workbench/runs/' + run.id + '/events', endpoint), {
    headers: headers(token),
    signal: controller.signal,
  });
  assert.equal(eventResponse.status, 200);
  assert.match(eventResponse.headers.get('content-type') ?? '', /text\/event-stream/);
  const reader = eventResponse.body.getReader();
  const decoder = new TextDecoder();
  let events = '';
  while (!events.includes('event: run.completed')) {
    const { done, value } = await reader.read();
    assert.equal(done, false, 'SSE 在 run.completed 前关闭');
    events += decoder.decode(value, { stream: true });
    assert.ok(events.length < 1_000_000, 'SSE 未在合理事件量内完成');
  }
  await reader.cancel();
  assert.match(events, /event: run.started/);
  assert.match(events, /event: message.delta/);
  const detail = await fetchJson('/api/workbench/runs/' + run.id, { headers: headers(token) });
  assert.equal(detail.status, 'succeeded');
  const report = {
    health: 'passed', token: 'passed', bootstrap: 'passed',
    workspace_count: bootstrap.workspaces.length, run_status: detail.status, sse: 'passed',
  };
  if (process.env.YUNLINGXI_SMOKE_REPORT) {
    await writeFile(process.env.YUNLINGXI_SMOKE_REPORT, JSON.stringify(report, null, 2) + '\n');
  }
  console.log(JSON.stringify(report));
} finally {
  clearTimeout(timer);
}
