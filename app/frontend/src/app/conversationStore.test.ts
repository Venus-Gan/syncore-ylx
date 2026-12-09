import {describe, expect, it} from 'vitest';
import {conversationStoreReducer} from './conversationStore';
import type {
  ConversationEntry,
  ConversationStoreState,
  StreamToken,
} from './conversationStore';
import type {ApprovalPayload, Conversation, Run, RunEvent, Snapshot} from '../api/types';

const conversation: Conversation = {
  id: 'conversation-1',
  profile_id: 'profile-1',
  workspace_id: 'workspace-1',
  title: '恢复测试',
  title_source: 'auto',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const run: Run = {
  id: 'run-1',
  conversation_id: conversation.id,
  operation_id: 'operation-run-1',
  status: 'running',
  seq: 8,
  error: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const approval: ApprovalPayload = {
  approval_id: 'approval-1',
  title: '允许写入？',
  description: '检查参数',
  action: 'write_file',
  allowed_decisions: ['approve', 'reject'],
  parameters: {file_path: '/workspace/report.md'},
  paths: ['/workspace/report.md'],
  risk: {level: 'high', reasons: ['workspace_write']},
};

function snapshotFor(seq = 8): Snapshot {
  return {
    profile: {
      id: 'profile-1',
      workspace_id: 'workspace-1',
      kind: 'default',
      name: '默认',
      model: 'deepseek-chat',
      provider_id: null,
      thinking: null,
      prompt: '',
      workspace: '/workspace',
      agent_home: '/workspace/.agent',
      runtime_revision: 1,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    },
    conversation,
    runs: [run],
    messages: [],
    a2ui_messages: [],
    artifacts: [],
    active_run_id: run.id,
    last_seq: seq,
    draft: '权威快照草稿',
    approval,
  };
}

function entryFor(snapshot = snapshotFor(7)): ConversationEntry {
  return {
    snapshot,
    draft: '旧草稿',
    reasoning: '旧推理',
    events: [{
      version: '1',
      run_id: run.id,
      conversation_id: conversation.id,
      operation_id: run.operation_id,
      seq: 7,
      type: 'message.delta',
      payload: {text: '旧草稿'},
    }],
    approval,
    connected: true,
    sending: true,
    streamRunId: run.id,
    streamToken: 3,
    a2uiResetVersion: 1,
  };
}

const streamToken: StreamToken = {
  generation: 1,
  conversationId: conversation.id,
  runId: run.id,
  streamToken: 3,
};

function stateWith(entry = entryFor()): ConversationStoreState {
  return {
    activeId: conversation.id,
    generation: 1,
    requestId: 2,
    entries: {[conversation.id]: entry},
    error: '',
  };
}

function resetEvent(seq = 8): RunEvent {
  return {
    version: '1',
    run_id: run.id,
    conversation_id: conversation.id,
    operation_id: run.operation_id,
    seq,
    type: 'run.reset',
    payload: {reason: 'delta_gap', latest_seq: seq, snapshot: snapshotFor(seq)},
  };
}

describe('conversationStore run.reset', () => {
  it('atomically replaces snapshot, draft, reasoning, events and approval', () => {
    const state = stateWith();
    const next = conversationStoreReducer(state, {
      type: 'stream.reset',
      token: streamToken,
      event: resetEvent(8),
      snapshot: snapshotFor(8),
    });
    const entry = next.entries[conversation.id];

    expect(entry.snapshot.last_seq).toBe(8);
    expect(entry.draft).toBe('权威快照草稿');
    expect(entry.reasoning).toBe('');
    expect(entry.events).toHaveLength(1);
    expect(entry.events[0].type).toBe('run.reset');
    expect(entry.approval?.parameters).toEqual({file_path: '/workspace/report.md'});
    expect(entry.connected).toBe(true);
    expect(entry.streamRunId).toBe(run.id);
    expect(entry.a2uiResetVersion).toBe(2);
  });

  it('ignores a duplicate reset sequence', () => {
    const first = conversationStoreReducer(stateWith(), {
      type: 'stream.reset',
      token: streamToken,
      event: resetEvent(8),
      snapshot: snapshotFor(8),
    });
    const duplicate = conversationStoreReducer(first, {
      type: 'stream.reset',
      token: streamToken,
      event: resetEvent(8),
      snapshot: snapshotFor(8),
    });
    expect(duplicate).toBe(first);
  });

  it('rejects a reset from another conversation or run', () => {
    const state = stateWith();
    const otherEvent = {...resetEvent(8), conversation_id: 'conversation-2'};
    const otherSnapshot = {...snapshotFor(8), conversation: {...conversation, id: 'conversation-2'}};
    expect(conversationStoreReducer(state, {
      type: 'stream.reset',
      token: streamToken,
      event: otherEvent,
      snapshot: otherSnapshot,
    })).toBe(state);
    expect(conversationStoreReducer(state, {
      type: 'stream.reset',
      token: {...streamToken, runId: 'run-2'},
      event: resetEvent(8),
      snapshot: snapshotFor(8),
    })).toBe(state);
  });

  it('projects artifact.available immediately without waiting for a snapshot', () => {
    const state = stateWith();
    const event: RunEvent = {
      version: '1',
      run_id: run.id,
      conversation_id: conversation.id,
      operation_id: run.operation_id,
      seq: 9,
      type: 'artifact.available',
      payload: {
        id: 'artifact-1',
        name: 'run-report.md',
        root_kind: 'workspace',
        relative_path: 'artifacts/run-report.md',
        content_type: 'text/markdown',
        size: 42,
        content_hash: 'c'.repeat(64),
      },
    };
    const next = conversationStoreReducer(state, {type: 'stream.event', token: streamToken, event});
    expect(next.entries[conversation.id].snapshot.artifacts).toEqual([
      expect.objectContaining({
        id: 'artifact-1',
        run_id: run.id,
        root_kind: 'workspace',
        relative_path: 'artifacts/run-report.md',
        content_hash: 'c'.repeat(64),
      }),
    ]);
  });

  it('rejects a reset whose latest_seq disagrees with event or snapshot', () => {
    const state = stateWith();
    expect(conversationStoreReducer(state, {
      type: 'stream.reset',
      token: streamToken,
      event: {...resetEvent(8), payload: {reason: 'delta_gap', latest_seq: 9, snapshot: snapshotFor(9)}},
      snapshot: snapshotFor(8),
    })).toBe(state);
    expect(conversationStoreReducer(state, {
      type: 'stream.reset',
      token: streamToken,
      event: resetEvent(8),
      snapshot: snapshotFor(9),
    })).toBe(state);
  });
});
