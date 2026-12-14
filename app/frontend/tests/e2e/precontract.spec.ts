import {execFileSync, spawn} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {expect, test} from './fixtures';

const repoRoot = resolve(process.cwd(), '../..');
// Windows 的 venv 解释器在 Scripts/python.exe；硬编码 POSIX 的 bin/python 会在 CI 上 ENOENT。
const python = join(
  repoRoot,
  'app',
  'backend',
  '.venv',
  process.platform === 'win32' ? 'Scripts' : 'bin',
  process.platform === 'win32' ? 'python.exe' : 'python',
);
const seed = join(repoRoot, 'app', 'backend', 'tests', 'precontract_e2e_seed.py');

function fileHash(path: string) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function treeHash(root: string): string {
  const digest = createHash('sha256');
  const walk = (directory: string) => {
    for (const entry of readdirSync(directory).sort()) {
      const path = join(directory, entry);
      const relative = path.slice(root.length + 1).replaceAll('\\', '/');
      const stat = statSync(path);
      if (stat.isDirectory()) {
        digest.update('D:' + relative + '\n');
        walk(path);
      } else if (stat.isFile()) {
        digest.update('F:' + relative + ':' + fileHash(path) + '\n');
      }
    }
  };
  walk(root);
  return digest.digest('hex');
}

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

test('0017 pre-contract 副本从快照恢复并在隔离数据根验收', async ({page}) => {
  const root = mkdtempSync(join(tmpdir(), 'syncore-precontract-'));
  const sourceData = join(root, 'production', 'data');
  const restoreData = join(root, 'restore');
  const seeded = JSON.parse(
    execFileSync(python, [seed, sourceData, restoreData], {cwd: repoRoot, encoding: 'utf8'}),
  );
  expect(seeded.revision).toBe('0017_h2_rewrite_history_ownership');
  // Windows 会返回 8.3 短路径（RUNNER~1），必须 realpath 后才与 Node 侧路径可比。
  expect(realpathSync.native(seeded.restore_db)).toBe(realpathSync.native(join(restoreData, 'workbench.db')));

  const sourceDb = seeded.source_database as string;
  const sourceHomes = seeded.source_homes as Record<string, string>;
  const before = {
    data: treeHash(seeded.source_data),
    database: fileHash(sourceDb),
    workspace: treeHash(seeded.source_workspace),
    homes: Object.fromEntries(Object.entries(sourceHomes).map(([id, path]) => [id, treeHash(path)])),
  };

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
        SYNCore_DATA_DIR: restoreData,
        SYNCore_WORKSPACE_DIR: seeded.restore_workspace,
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
    // fixture 的 page 默认给所有请求加了 8000 后端 token；这里必须清掉。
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
    await new Promise(resolvePromise => setTimeout(resolvePromise, 300));
    const after = {
      data: treeHash(seeded.source_data),
      database: fileHash(sourceDb),
      workspace: treeHash(seeded.source_workspace),
      homes: Object.fromEntries(Object.entries(sourceHomes).map(([id, path]) => [id, treeHash(path)])),
    };
    expect(after).toEqual(before);

    const sourceDatabase = new DatabaseSync(sourceDb);
    try {
      expect(sourceDatabase.prepare('SELECT version_num FROM alembic_version').get()?.version_num).toBe(
        '0017_h2_rewrite_history_ownership',
      );
      expect(sourceDatabase.prepare('SELECT COUNT(*) AS count FROM agent_profiles').get()?.count).toBe(2);
    } finally {
      sourceDatabase.close();
    }

    const restoreDatabase = new DatabaseSync(join(restoreData, 'workbench.db'));
    try {
      const paths = restoreDatabase.prepare(
        "SELECT 'wrc.runtime_home' AS field, runtime_home AS path FROM workspace_runtime_configs "
        + "UNION ALL SELECT 'wrc.legacy_agent_home', legacy_agent_home FROM workspace_runtime_configs "
        + "UNION ALL SELECT 'expert.agent_home', agent_home FROM experts "
        + "UNION ALL SELECT 'expert.working_root', working_root FROM experts "
        + "UNION ALL SELECT 'mapping.legacy_agent_home', legacy_agent_home FROM legacy_profile_expert_map "
        + "UNION ALL SELECT 'workspace.root_path', root_path FROM workspaces",
      ).all() as Array<{field: string; path: string}>;
      expect(paths.length).toBeGreaterThan(0);
      const restoreRoot = realpathSync.native(restoreData);
      const sourceData = realpathSync.native(seeded.source_data);
      const sourceWorkspace = realpathSync.native(seeded.source_workspace);
      for (const item of paths) {
        // 统一 realpath 归一化，避免 Windows 8.3 短路径与长路径前缀比较误判。
        const actual = realpathSync.native(item.path);
        expect(actual.startsWith(restoreRoot), `${item.field} 必须位于恢复目录: ${item.path}`).toBe(true);
        expect(actual.includes(sourceData), `${item.field} 残留生产数据根`).toBe(false);
        expect(actual.includes(sourceWorkspace), `${item.field} 残留生产 Workspace`).toBe(false);
      }
      const expertRoots = paths.filter(item => item.field === 'expert.working_root');
      expect(expertRoots.length).toBeGreaterThan(0);
    } finally {
      restoreDatabase.close();
      rmSync(root, {recursive: true, force: true});
    }
  }
});