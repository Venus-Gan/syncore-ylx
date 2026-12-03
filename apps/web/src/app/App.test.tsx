import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {App} from './App';
import type {Bootstrap} from '../api/types';

const snapshot = {
  profile: {
    id: 'profile-1',
    name: 'Syncore Studio',
    model: 'deepseek-chat',
    prompt: 'test',
    workspace: '/tmp/workspace',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  conversation: {
    id: 'conversation-1',
    profile_id: 'profile-1',
    title: '探索 Agent 工作台',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  runs: [],
  messages: [],
  a2ui_messages: [],
  artifacts: [],
  active_run_id: null,
  last_seq: 0,
  draft: '',
};

const bootstrap: Bootstrap = {
  profiles: [snapshot.profile],
  conversations: [snapshot.conversation],
  snapshot,
  runtime: 'fake',
  model: 'deepseek-chat',
};

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: {'Content-Type': 'application/json'},
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('App', () => {
  it('loads the real empty state and fills a suggested operation', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrap)));
    render(<App />);
    expect(await screen.findByText('让想法')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /生成 A2UI 表格/}));
    expect(screen.getByText('NEW OPERATION')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/描述一个任务/)).toHaveValue('展示本次运行指标表格');
  });

  it('switches between complete dark and light themes', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(bootstrap)));
    render(<App />);
    const toggle = await screen.findByRole('button', {name: '切换到明亮主题'});
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem('syncore-theme')).toBe('light');
    fireEvent.click(screen.getByRole('button', {name: '切换到深色主题'}));
    expect(document.documentElement.dataset.theme).toBe('dark');
  });
});
