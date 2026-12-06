import {existsSync} from 'node:fs';
import {resolve} from 'node:path';

import {defineConfig} from '@playwright/test';

const backendPort = process.env.SYNCore_E2E_BACKEND_PORT ?? '8000';
const frontendPort = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const e2eEnv = {
  ...process.env,
  SYNCore_E2E_BACKEND_PORT: backendPort,
  SYNCore_E2E_FRONTEND_PORT: frontendPort,
};

// 固定使用项目 venv 的解释器，避免 PATH 上的 python launcher 再派生一层子进程。
// Playwright 在 Windows 关闭 webServer 时只能强制结束进程树；多一层 launcher 时
// 内层 uvicorn 可能继续持有 stdio，导致 teardown 一直等待。
const backendDir = resolve(import.meta.dirname, 'backend');
const backendPython = resolve(
  backendDir,
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);
const backendCommand = existsSync(backendPython)
  ? `"${backendPython}" scripts/run_backend_for_e2e.py`
  : 'python scripts/run_backend_for_e2e.py';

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
      command: backendCommand,
      cwd: '.',
      env: e2eEnv,
      url: 'http://127.0.0.1:' + backendPort + '/api/health',
      reuseExistingServer: false,
      timeout: 30000,
    },
    {
      command: 'node scripts/run_frontend_for_e2e.mjs',
      cwd: '.',
      env: e2eEnv,
      url: 'http://127.0.0.1:' + frontendPort,
      reuseExistingServer: false,
      timeout: 30000,
    },
  ],
});