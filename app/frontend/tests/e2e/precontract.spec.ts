import {execFileSync, spawn} from 'node:child_process';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {expect, test} from './fixtures';

const repoRoot = resolve(process.cwd(), '../..');
const python = join(repoRoot, 'app', 'backend', '.venv', 'bin', 'python');
const seed = join(repoRoot, 'app', 'backend', 'tests', 'precontract_e2e_seed.py');

async function waitForBackend(port: number) {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/workbench/local-token`);
      if (response.ok) return;
    } catch {
      // 服务尚未监听；继续轮询。
    }
    await new Promise(resolvePromise => setTimeout(resolvePromise, 100));
  }
  throw new Error('pre-contract 后端未在超时内启动');
}

test('0017 pre-contract 副本可用浏览器读取历史且不应用 0018', async ({page}) => {
  const root = mkdtempSync(join(tmpdir(), 'syncore-precontract-'));
  const dataDir = join(root, 'data');
  const seeded = JSON.parse(execFileSync(python, [seed, dataDir], {cwd: repoRoot, encoding: 'utf8'}));
  expect(seeded.revision).toBe('0017_h2_rewrite_history_ownership');

  const port = 18000 + Math.floor(Math.random() * 1000);
  const server = spawn(
    python,
    [
      '-m', 'uvicorn', 'main:app',
      '--app-dir', join(repoRoot, 'app', 'backend', 'src'),
      '--host', '127.0.0.1',
      '--port', String(port),
      '--log-level', 'warning',
    ],
    {
      cwd: repoRoot,
      env: {
        ...process.env,
        PYTHONPATH: join(repoRoot, 'app', 'backend', 'src'),
        SYNCore_DATA_DIR: dataDir,
        SYNCore_WORKSPACE_DIR: seeded.workspace_dir,
        SYNCore_RUNTIME: 'fake',
        SYNCore_SECRET_STORE: 'file',
        SYNCore_STREAM_DELAY: '0.001',
        SYNCore_WEB_ORIGIN: `http://127.0.0.1:${port}`,
        SYNCore_H2_PRECONTRACT_ACCEPTANCE: '1',
        OPENAI_API_KEY: '',
        OPENAI_BASE_URL: 'http://127.0.0.1:9/v1',
      },
      stdio: 'ignore',
    },
  );

  try {
    await waitForBackend(port);
    // fixture 的 page 默认给所有请求加了 8000 后端 token；这里必须清掉，
    // 让前端从当前 pre-contract 端口重新获取 token。
    await page.context().setExtraHTTPHeaders({});
    const expertRequests: string[] = [];
    const profileRequests: string[] = [];
    page.on('request', incoming => {
      const path = new URL(incoming.url()).pathname;
      if (path.endsWith('/api/workbench/experts')) expertRequests.push(path);
      if (path.includes('/profiles')) profileRequests.push(path);
    });

    await page.goto(`http://127.0.0.1:${port}/`);
    const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
    await expect(sidebar.getByText('Precontract Workspace 会话')).toBeVisible();
    const expertRow = sidebar.locator('.conversation-item', {hasText: 'Precontract Expert 会话'});
    await expect(expertRow).toContainText('专家 · Precontract Expert');
    await expect.poll(() => expertRequests.length).toBeGreaterThan(0);
    expect(profileRequests).toEqual([]);
  } finally {
    server.kill('SIGTERM');
    await new Promise(resolvePromise => setTimeout(resolvePromise, 200));
    const database = new DatabaseSync(join(dataDir, 'workbench.db'));
    try {
      expect(database.prepare('SELECT version_num FROM alembic_version').get()?.version_num).toBe(
        '0017_h2_rewrite_history_ownership',
      );
      expect(database.prepare('SELECT COUNT(*) AS count FROM agent_profiles').get()?.count).toBe(2);
    } finally {
      database.close();
      rmSync(root, {recursive: true, force: true});
    }
  }
});
