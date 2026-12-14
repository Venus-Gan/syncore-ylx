import {mkdirSync, rmSync} from 'node:fs';
import {delimiter, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {defineConfig} from '@playwright/test';

const backendPort = process.env.SYNCore_E2E_BACKEND_PORT ?? '8000';
const frontendPort = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const e2eRootBase = fileURLToPath(new URL('./.e2e-data', import.meta.url));
const e2eDataDir = process.env.SYNCore_E2E_DATA_DIR
  ?? join(e2eRootBase, 'run-' + Date.now(), 'data');
const e2eWorkspaceDir = process.env.SYNCore_E2E_WORKSPACE_DIR
  ?? join(e2eDataDir, '..', 'workspace');
// Playwright worker 也会重新求值配置；只有首个进程创建运行目录，避免删除已迁移的数据库。
if (!process.env.SYNCore_E2E_DATA_DIR) {
  rmSync(join(e2eDataDir, '..'), {recursive: true, force: true});
  mkdirSync(e2eDataDir, {recursive: true});
  mkdirSync(e2eWorkspaceDir, {recursive: true});
}
process.env.SYNCore_E2E_DATA_DIR = e2eDataDir;
process.env.SYNCore_E2E_WORKSPACE_DIR = e2eWorkspaceDir;
// 让初始 python 就来自项目 venv，避免启动脚本 os.execv 切换解释器后改变 PID。
const backendVenvBin = fileURLToPath(new URL(
  '../backend/.venv/' + (process.platform === 'win32' ? 'Scripts' : 'bin'),
  import.meta.url,
));
const e2eEnv = {
  ...process.env,
  PATH: [backendVenvBin, process.env.PATH].filter(Boolean).join(delimiter),
  SYNCore_E2E_BACKEND_PORT: backendPort,
  SYNCore_E2E_FRONTEND_PORT: frontendPort,
  SYNCore_E2E_DATA_DIR: e2eDataDir,
  SYNCore_E2E_WORKSPACE_DIR: e2eWorkspaceDir,
  // 单 worker 连续跑完整套件会超过产品默认的 240 次/分钟本机限流；
  // 仅测试服务放宽，产品默认值不变，限流本身仍由后端安全测试覆盖。
  SYNCore_RATE_LIMIT_REQUESTS: process.env.SYNCore_RATE_LIMIT_REQUESTS ?? '10000',
};

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 30000,
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: 'http://127.0.0.1:' + frontendPort,
    viewport: {width: 1440, height: 1000},
    trace: 'retain-on-failure',
    channel: process.env.PLAYWRIGHT_CHANNEL === 'chrome' ? 'chrome' : undefined,
  },
  webServer: [
    {
      command: 'python ../scripts/run_backend_for_e2e.py',
      cwd: '.',
      env: e2eEnv,
      url: 'http://127.0.0.1:' + backendPort + '/api/health',
      reuseExistingServer: false,
      timeout: 30000,
    },
    {
      command: 'node ../scripts/run_frontend_for_e2e.mjs',
      cwd: '.',
      env: e2eEnv,
      url: 'http://127.0.0.1:' + frontendPort,
      reuseExistingServer: false,
      timeout: 30000,
    },
  ],
});