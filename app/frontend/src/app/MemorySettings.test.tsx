import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {clearLocalToken} from '../api/client';
import type {Expert, MemoryCommit} from '../api/types';
import {MemorySettings} from './MemorySettings';

const expert: Expert = {
  id: 'expert-1',
  kind: 'custom',
  name: '记忆专家',
  description: null,
  prompt: '记录事实',
  provider_id: null,
  model: 'model-a',
  thinking: null,
  reasoning_level: null,
  runtime_revision: 1,
  agent_home: '/tmp/data/experts/expert-1',
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const commit: MemoryCommit = {
  id: 'commit-1',
  owner_kind: 'workspace',
  owner_id: 'workspace-1',
  source_conversation_id: 'conversation-1',
  source_run_id: null,
  source_attempt_id: null,
  actor_kind: 'user',
  actor_id: 'local-user',
  content: 'Workspace 共享事实',
  content_hash: 'a'.repeat(64),
  revision: 1,
  review_status: 'pending',
  created_at: '2026-01-01T00:00:00Z',
  supersedes_id: null,
  copied_from_id: null,
  reviewed_at: null,
  reviewed_by_kind: null,
  reviewed_by_id: null,
  revoked: false,
  revoked_at: null,
  revoked_by_kind: null,
  revoked_by_id: null,
  deleted: false,
  deleted_at: null,
  deleted_by_kind: null,
  deleted_by_id: null,
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

afterEach(() => {
  cleanup();
  clearLocalToken();
  vi.unstubAllGlobals();
});

describe('MemorySettings', () => {
  it('lists commits, submits one and reviews it through explicit owner scope', async () => {
    const writes: Array<{kind: string; url: string; body: unknown}> = [];
    let current: MemoryCommit = commit;
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/workbench/local-token')) {
        return jsonResponse({token: 'test-token'});
      }
      if (url.includes('/api/workbench/memory-commits') && (!init?.method || init.method === 'GET')) {
        return jsonResponse(current.revoked ? [] : [current]);
      }
      if (url.includes('/review?')) {
        const body = JSON.parse(String(init?.body));
        writes.push({kind: 'review', url, body});
        current = {...current, review_status: body.decision, reviewed_by_id: body.actor_id};
        return jsonResponse(current);
      }
      if (url.includes('/revoke?')) {
        writes.push({kind: 'revoke', url, body: JSON.parse(String(init?.body))});
        current = {...current, revoked: true, revoked_at: '2026-01-02T00:00:00Z'};
        return jsonResponse(current);
      }
      if (url.includes('/api/workbench/memory-commits') && init?.method === 'POST') {
        const body = JSON.parse(String(init?.body));
        writes.push({kind: 'create', url, body});
        return jsonResponse({...current, review_status: 'pending'}, 201);
      }
      throw new Error('unexpected request ' + url);
    }));

    render(<MemorySettings currentWorkspaceId="workspace-1" experts={[expert]} />);

    expect(await screen.findByText('Workspace 共享事实')).toBeInTheDocument();
    expect(screen.getByRole('combobox', {name: '记忆 owner'})).toHaveValue('workspace:workspace-1');

    fireEvent.click(screen.getByRole('button', {name: /通过/}));
    await waitFor(() => expect(writes.some(write => write.kind === 'review')).toBe(true));
    expect(writes.find(write => write.kind === 'review')?.url).toContain('owner_kind=workspace');
    expect(writes.find(write => write.kind === 'review')?.url).toContain('owner_id=workspace-1');

    fireEvent.click(screen.getByRole('button', {name: /撤销/}));
    await waitFor(() => expect(writes.some(write => write.kind === 'revoke')).toBe(true));
    await waitFor(() => expect(screen.queryByText('Workspace 共享事实')).toBeNull());

    fireEvent.change(screen.getByLabelText('长期记忆内容'), {
      target: {value: '用户新提交的长期事实'},
    });
    fireEvent.click(screen.getByRole('button', {name: '提交 MemoryCommit'}));
    await waitFor(() => expect(writes.some(write => write.kind === 'create')).toBe(true));
    expect(writes.find(write => write.kind === 'create')?.body).toMatchObject({
      owner_kind: 'workspace',
      owner_id: 'workspace-1',
      actor_kind: 'user',
      content: '用户新提交的长期事实',
    });
  });

  it('soft deletes a commit through an owner-scoped DELETE request', async () => {
    const deletes: string[] = [];
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/workbench/local-token')) {
        return jsonResponse({token: 'test-token'});
      }
      if (url.includes('/api/workbench/memory-commits') && (!init?.method || init.method === 'GET')) {
        return jsonResponse([commit]);
      }
      if (url.includes('/api/workbench/memory-commits') && init?.method === 'DELETE') {
        deletes.push(url);
        return new Response(null, {status: 204});
      }
      throw new Error('unexpected request ' + url);
    }));

    render(<MemorySettings currentWorkspaceId="workspace-1" experts={[expert]} />);
    expect(await screen.findByText('Workspace 共享事实')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', {name: /删除/}));
    await waitFor(() => expect(deletes).toHaveLength(1));
    expect(deletes[0]).toContain('owner_kind=workspace');
    expect(deletes[0]).toContain('owner_id=workspace-1');
    expect(deletes[0]).toContain('actor_kind=user');
    await waitFor(() => expect(screen.queryByText('Workspace 共享事实')).toBeNull());
  });
});
