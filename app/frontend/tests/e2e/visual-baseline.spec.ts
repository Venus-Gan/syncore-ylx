import {mkdir, rm, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {expect, test} from './fixtures';

/**
 * F0/F1a/F2a 的视觉证据。此用例只允许在全新 E2E 后端上单独运行：
 * F0_F2_EVIDENCE=1 pnpm --filter @syncore-ylx/web exec playwright test \
 *   tests/e2e/visual-baseline.spec.ts
 *
 * 场景使用固定标题与固定目录，不复用 Date.now()；会话时间在测试代理层固定，
 * 仅用于截图可复现，不进入生产源码。旧版 Before 无法在当前提交重放，
 * 因此旧 before 目录已标记为不可采用，见 ../README.md。
 */
const phase = process.env.F0_F2_EVIDENCE_PHASE === 'before' ? 'before' : 'after';
const evidenceEnabled = process.env.F0_F2_EVIDENCE === '1';
const root = resolve('../../.archify/workbench-f0-f2');
const folder = resolve(root, phase);
const workspaceAPath = resolve(root, 'workspaces/evidence-a');
const workspaceBPath = resolve(root, 'workspaces/evidence-b');

const workspaceAName = '证据工作区 A';
const workspaceBName = '证据工作区 B';
const fixtureNames = [workspaceAName, workspaceBName];
const longTitle = '多工作区导航与搜索在超长中文标题下仍需保留完整入口';
const titlesA = [longTitle, '整理本周研究记录'];
const titleB = '第二工作区中的会话';

const fixedTimes = [
  '2026-03-01T10:03:00.000Z',
  '2026-03-01T10:02:00.000Z',
  '2026-03-01T10:01:00.000Z',
];

/** 只改写会话 updated_at，保证截图可复现；其余字段仍来自真实后端。 */
function normalizeConversationTimes(value: unknown, times: Map<string, string>) {
  if (Array.isArray(value)) {
    for (const child of value) normalizeConversationTimes(child, times);
    return;
  }
  if (!value || typeof value !== 'object') return;
  const record = value as Record<string, unknown>;
  if (typeof record.id === 'string' && typeof record.updated_at === 'string') {
    const fixed = times.get(record.id);
    if (fixed) record.updated_at = fixed;
  }
  for (const child of Object.values(record)) normalizeConversationTimes(child, times);
}

test('captures a deterministic, isolated F0/F1a/F2a scene', async ({page, request}) => {
  test.setTimeout(120_000);
  test.skip(
    !evidenceEnabled,
    '视觉证据必须在全新独立 E2E 后端上运行：设置 F0_F2_EVIDENCE=1，并用独立服务或单独 spec 运行。',
  );
  await mkdir(folder, {recursive: true});
  await rm(workspaceAPath, {recursive: true, force: true});
  await rm(workspaceBPath, {recursive: true, force: true});

  const initialWorkspaces = await request.get('/api/workbench/workspaces').then(response => response.json());
  const baseWorkspaces = initialWorkspaces.filter((workspace: {name: string}) => !fixtureNames.includes(workspace.name));
  expect(baseWorkspaces, '证据用例要求全新 E2E 数据：只允许默认 Workspace，发现其他 Workspace 请重启后端').toHaveLength(1);
  const defaultWorkspace = baseWorkspaces[0];
  const initialConversations = await request.get('/api/workbench/conversations').then(response => response.json());
  expect(
    initialConversations.filter((conversation: {workspace_id: string}) => conversation.workspace_id === defaultWorkspace.id).length,
    '证据用例要求默认 Workspace 没有其他测试数据；请用全新 E2E 后端运行',
  ).toBeLessThanOrEqual(1);

  await request.post('/api/workbench/workspaces/' + defaultWorkspace.id + '/activate');
  for (const workspace of initialWorkspaces.filter((item: {name: string}) => fixtureNames.includes(item.name))) {
    expect((await request.post('/api/workbench/workspaces/' + workspace.id + '/archive')).ok()).toBeTruthy();
    expect((await request.delete('/api/workbench/workspaces/' + workspace.id + '?delete_agent_home=true')).ok()).toBeTruthy();
  }

  const workspaceAResponse = await request.post('/api/workbench/workspaces', {
    data: {root_path: workspaceAPath, name: workspaceAName},
  });
  expect(workspaceAResponse.ok()).toBeTruthy();
  const workspaceA = await workspaceAResponse.json();
  const workspaceBResponse = await request.post('/api/workbench/workspaces', {
    data: {root_path: workspaceBPath, name: workspaceBName},
  });
  expect(workspaceBResponse.ok()).toBeTruthy();
  const workspaceB = await workspaceBResponse.json();

  const created: Array<{id: string}> = [];
  for (const data of [
    {title: titlesA[0], workspace_id: workspaceA.id},
    {title: titlesA[1], workspace_id: workspaceA.id},
    {title: titleB, workspace_id: workspaceB.id},
  ]) {
    const response = await request.post('/api/workbench/conversations', {data});
    expect(response.ok()).toBeTruthy();
    created.push(await response.json());
  }

  const allWorkspaces = await request.get('/api/workbench/workspaces').then(response => response.json());
  expect(allWorkspaces.map((workspace: {name: string}) => workspace.name).sort()).toEqual(
    [defaultWorkspace.name, workspaceAName, workspaceBName].sort(),
  );

  const fixedTimesById = new Map<string, string>();
  created.forEach((conversation, index) => {
    fixedTimesById.set(conversation.id, fixedTimes[index] ?? fixedTimes[fixedTimes.length - 1]);
  });
  await page.route('**/api/workbench/**', async route => {
    const response = await route.fetch();
    if (route.request().method() === 'GET' && (response.headers()['content-type'] ?? '').includes('application/json')) {
      const body = await response.json();
      normalizeConversationTimes(body, fixedTimesById);
      await route.fulfill({response, json: body});
      return;
    }
    await route.fulfill({response});
  });

  await page.addInitScript(() => localStorage.setItem('syncore-theme', 'dark'));
  await page.goto('/');
  const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
  const defaultGroup = sidebar.getByRole('region', {name: defaultWorkspace.name});
  await expect(defaultGroup).toBeVisible();
  const defaultCollapse = defaultGroup.getByRole('button', {name: '折叠「' + defaultWorkspace.name + '」'});
  await expect(defaultCollapse).toHaveAttribute('aria-expanded', 'true');
  await defaultCollapse.click();
  await expect(defaultGroup.getByRole('button', {name: '展开「' + defaultWorkspace.name + '」'}))
    .toHaveAttribute('aria-expanded', 'false');
  await expect(defaultGroup.locator('.conversation-item')).toHaveCount(0);

  const groupA = sidebar.getByRole('region', {name: workspaceAName});
  const groupB = sidebar.getByRole('region', {name: workspaceBName});
  await expect(groupA).toBeVisible();
  await expect(groupB).toBeVisible();
  await expect(groupA.locator('.conversation-copy strong')).toHaveText(titlesA);
  await expect(groupB.locator('.conversation-copy strong')).toHaveText([titleB]);
  await page.locator('.conversation-item', {hasText: longTitle}).click();
  await expect(page.getByText('让想法')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');

  const search = sidebar.getByRole('searchbox', {name: '搜索工作区或会话'});
  if (phase === 'after') {
    await expect(search).toBeVisible();
    await expect(page.locator('.conversation-item', {hasText: longTitle}).locator('.conversation-copy strong'))
      .toHaveAttribute('title', longTitle);
  } else {
    await expect(search).toHaveCount(0);
  }
  await page.screenshot({path: folder + '/desktop-dark.png', animations: 'disabled'});

  let smallText: Array<{tag: string; className: string; text: string; fontSize: string}> = [];
  const overflow: Record<string, {viewport: number; scrollWidth: number; bodyScrollWidth: number}> = {};
  let zoomMetrics: Record<string, number | boolean> | null = null;
  let reducedMotion: Record<string, string | boolean> | null = null;

  if (phase === 'after') {
    smallText = await page.evaluate(() => {
      const offenders: Array<{tag: string; className: string; text: string; fontSize: string}> = [];
      for (const element of document.querySelectorAll<HTMLElement>('body *')) {
        if (element.getClientRects().length === 0) continue;
        const ownText = Array.from(element.childNodes)
          .filter(node => node.nodeType === Node.TEXT_NODE)
          .map(node => node.textContent?.trim() ?? '')
          .join('');
        if (!ownText) continue;
        const style = getComputedStyle(element);
        if (parseFloat(style.fontSize) < 11) {
          offenders.push({
            tag: element.tagName.toLowerCase(),
            className: element.className,
            text: ownText.slice(0, 32),
            fontSize: style.fontSize,
          });
        }
      }
      return offenders;
    });
    expect(smallText, JSON.stringify(smallText)).toEqual([]);

    for (const width of [1024, 1200, 1440]) {
      await page.setViewportSize({width, height: 1000});
      overflow[String(width)] = await page.evaluate(() => ({
        viewport: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
      }));
      expect(overflow[String(width)].scrollWidth).toBeLessThanOrEqual(width);
    }
    await page.setViewportSize({width: 1440, height: 1000});
  }

  await page.getByRole('navigation', {name: '一级导航'}).getByRole('button', {name: '设置'}).click();
  await page.getByRole('complementary', {name: '设置导航'}).getByRole('button', {name: '外观'}).click();
  await page.getByRole('radio', {name: /明亮/}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', {name: '返回对话'}).click();
  await page.screenshot({path: folder + '/desktop-light.png', animations: 'disabled'});

  if (phase === 'after') {
    await page.setViewportSize({width: 720, height: 500});
    zoomMetrics = await page.evaluate(() => {
      const visible = (selector: string) => {
        const element = document.querySelector<HTMLElement>(selector);
        if (!element) return false;
        return getComputedStyle(element).display !== 'none' && element.getClientRects().length > 0;
      };
      return {
        viewport: document.documentElement.clientWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
        topbar: visible('.topbar'),
        sidebar: visible('.navigation-panel'),
        composer: visible('.composer'),
        inspector: visible('.inspector-panel'),
      };
    });
    expect(zoomMetrics.viewport).toBe(720);
    expect(zoomMetrics.scrollWidth).toBeLessThanOrEqual(720);
    expect(zoomMetrics.topbar).toBeTruthy();
    expect(zoomMetrics.sidebar).toBeTruthy();
    expect(zoomMetrics.composer).toBeTruthy();
    expect(zoomMetrics.inspector).toBeFalsy();
    await page.screenshot({path: folder + '/zoom-200.png', animations: 'disabled'});
    await page.setViewportSize({width: 1440, height: 1000});

    await page.emulateMedia({reducedMotion: 'reduce'});
    reducedMotion = await page.evaluate(() => ({
      prefersReduce: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration: getComputedStyle(document.querySelector('.ambient-orb-one') as HTMLElement).animationDuration,
      transitionDuration: getComputedStyle(document.querySelector('.app-shell') as HTMLElement).transitionDuration,
    }));
    expect(reducedMotion.prefersReduce).toBeTruthy();
    expect(parseFloat(String(reducedMotion.animationDuration))).toBeLessThanOrEqual(0.001);
    expect(parseFloat(String(reducedMotion.transitionDuration))).toBeLessThanOrEqual(0.001);
    await page.emulateMedia({reducedMotion: 'no-preference'});
  }

  await writeFile(
    folder + '/meta.json',
    JSON.stringify(
      {
        phase,
        acceptedComparison: false,
        viewport: {width: 1440, height: 1000},
        themes: ['dark', 'light'],
        scenario: '全新后端；固定两 Workspace、三个固定标题会话；默认 Workspace 折叠；会话时间固定用于截图',
        fixedTitles: [...titlesA, titleB],
        command: 'F0_F2_EVIDENCE=1 mise exec -- pnpm --filter @syncore-ylx/web exec playwright test tests/e2e/visual-baseline.spec.ts',
        limitations: [
          '必须在全新独立 E2E 后端上单独运行，不能与创建 Workspace/会话的其他 E2E 共用数据。',
          '会话 updated_at 在测试代理层固定，仅用于视觉可复现；其余字段来自真实 API。',
          '旧版 Before 无法在当前提交重放，旧目录已移到 before-unreliable，不作为对比证据。',
        ],
        overflow,
        zoom200: zoomMetrics,
        reducedMotion,
        minVisibleTextPx: 11,
        smallText,
        capturedAt: new Date().toISOString(),
      },
      null,
      2,
    ),
  );

  await request.post('/api/workbench/workspaces/' + defaultWorkspace.id + '/activate');
  for (const workspace of [workspaceA, workspaceB]) {
    expect((await request.post('/api/workbench/workspaces/' + workspace.id + '/archive')).ok()).toBeTruthy();
    expect((await request.delete('/api/workbench/workspaces/' + workspace.id + '?delete_agent_home=true')).ok()).toBeTruthy();
  }
  await rm(workspaceAPath, {recursive: true, force: true});
  await rm(workspaceBPath, {recursive: true, force: true});
});