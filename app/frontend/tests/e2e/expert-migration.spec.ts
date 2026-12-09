import {mkdirSync, rmSync} from 'node:fs';
import {join} from 'node:path';
import {randomUUID} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import {expect, test} from './fixtures';

const now = () => new Date().toISOString();

test('旧 Expert 直属会话在现有侧栏可见且浏览器不再请求 /profiles', async ({page, request}) => {
  const dataDir = process.env.SYNCore_E2E_DATA_DIR;
  expect(dataDir).toBeTruthy();
  const bootstrap = await request.get('/api/workbench/bootstrap').then(response => response.json());
  const workspaceId = bootstrap.current_workspace_id as string;
  expect(typeof workspaceId).toBe('string');
  const expertId = randomUUID().replaceAll('-', '');
  const legacyId = randomUUID().replaceAll('-', '');
  const conversationId = randomUUID().replaceAll('-', '');
  const title = '专家直属历史会话';
  const expertHome = join(dataDir!, 'experts', expertId);
  const db = new DatabaseSync(join(dataDir!, 'workbench.db'));
  mkdirSync(expertHome, {recursive: true});

  try {
    db.exec('PRAGMA foreign_keys = ON');
    const timestamp = now();
    db.prepare(
      'INSERT INTO experts (id, kind, name, description, prompt, provider_id, model, thinking, '
      + 'reasoning_level, runtime_revision, agent_home, archived_at, created_at, updated_at) '
      + 'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
    ).run(
      expertId, 'custom', 'E2E 专家', '迁移前的直属专家', '专家提示词', null,
      'deepseek-chat', null, null, 1, expertHome, null, timestamp, timestamp,
    );
    db.prepare(
      'INSERT INTO agent_profiles (id, workspace_id, kind, name, model, prompt, provider_id, '
      + 'thinking, reasoning_level, runtime_revision, agent_home, created_at, updated_at) '
      + 'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
    ).run(
      legacyId, workspaceId, 'expert', 'E2E 专家', 'deepseek-chat', '旧提示词', null,
      null, null, 1, expertHome, timestamp, timestamp,
    );
    db.prepare(
      'INSERT INTO legacy_profile_expert_map (legacy_profile_id, expert_id, source_workspace_id, '
      + 'legacy_agent_home, created_at) VALUES (?, ?, ?, ?, ?)',
    ).run(legacyId, expertId, workspaceId, expertHome, timestamp);
    db.prepare(
      'INSERT INTO conversations (id, profile_id, workspace_id, expert_owner_id, title, title_source, '
      + 'provider_id, model, thinking, reasoning_level, archived_at, created_at, updated_at) '
      + 'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
    ).run(
      conversationId, legacyId, null, expertId, title, 'manual', null, null, null,
      null, null, timestamp, timestamp,
    );
    const removed_profile_requests: string[] = [];
    page.on('request', incoming => {
      if (new URL(incoming.url()).pathname.includes('/profiles')) removed_profile_requests.push(incoming.url());
    });

    await page.goto('/');
    const sidebar = page.getByRole('complementary', {name: '工作区与会话'});
    const row = sidebar.locator('.conversation-item', {hasText: title});
    await expect(row).toBeVisible();
    await expect(row).toContainText('专家 · E2E 专家');
    await row.click();

    await expect(page.locator('.stage-ruler')).toContainText(conversationId.slice(0, 8).toUpperCase());
    expect(removed_profile_requests).toEqual([]);
  } finally {
    try {
      db.exec('PRAGMA foreign_keys = ON');
      db.prepare('DELETE FROM conversations WHERE id = ?').run(conversationId);
      db.prepare('DELETE FROM legacy_profile_expert_map WHERE expert_id = ?').run(expertId);
      db.prepare('DELETE FROM agent_profiles WHERE id = ?').run(legacyId);
      db.prepare('DELETE FROM experts WHERE id = ?').run(expertId);
    } finally {
      db.close();
      rmSync(expertHome, {recursive: true, force: true});
    }
  }
});
