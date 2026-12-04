import {defineConfig} from '@playwright/test';

const backendPort = process.env.SYNCore_E2E_BACKEND_PORT ?? '8000';
const frontendPort = process.env.SYNCore_E2E_FRONTEND_PORT ?? '5173';
const e2eEnv = {
  ...process.env,
  SYNCore_E2E_BACKEND_PORT: backendPort,
  SYNCore_E2E_FRONTEND_PORT: frontendPort,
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
      command: 'python scripts/run_backend_for_e2e.py',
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