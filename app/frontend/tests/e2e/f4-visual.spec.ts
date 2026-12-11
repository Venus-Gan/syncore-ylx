import {mkdir} from 'node:fs/promises';
import {expect, test} from './fixtures';

const output = '../../.archify/workbench-f4';

test.beforeEach(async ({page, request}) => {
  await mkdir(output, {recursive: true});
  const title = 'F4 ' + Date.now().toString();
  const created = await request.post('/api/workbench/conversations', {data: {title}});
  expect(created.ok()).toBeTruthy();
  await page.addInitScript(() => {
    if (!localStorage.getItem('syncore-theme')) localStorage.setItem('syncore-theme', 'dark');
  });
  await page.goto('/');
  await page.locator('.conversation-item', {hasText: title}).click();
  await expect(page.getByText('从当前工作区开始')).toBeVisible();
});

test('captures HITL approval evidence before any decision', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('heading', {name: '允许写入运行报告？'})).toBeVisible({timeout: 30000});
  await expect(page.getByText('high', {exact: true})).toBeVisible();
  await page.screenshot({path: output + '/f4-hitl-dark.png', fullPage: true, animations: 'disabled'});
});

test('captures Blob artifact after a real approval', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('请求审批并写入报告');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('heading', {name: '允许写入运行报告？'})).toBeVisible({timeout: 30000});
  await page.getByRole('button', {name: '批准继续'}).click();
  await expect(page.getByText(/审批已通过/)).toBeVisible({timeout: 30000});
  await page.getByRole('tab', {name: '产物'}).click();
  const artifact = page.getByRole('button', {name: /run-.*md/}).last();
  await expect(artifact).toBeVisible({timeout: 30000});
  await expect(artifact).toContainText('workspace');
  await artifact.scrollIntoViewIfNeeded();
  await page.screenshot({path: output + '/f4-artifact-dark.png', fullPage: true, animations: 'disabled'});
});

test('captures A2UI disabled state at workspace level', async ({page}) => {
  test.setTimeout(60000);
  await page.getByPlaceholder(/描述一个任务/).fill('展示运行指标表格');
  await page.getByRole('button', {name: '发起运行'}).click();
  await expect(page.getByRole('table', {name: 'Run telemetry'})).toBeVisible({timeout: 40000});
  const toggle = page.getByRole('switch', {name: '启用 A2UI 界面'});
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await expect(page.getByText(/历史界面不会渲染/)).toBeVisible();
  await page.screenshot({path: output + '/f4-a2ui-disabled-dark.png', fullPage: true, animations: 'disabled'});
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
});
