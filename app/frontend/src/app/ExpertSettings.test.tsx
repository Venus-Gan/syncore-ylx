import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {Conversation, Expert, Provider, Workspace} from '../api/types';
import {ExpertSettings} from './ExpertSettings';

const workspace: Workspace = {
  id: 'workspace-1',
  name: '默认工作区',
  root_path: '/tmp/workspace',
  kind: 'user',
  last_opened_at: '2026-01-01T00:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const provider: Provider = {
  id: 'provider-1',
  name: '测试 Provider',
  protocol: 'openai-chat',
  base_url: 'https://example.test/v1',
  models_path: null,
  default_headers: {},
  enabled: true,
  secret_ref: null,
  secret_configured: true,
  models: [{
    id: 'model-a',
    display_name: 'Model A',
    context_window: 0,
    max_output_tokens: 0,
    application_context_window: 0,
    application_max_output_tokens: 0,
    input_modalities: [],
    thinking: null,
    reasoning_levels: ['low', 'high'],
    default_reasoning_level: 'low',
    metadata_source: 'manual',
    metadata_sources: {},
    fetched_at: null,
  }],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const expert: Expert = {
  id: 'expert-1',
  kind: 'custom',
  name: '调研专家',
  description: '资料整理',
  prompt: '先查证再回答',
  provider_id: provider.id,
  model: 'model-a',
  thinking: null,
  reasoning_level: null,
  runtime_revision: 2,
  agent_home: '/tmp/data/experts/expert-1',
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const archivedExpert: Expert = {
  ...expert,
  id: 'expert-2',
  name: '归档专家',
  archived_at: '2026-01-02T00:00:00Z',
};

const conversation: Conversation = {
  id: 'conversation-1',
  workspace_id: null,
  expert_owner_id: expert.id,
  title: '专家旧会话',
  title_source: 'manual',
  provider_id: null,
  model: null,
  thinking: null,
  reasoning_level: null,
  active_run_status: null,
  latest_run_status: 'succeeded',
  pending_approval_kind: null,
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
};

function renderSettings(overrides: Partial<Parameters<typeof ExpertSettings>[0]> = {}) {
  const props = {
    experts: [expert, archivedExpert],
    conversations: [conversation],
    providers: [provider],
    workspaces: [workspace],
    currentWorkspaceId: workspace.id,
    onCreate: vi.fn().mockResolvedValue(undefined),
    onUpdate: vi.fn().mockResolvedValue(undefined),
    onArchive: vi.fn().mockResolvedValue(undefined),
    onUnarchive: vi.fn().mockResolvedValue(undefined),
    onCreateConversation: vi.fn().mockResolvedValue(undefined),
    onOpenConversation: vi.fn(),
    ...overrides,
  };
  render(<ExpertSettings {...props} />);
  return props;
}

afterEach(cleanup);

describe('ExpertSettings', () => {
  it('creates an Expert with the current workspace as stable source', async () => {
    const props = renderSettings();
    fireEvent.click(screen.getByRole('button', {name: '新建 Expert'}));
    fireEvent.change(screen.getByLabelText('Expert 名称'), {target: {value: '新专家'}});
    fireEvent.change(screen.getByLabelText('Expert 描述'), {target: {value: '新描述'}});
    fireEvent.change(screen.getByLabelText('Expert 提示词'), {target: {value: '新提示词'}});
    fireEvent.click(screen.getByRole('button', {name: '创建 Expert'}));

    await waitFor(() => expect(props.onCreate).toHaveBeenCalledTimes(1));
    expect(props.onCreate).toHaveBeenCalledWith({
      name: '新专家',
      description: '新描述',
      prompt: '新提示词',
      provider_id: null,
      model: undefined,
      thinking: null,
      reasoning_level: null,
      source_workspace_id: workspace.id,
    });
    expect(await screen.findByRole('status')).toHaveTextContent('Expert 已创建');
  });

  it('edits execution configuration and opens direct conversations', async () => {
    const props = renderSettings();
    fireEvent.click(screen.getByText('调研专家').closest('button')!);
    expect(screen.getByText('专家旧会话')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Expert 提示词'), {target: {value: '更新后的提示词'}});
    fireEvent.click(screen.getByRole('button', {name: '保存修改'}));

    await waitFor(() => expect(props.onUpdate).toHaveBeenCalledTimes(1));
    expect(props.onUpdate).toHaveBeenCalledWith('expert-1', expect.objectContaining({
      prompt: '更新后的提示词',
      provider_id: provider.id,
      model: 'model-a',
    }));

    fireEvent.click(screen.getByRole('button', {name: '新建直属会话'}));
    await waitFor(() => expect(props.onCreateConversation).toHaveBeenCalledWith('expert-1'));
    fireEvent.click(screen.getByRole('button', {name: '专家旧会话'}));
    expect(props.onOpenConversation).toHaveBeenCalledWith('conversation-1');
  });

  it('archives and restores Experts without hiding their history', async () => {
    const props = renderSettings();
    const activeCard = screen.getByText('调研专家').closest('article');
    expect(activeCard).not.toBeNull();
    fireEvent.click(within(activeCard!).getByRole('button', {name: '归档'}));
    await waitFor(() => expect(props.onArchive).toHaveBeenCalledWith('expert-1'));

    const archivedCard = screen.getByText('归档专家').closest('article');
    expect(archivedCard).not.toBeNull();
    fireEvent.click(within(archivedCard!).getByRole('button', {name: '恢复'}));
    await waitFor(() => expect(props.onUnarchive).toHaveBeenCalledWith('expert-2'));

    fireEvent.click(screen.getByText('归档专家').closest('button')!);
    expect(screen.getByText(/Expert 已归档，历史会话仍可打开/)).toBeInTheDocument();
    expect(screen.getByRole('button', {name: '新建直属会话'})).toBeDisabled();
  });
});
