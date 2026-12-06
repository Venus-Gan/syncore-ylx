import {
  type APIRequestContext,
  request as apiRequest,
  test as base,
  expect,
} from '@playwright/test';

type Fixtures = {
  authorization: string;
  request: APIRequestContext;
};

const backendBaseURL = 'http://127.0.0.1:' + (process.env.SYNCore_E2E_BACKEND_PORT ?? '8000');
const directBackend = process.env.SYNCORE_E2E_DIRECT_BACKEND === '1';

/**
 * 默认保持生产等价的 Vite proxy 路径；只有显式设置
 * SYNCORE_E2E_DIRECT_BACKEND=1 时才启用直连 workaround。
 * 两种路径都从真实 local-token 取 token，并由真实安全中间件校验。
 */
export const test = base.extend<Fixtures>({
  authorization: async ({baseURL}, use) => {
    const probe = await apiRequest.newContext({
      baseURL: directBackend ? backendBaseURL : baseURL,
    });
    let token: string;
    try {
      const response = await probe.get('/api/workbench/local-token');
      expect(response.ok()).toBeTruthy();
      const body = await response.json() as {token?: string};
      expect(typeof body.token).toBe('string');
      expect(body.token).toBeTruthy();
      token = body.token!;
    } finally {
      // token 读取完成后立即释放探针连接，不能在整条用例期间占用代理连接池。
      await probe.dispose();
    }
    await use(token);
  },

  request: async ({baseURL, authorization}, use) => {
    const authorized = await apiRequest.newContext({
      baseURL: directBackend ? backendBaseURL : baseURL,
      extraHTTPHeaders: {'X-Syncore-Token': authorization},
    });
    try {
      await use(authorized);
    } finally {
      await authorized.dispose();
    }
  },

  page: async ({page, authorization}, use) => {
    // page.request 与浏览器 fetch 共用 context 头，保证所有 Playwright 请求统一授权。
    await page.context().setExtraHTTPHeaders({'X-Syncore-Token': authorization});
    if (directBackend) {
      // 仅在显式开关下绕过 Vite dev proxy，用于隔离代理层问题。
      await page.route('**/api/workbench/**', async route => {
        const source = new URL(route.request().url());
        await route.continue({url: backendBaseURL + source.pathname + source.search});
      });
    }
    await use(page);
  },
});

export {expect};
