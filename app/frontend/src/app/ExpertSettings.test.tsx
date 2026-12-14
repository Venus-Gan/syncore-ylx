import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {Conversation, Expert, Provider, Workspace, WorkspaceExpert} from '../api/types';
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

const activeInstance: WorkspaceExpert = {
  id: 'workspace-expert-1',
  workspace_id: workspace.id,
  expert_id: expert.id,
  expert_revision: 2,
  config_overrides: {},
  runtime_home: '/tmp/data/workspaces/workspace-1/runtime/participants/workspace-expert-1',
  archived_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const archivedInstance: WorkspaceExpert = {
  ...activeInstance,
  id: 'workspace-expert-2',
  expert_revision: 1,
  archived_at: '2026-01-02T00:00:00Z',
};

function renderSettings(overrides: Partial<Parameters<typeof ExpertSettings>[0]> = {}) {
  const props = {
    experts: [expert, archivedExpert],
    conversations: [conversation],
    providers: [provider],
    workspaces: [workspace],
    workspaceExperts: [activeInstance, archivedInstance],
    currentWorkspaceId: workspace.id,
    onCreate: vi.fn().mockResolvedValue(undefined),
    onUpdate: vi.fn().mockResolvedValue(undefined),
    onArchive: vi.fn().mockResolvedValue(undefined),
    onUnarchive: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
    onCreateWorkspaceExpert: vi.fn().mockResolvedValue(undefined),
    onSyncWorkspaceExpert: vi.fn().mockResolvedValue(undefined),
    onArchiveWorkspaceExpert: vi.fn().mockResolvedValue(undefined),
    onDeleteWorkspaceExpert: vi.fn().mockResolvedValue(undefined),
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

  it('requires confirmation before permanently deleting an archived Expert', async () => {
    const props = renderSettings();
    const archivedCard = screen.getByText('归档专家').closest('article');
    expect(archivedCard).not.toBeNull();
    fireEvent.click(within(archivedCard!).getByRole('button', {name: '永久删除'}));
    expect(props.onDelete).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', {name: '永久删除 Expert'});
    expect(within(dialog).getByText(/Workspace、WorkspaceExpert 共享记忆与其他用户文件保留/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', {name: '确认永久删除'}));
    await waitFor(() => expect(props.onDelete).toHaveBeenCalledWith('expert-2'));
    expect(await screen.findByRole('status')).toHaveTextContent('Expert 已永久删除');
  });

  it('adds an Expert instance to the current workspace', async () => {
    const props = renderSettings({workspaceExperts: []});
    fireEvent.click(screen.getByRole('button', {name: '加入当前工作区'}));
    await waitFor(() => expect(props.onCreateWorkspaceExpert).toHaveBeenCalledTimes(1));
    expect(props.onCreateWorkspaceExpert).toHaveBeenCalledWith({
      workspace_id: workspace.id,
      expert_id: expert.id,
      config_overrides: {},
    });
    expect(await screen.findByRole('status')).toHaveTextContent('专家实例已加入当前 Workspace');
  });

  it('syncs, archives and requires confirmation before deleting WorkspaceExpert', async () => {
    const props = renderSettings();
    fireEvent.click(screen.getByRole('button', {name: '同步 revision'}));
    await waitFor(() => expect(props.onSyncWorkspaceExpert).toHaveBeenCalledWith('workspace-expert-1'));
    fireEvent.click(screen.getByRole('button', {name: '归档实例'}));
    await waitFor(() => expect(props.onArchiveWorkspaceExpert).toHaveBeenCalledWith('workspace-expert-1'));

    fireEvent.click(screen.getByRole('button', {name: '删除实例'}));
    expect(props.onDeleteWorkspaceExpert).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', {name: '永久删除 WorkspaceExpert'});
    expect(within(dialog).getByText(/runtime、checkpoint 与执行状态会被永久删除/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', {name: '确认永久删除'}));
    await waitFor(() => expect(props.onDeleteWorkspaceExpert).toHaveBeenCalledWith('workspace-expert-2'));
  });

  it('disables revision sync when the owning Expert is archived', () => {
    renderSettings({
      workspaceExperts: [{
        ...activeInstance,
        id: 'workspace-expert-3',
        expert_id: archivedExpert.id,
      }],
    });
    const row = screen.getByText('归档专家 · 实例').closest('li');
    expect(row).not.toBeNull();
    expect(within(row!).getByRole('button', {name: '同步 revision'})).toBeDisabled();
    expect(within(row!).getByText(/Expert 已归档，不能同步 revision/)).toBeInTheDocument();
  });
});