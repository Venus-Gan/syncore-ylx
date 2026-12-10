import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {workbenchApi} from '../../api/client';
import type {Conversation, Expert, WorkspaceExpert} from '../../api/types';
import {ConversationComposition} from './ConversationComposition';

const NOW = '2026-12-10T00:00:00Z';

const expert: Expert = {
  id: 'expert-1',
  kind: 'custom',
  name: '研究员',
  description: null,
  prompt: '测试提示词',
  provider_id: null,
  model: 'model',
  thinking: null,
  reasoning_level: null,
  runtime_revision: 1,
  agent_home: '/tmp/expert-1',
  archived_at: null,
  created_at: NOW,
  updated_at: NOW,
};

const instance: WorkspaceExpert = {
  id: 'instance-1',
  workspace_id: 'workspace-1',
  expert_id: expert.id,
  expert_revision: 1,
  config_overrides: {},
  runtime_home: '/tmp/instance-1',
  archived_at: null,
  created_at: NOW,
  updated_at: NOW,
};

function conversation(overrides: Partial<Conversation> = {}): Conversation {
  return {
    id: 'conversation-1',
    workspace_id: 'workspace-1',
    expert_owner_id: null,
    title: '组合评审',
    title_source: 'manual',
    created_at: NOW,
    updated_at: NOW,
    participants: [],
    next_composition: null,
    ...overrides,
  };
}

function attachedConversation(archived = false): Conversation {
  return conversation({
    participants: [{
      id: 'participant-1',
      conversation_id: 'conversation-1',
      workspace_expert_id: instance.id,
      expert_id: expert.id,
      expert_name: expert.name,
      role: 'participant',
      workspace_expert_archived_at: archived ? NOW : null,
      created_at: NOW,
    }],
    next_composition: archived ? null : {
      primary_workspace_expert_id: instance.id,
      participant_workspace_expert_ids: [instance.id],
    },
  });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ConversationComposition', () => {
  it('shows the draft summary and attaches a WorkspaceExpert through the picker', async () => {
    vi.spyOn(workbenchApi, 'listWorkspaceExperts').mockResolvedValue([instance]);
    vi.spyOn(workbenchApi, 'listExperts').mockResolvedValue([expert]);
    const onAttach = vi.fn(async () => undefined);
    render(
      <ConversationComposition
        conversation={conversation()}
        busy={false}
        onAttach={onAttach}
        onDetach={vi.fn(async () => undefined)}
        onChangePrimary={vi.fn(async () => undefined)}
      />,
    );

    expect(screen.getByText('Workspace 主 Agent')).toBeInTheDocument();
    expect(screen.getByText('没有参与者时仍由 Workspace 主 Agent 执行。')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: '调整参与者'}));
    const picker = await screen.findByRole('checkbox', {name: '参与者 研究员'});
    fireEvent.click(picker);
    expect(onAttach).toHaveBeenCalledWith(instance.id);
  });

  it('lists participants and changes the next primary without changing history', async () => {
    vi.spyOn(workbenchApi, 'listWorkspaceExperts').mockResolvedValue([instance]);
    vi.spyOn(workbenchApi, 'listExperts').mockResolvedValue([expert]);
    const onChangePrimary = vi.fn(async () => undefined);
    render(
      <ConversationComposition
        conversation={attachedConversation()}
        busy={false}
        onAttach={vi.fn(async () => undefined)}
        onDetach={vi.fn(async () => undefined)}
        onChangePrimary={onChangePrimary}
      />,
    );

    expect(screen.getAllByText('研究员').length).toBeGreaterThan(0);
    expect(screen.getByText(/主执行者 · 1 位参与者/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: '调整参与者'}));
    await waitFor(() => expect(workbenchApi.listWorkspaceExperts).toHaveBeenCalledWith('workspace-1'));
    fireEvent.change(screen.getByLabelText('主执行者'), {target: {value: ''}});
    expect(onChangePrimary).toHaveBeenCalledWith(null);
  });

  it('keeps archived participation visible but disables mutations while a Run is active', async () => {
    const onDetach = vi.fn(async () => undefined);
    render(
      <ConversationComposition
        conversation={attachedConversation(true)}
        busy
        onAttach={vi.fn(async () => undefined)}
        onDetach={onDetach}
        onChangePrimary={vi.fn(async () => undefined)}
      />,
    );

    expect(screen.getByText('已归档（历史保留）')).toBeInTheDocument();
    expect(screen.getByText(/活动 Run 进行中/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: '调整参与者'}));
    expect(await screen.findByLabelText('主执行者')).toBeDisabled();
    expect(onDetach).not.toHaveBeenCalled();
  });
});