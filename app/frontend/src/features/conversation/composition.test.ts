import {describe, expect, it} from 'vitest';
import type {Conversation} from '../../api/types';
import {activeCompositionParticipantIds} from './composition';

const NOW = '2026-12-10T00:00:00Z';

function participant(id: string, archived = false) {
  return {
    id: 'participant-' + id,
    conversation_id: 'conversation-1',
    workspace_expert_id: id,
    expert_id: 'expert-' + id,
    expert_name: id,
    role: 'participant' as const,
    workspace_expert_archived_at: archived ? NOW : null,
    created_at: NOW,
  };
}

function conversation(participants: Conversation['participants']): Conversation {
  return {
    id: 'conversation-1',
    workspace_id: 'workspace-1',
    expert_owner_id: null,
    title: '组合',
    title_source: 'manual',
    created_at: NOW,
    updated_at: NOW,
    participants,
    next_composition: null,
  };
}

describe('activeCompositionParticipantIds', () => {
  it('keeps every active participant when only the primary executor changes', () => {
    const ids = activeCompositionParticipantIds(
      conversation([participant('instance-1'), participant('instance-2'), participant('archived', true)]),
    );
    expect(ids).toEqual(['instance-1', 'instance-2']);
  });

  it('returns an empty list for a conversation without participants', () => {
    expect(activeCompositionParticipantIds(conversation([]))).toEqual([]);
  });
});
