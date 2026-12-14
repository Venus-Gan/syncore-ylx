import assert from 'node:assert/strict';
import { execFile, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { appendFile, chmod, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

test('Host 提交合法的关联头，HTTP 失败时非零退出且诊断不包含响应正文', async t => {
  const data = await mkdtemp(join(tmpdir(), 'desktop-log-'));
  t.after(() => rm(data, { recursive: true, force: true }));
  let headers;
  const server = createServer((request, response) => {
    headers = request.headers;
    response.writeHead(500).end('private-response-probe');
  }).listen(0, '127.0.0.1');
  t.after(() => server.close());
  await once(server, 'listening');
  const script = fileURLToPath(new URL('./check_host.mjs', import.meta.url));
  await assert.rejects(promisify(execFile)(process.execPath, [script], {
    env: {
      YUNLINGXI_DESKTOP_URL: 'http://127.0.0.1:' + server.address().port,
      YUNLINGXI_DATA_DIR: data,
    },
  }), error => error.code === 1 && error.stderr.includes('HTTP 500') &&
    !(error.stderr + error.stdout).includes('private-response-probe'));
  assert.match(headers['x-request-id'], /^req_[0-9a-f]{32}$/);
  assert.match(headers['x-operation-id'], /^op_[0-9a-f]{32}$/);
  assert.match(headers.traceparent, /^00-(?!0{32}-)[0-9a-f]{32}-(?!0{16}-)[0-9a-f]{16}-[0-9a-f]{2}$/);
});

const trace_id = 'a'.repeat(32);
const request_id = 'req_' + 'b'.repeat(32);
const operation_id = 'op_' + 'c'.repeat(32);
const envelope = {
  schema_version: 1, timestamp: '2026-12-14T12:00:00.000Z', level: 'INFO',
  service: 'workbench', service_version: '0.1.0', environment: 'local', message: 'probe',
};

async function fixture(t) {
  const data = await mkdtemp(join(tmpdir(), 'desktop logs '));
  t.after(() => rm(data, { recursive: true, force: true }));
  await mkdir(join(data, 'logs'), { mode: 0o700 });
  await writeFile(join(data, 'local-api-token'), 'private-token-probe', { mode: 0o600 });
  return data;
}

async function writeLog(data, service, rows) {
  const lines = rows.map(row => JSON.stringify({ ...envelope, service, ...row }));
  await writeFile(join(data, 'logs', service + '.jsonl'), lines.join('\n') + '\n', { mode: 0o600 });
}

function checkLogs(data, mode, evidence, ...options) {
  return spawnSync('mise', [
    'exec', 'uv@0.13.9', 'python@3.13', '--', 'uv', 'run', '--no-sync', '--frozen',
    '--project', 'packages/contracts', 'python', 'apps/desktop/scripts/check_logs.py', data, mode, ...options,
  ], { cwd: join(import.meta.dirname, '../../..'), input: JSON.stringify(evidence), encoding: 'utf8' });
}

test('fake Run 正常取消时无需超时事件，取消请求仍须关联独立的 request_id', async t => {
  const data = await fixture(t);
  const run = { request_id, trace_id, operation_id, run_id: 'r', attempt_id: 'a', conversation_id: 'c' };
  const cancel_request_id = 'req_' + 'd'.repeat(32);
  const requests = [
    { request_id, method: 'POST', path: '/api/workbench/conversations/c/runs' },
    { request_id: 'req_' + 'e'.repeat(32), method: 'GET', path: '/api/workbench/runs/r/events' },
    { request_id: cancel_request_id, method: 'POST', path: '/api/workbench/runs/r/cancel' },
    { request_id: 'req_' + 'f'.repeat(32), method: 'GET', path: '/api/workbench/runs/r' },
  ].map(request => ({ ...request, trace_id, operation_id, status: 200 }));
  const evidence = {
    marker: 'private-probe', requests, runs: [{ ...run, terminal: 'cancelled', cancel_request_id }],
  };
  const writeHost = () => writeLog(data, 'workbench', [
    { event: 'workbench.starting' },
    ...requests.map(({ method, path, status, ...ids }) => ({
      event: 'http.request_completed', context: { method, path, status }, ...ids,
    })),
    { event: 'run.started', ...run },
    { event: 'run.cancel_requested', ...run, request_id: cancel_request_id },
    { event: 'run.cancelled', ...run },
  ]);
  await writeHost();
  const verify = () => checkLogs(data, 'host', evidence);
  const result = verify();
  assert.equal(result.status, 0, result.stderr);
  evidence.runs[0].cancel_request_id = request_id;
  assert.equal(verify().status, 1);
  evidence.runs[0].cancel_request_id = cancel_request_id;
  // 即使 HTTP 事件与请求各自匹配，也不能脱离同一 Run 的操作和追踪链。
  for (const request of requests) {
    request.operation_id = 'op_' + 'f'.repeat(32);
    await writeHost();
    assert.equal(verify().status, 1);
    request.operation_id = operation_id;
  }
  requests[1].trace_id = 'f'.repeat(32);
  await writeHost();
  assert.equal(verify().status, 1);
});

const starting = { event: 'desktop.host.starting', trace_id, operation_id };
const ready = { ...starting, event: 'desktop.host.ready', request_id, context: { port: 43123 } };
const stopped = { ...starting, event: 'desktop.host.stopped' };

test('D0 只接受 ready.context.port 的有效整数，忽略正文中的回环地址', async t => {
  const data = await fixture(t);
  const first = { ...starting, message: '127.0.0.1:12345' };
  await writeLog(data, 'desktop', [first]);
  const pending = checkLogs(data, 'port');
  assert.equal(pending.status, 0, pending.stderr);
  assert.equal(pending.stdout, '');
  await writeLog(data, 'desktop', [first, ready]);
  const result = checkLogs(data, 'port');
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stdout.trim(), '43123');
  for (const port of [true, '43123', 0, 65536]) {
    await writeLog(data, 'desktop', [first, { ...ready, context: { port } }]);
    const invalid = checkLogs(data, 'port');
    assert.equal(invalid.status, 1);
    assert.equal(invalid.stdout, '');
  }
});

const health = {
  event: 'http.request_completed', request_id, trace_id, operation_id,
  context: { method: 'GET', path: '/api/health', status: 200 },
};
const stopping = { event: 'workbench.stopping' };

test('HTTP 事件必须逐项匹配客户端发送的操作、请求和追踪 ID', async t => {
  const data = await fixture(t);
  const request = { request_id, trace_id, operation_id, ...health.context };
  const evidence = { marker: 'private-probe', requests: [request], runs: [] };
  const verify = () => checkLogs(data, 'host', evidence);
  await writeLog(data, 'workbench', [launch, health]);
  assert.equal(verify().status, 0);
  for (const change of [
    { operation_id: 'op_' + 'e'.repeat(32) }, { operation_id: undefined },
    { trace_id: 'e'.repeat(32) }, { request_id: 'req_' + 'e'.repeat(32) },
  ]) {
    await writeLog(data, 'workbench', [launch, { ...health, ...change }]);
    assert.equal(verify().status, 1);
  }
});

const launch = { event: 'workbench.starting' };
const evidence = { marker: 'private-message-probe', requests: [], runs: [] };
const cancelled = { ...starting, event: 'desktop.host.cancelled' };

for (const mode of ['window', 'signal', 'staging']) {
  test(mode + ' 退出复扫必须拒绝后追加的敏感标记、非法 Envelope 和缺失或重复的停止事件', async t => {
    const data = await fixture(t);
    if (mode !== 'staging') {
      await writeLog(data, 'desktop', [starting, ready, ...(mode === 'signal' ? [cancelled] : []), stopped]);
    }
    const verify = () => checkLogs(data, mode, evidence);
    const rows = [launch, health];
    await writeLog(data, 'workbench', rows);
    assert.equal(checkLogs(data, 'host', evidence).status, 0);
    assert.equal(verify().status, 1);
    const file = join(data, 'logs', 'workbench.jsonl');
    await appendFile(file, JSON.stringify({ ...envelope, ...stopping }) + '\n');
    const clean = verify();
    assert.equal(clean.status, 0, clean.stderr);
    for (const extra of [
      { event: 'late.event', message: evidence.marker }, { event: 'late.event', level: 'INVALID' }, stopping,
    ]) {
      await writeLog(data, 'workbench', [...rows, stopping, extra]);
      const result = verify();
      assert.equal(result.status, 1);
      assert.ok(!(result.stderr + result.stdout).includes(evidence.marker));
    }
  });
}

test('窗口和信号回收必须按序，探活的三个关联 ID 必须与 ready 一致', async t => {
  const data = await fixture(t);
  await writeLog(data, 'workbench', [launch, health, stopping]);
  await writeLog(data, 'desktop', [starting, ready, stopped]);
  const window = checkLogs(data, 'window', evidence);
  assert.equal(window.status, 0, window.stderr);
  assert.equal(checkLogs(data, 'signal', evidence).status, 1);
  await writeLog(data, 'desktop', [starting, ready, cancelled, stopped]);
  const signal = checkLogs(data, 'signal', evidence);
  assert.equal(signal.status, 0, signal.stderr);
  await writeLog(data, 'desktop', [starting, ready, stopped, cancelled]);
  assert.equal(checkLogs(data, 'signal', evidence).status, 1);
  await writeLog(data, 'desktop', [starting, ready, stopped]);
  await writeLog(data, 'workbench', [launch, { ...health, operation_id: 'op_' + 'e'.repeat(32) }, stopping]);
  assert.equal(checkLogs(data, 'window', evidence).status, 1);
});

test('隔离根拒绝敏感值、权限放宽、额外备份及独立日志，诊断不回显敏感值', async t => {
  const data = await fixture(t);
  const path = join(data, 'logs', 'workbench.jsonl');
  const verify = () => checkLogs(data, 'host', evidence);
  for (const message of ['private-token-probe', evidence.marker]) {
    await writeLog(data, 'workbench', [{ ...launch, message }]);
    const result = verify();
    assert.equal(result.status, 1);
    assert.ok(!(result.stdout + result.stderr).includes(message));
  }
  await writeLog(data, 'workbench', [{ ...launch, level: 'INVALID' }]);
  assert.equal(verify().status, 1);
  await writeLog(data, 'workbench', [launch]);
  await chmod(path, 0o644);
  assert.equal(verify().status, 1);
  await chmod(path, 0o600);
  assert.equal(verify().status, 0);
  for (const other of [path + '.6', join(data, 'logs', 'desktop-host-stderr.log'), join(data, 'runtime.log')]) {
    await writeFile(other, 'private-token-probe', { mode: 0o600 });
    const result = verify();
    assert.equal(result.status, 1);
    assert.ok(!(result.stdout + result.stderr).includes('private-token-probe'));
    await rm(other);
  }
});

test('staging 退出复扫拒绝控制台泄漏本次 token 或请求正文', async t => {
  const data = await fixture(t);
  const output = await mkdtemp(join(tmpdir(), 'desktop evidence '));
  t.after(() => rm(output, { recursive: true, force: true }));
  await writeLog(data, 'workbench', [launch, stopping]);
  const verify = () => checkLogs(data, 'staging', evidence, output);
  const captures = ['initialize.log', 'host.stdout.log', 'host.stderr.log', 'check-host.log'];
  for (const file of captures) await writeFile(join(output, file), 'normal output');
  const clean = verify();
  assert.equal(clean.status, 0, clean.stderr);
  for (const file of captures) {
    const secret = file === 'host.stderr.log' ? 'private-token-probe' : evidence.marker;
    await writeFile(join(output, file), secret);
    const result = verify();
    assert.equal(result.status, 1);
    assert.ok(!(result.stderr + result.stdout).includes(secret));
    await writeFile(join(output, file), '');
  }
});

test('退出复扫检查轮转日志中 JSON 转义后的敏感值', async t => {
  const data = await fixture(t);
  await writeLog(data, 'workbench', [stopping]);
  const backup = join(data, 'logs', 'workbench.jsonl.1');
  const verify = () => checkLogs(data, 'staging', evidence);
  const writeBackup = message => writeFile(backup,
    JSON.stringify({ ...envelope, ...launch, context: { nested: [message] } }).replace('private-', 'private\\u002d') + '\n',
    { mode: 0o600 });
  await writeBackup('normal');
  assert.equal(verify().status, 0);
  for (const value of ['private-token-probe', evidence.marker]) {
    await writeBackup(value);
    const result = verify();
    assert.equal(result.status, 1);
    assert.ok(!(result.stderr + result.stdout).includes(value));
  }
});
