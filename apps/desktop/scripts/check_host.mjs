// Desktop D0 只复用工作台 API，不创建桌面专属业务契约。
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { isAbsolute, resolve } from 'node:path';

const endpoint = process.env.YUNLINGXI_DESKTOP_URL;
const data = process.env.YUNLINGXI_DATA_DIR;
const controller = new AbortController();
const timer = setTimeout(() => controller.abort(), 60_000);
const id = () => crypto.randomUUID().replaceAll('-', '');
const newOperation = () => ({ operation_id: 'op_' + id(), trace_id: id() });
const marker = 'desktop-private-' + id();
const requests = [];
const runs = [];
let token;

async function request(path, { body, method = 'GET', operation = newOperation() } = {}) {
  const request_id = 'req_' + id();
  const result = await fetch(new URL(path, endpoint), {
    method, signal: controller.signal, redirect: 'error',
    headers: {
      'X-Request-ID': request_id, 'X-Operation-ID': operation.operation_id,
      traceparent: '00-' + operation.trace_id + '-' + id().slice(0, 16) + '-01',
      ...(token && { 'X-Syncore-Token': token }),
      ...(body && { 'Content-Type': 'application/json' }),
    },
    body: JSON.stringify(body),
  });
  if (!result.ok) throw new Error('Host HTTP ' + result.status);
  assert.equal(result.headers.get('x-request-id'), request_id);
  assert.equal(result.headers.get('x-trace-id'), operation.trace_id);
  requests.push({ request_id, ...operation, path, method, status: result.status });
  return result;
}

async function fetchJson(path, options) {
  return (await request(path, options)).json();
}

async function checkRun(conversation_id, status) {
  const operation = newOperation();
  const { operation_id } = operation;
  const message = (status === 'failed' ? '模拟 Provider 401 ' : 'Desktop D0 隔离 SSE 验证 ') + marker;
  const { run } = await fetchJson('/api/workbench/conversations/' + conversation_id + '/runs', {
    method: 'POST', operation, body: { message, operation_id },
  });
  const request_id = requests.at(-1).request_id;
  const resource = '/api/workbench/runs/' + run.id;
  let cancel_request_id;
  const response = await request(resource + '/events', { operation });
  assert.match(response.headers.get('content-type') ?? '', /text\/event-stream/);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const terminal = status === 'succeeded' ? 'completed' : status;
  let events = '';
  while (!events.includes('\nevent: run.' + terminal + '\n')) {
    const { done, value } = await reader.read();
    assert.ok(!done);
    events += decoder.decode(value, { stream: true });
    assert.ok(events.length < 1_000_000);
    // 从公开 SSE 确认已进入 running，避免在执行前取消。继续读同一条流直到终态。
    if (status === 'cancelled' && !cancel_request_id && events.includes('\nevent: run.started\n')) {
      await fetchJson(resource + '/cancel', { method: 'POST', operation });
      cancel_request_id = requests.at(-1).request_id;
    }
  }
  await reader.cancel();
  assert.match(events, /event: run.started/);
  if (status === 'succeeded') assert.match(events, /event: message.delta/);
  const detail = await fetchJson(resource, { operation });
  assert.equal(detail.status, status);
  assert.equal(detail.operation_id, operation_id);
  assert.equal(detail.conversation_id, conversation_id);
  assert.equal(detail.attempts.length, 1);
  runs.push({
    run_id: run.id, attempt_id: detail.attempts[0].id, conversation_id, ...operation,
    request_id, cancel_request_id, terminal,
  });
}

try {
  assert.ok(/^http:\/\/127\.0\.0\.1:\d+$/.test(endpoint) && isAbsolute(data));
  const health = await fetchJson('/api/health');
  assert.deepEqual(health, { status: 'ok' });
  const page = await request('/');
  assert.equal(page.status, 200);
  assert.match(await page.text(), /<div id="root"><\/div>/);
  ({ token } = await fetchJson('/api/workbench/local-token'));
  assert.match(token, /^[A-Za-z0-9_-]{43}$/);
  const bootstrap = await fetchJson('/api/workbench/bootstrap');
  assert.ok(Array.isArray(bootstrap.workspaces));
  assert.equal(bootstrap.workspaces.length, 1);
  const conversation = bootstrap.snapshot.conversation;
  assert.ok(conversation?.id);
  for (const status of ['succeeded', 'failed', 'cancelled']) await checkRun(conversation.id, status);

  // 复用契约工程的 Draft 2020-12 校验器；只向 stdin 传验收关联值，不传 token。
  const evidence = JSON.stringify({ requests, runs, marker });
  const validation = spawnSync('mise', [
    'exec', 'uv@0.13.9', 'python@3.13', '--', 'uv', 'run', '--no-sync', '--frozen',
    '--project', 'packages/contracts', 'python',
    'apps/desktop/scripts/check_logs.py', data, 'host',
  ], { cwd: resolve(import.meta.dirname, '../../..'), input: evidence,
    timeout: 30_000, stdio: ['pipe', 'ignore', 'inherit'] });
  assert.equal(validation.status, 0);
  const report = {
    health: 'passed', static_web: 'passed', token: 'passed', bootstrap: 'passed',
    workspace_count: bootstrap.workspaces.length, run_status: 'succeeded', sse: 'passed',
    host_logs: 'passed', failed_run: 'passed', cancelled_run: 'passed',
  };
  if (process.env.YUNLINGXI_SMOKE_REPORT) {
    await writeFile(process.env.YUNLINGXI_SMOKE_REPORT, JSON.stringify(report, null, 2) + '\n');
  }
  // 退出后复扫沿用本轮关联值和敏感标记，仅经专用管道传递，不写入验收报告。
  if (process.argv.includes('--log-evidence-fd3')) writeFileSync(3, evidence);
  console.log(JSON.stringify(report));
} catch (error) {
  // 解析错误和断言异常可能附带完整响应、token 或 SSE 正文。
  console.error(/^Host HTTP \d{3}$/.test(error.message) ? error.message : 'Host HTTP/SSE 或日志验收失败');
  process.exitCode = 1;
} finally {
  clearTimeout(timer);
}
