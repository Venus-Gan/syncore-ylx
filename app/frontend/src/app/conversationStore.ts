import {useCallback, useReducer, useRef} from 'react';
import type {ApprovalPayload, Conversation, Run, RunEvent, RunStatus, Snapshot} from '../api/types';

/** 单个 Conversation 独占的视图状态；切换会话时只读取 activeId 对应的 entry。 */
export interface ConversationEntry {
  snapshot: Snapshot;
  draft: string;
  reasoning: string;
  events: RunEvent[];
  approval: ApprovalPayload | null;
  connected: boolean;
  sending: boolean;
  streamRunId: string | null;
  streamToken: number;
  /** 每次快照恢复/切换递增，A2UI renderer 以它作为重建边界。 */
  a2uiResetVersion: number;
}

export interface ConversationStoreState {
  activeId: string | null;
  generation: number;
  requestId: number;
  entries: Record<string, ConversationEntry>;
  error: string;
}

export interface RequestToken {
  generation: number;
  requestId: number;
  conversationId?: string;
}

export interface StreamToken {
  generation: number;
  conversationId: string;
  runId: string;
  streamToken: number;
}

type Action =
  | {type: 'switch.begin'; generation: number; requestId: number}
  | {type: 'reload.begin'; generation: number; requestId: number}
  | {type: 'snapshot.begin'; generation: number; requestId: number}
  | {
      type: 'snapshot.apply';
      token: RequestToken;
      snapshot: Snapshot;
      resetTransient: boolean;
    }
  | {type: 'snapshot.fail'; token: RequestToken; message: string}
  | {type: 'snapshot.clear'; token: RequestToken}
  | {type: 'error.set'; generation: number; conversationId?: string; message: string}
  | {type: 'error.clear'; generation: number; conversationId?: string}
  | {type: 'conversation.update'; generation: number; conversation: Conversation}
  | {type: 'stream.begin'; token: StreamToken}
  | {type: 'stream.connection'; token: StreamToken; connected: boolean}
  | {type: 'stream.event'; token: StreamToken; event: RunEvent}
  | {type: 'stream.reset'; token: StreamToken; event: RunEvent; snapshot: Snapshot}
  | {type: 'stream.end'; token: StreamToken}
  | {type: 'run.prepare'; generation: number; conversationId: string}
  | {type: 'run.setSending'; generation: number; conversationId: string; sending: boolean}
  | {type: 'run.begin'; generation: number; conversationId: string; run: Run}
  | {type: 'approval.decided'; generation: number; conversationId: string; runId: string};

const initialStoreState: ConversationStoreState = {
  activeId: null,
  generation: 0,
  requestId: 0,
  entries: {},
  error: '',
};

const terminalStatus: Partial<Record<RunEvent['type'], RunStatus>> = {
  'run.completed': 'succeeded',
  'run.failed': 'failed',
  'run.cancelled': 'cancelled',
  'run.interrupted': 'interrupted',
};

export function isTerminalEvent(type: RunEvent['type']): boolean {
  return type in terminalStatus;
}

function markDisconnected(entries: Record<string, ConversationEntry>) {
  return Object.fromEntries(
    Object.entries(entries).map(([id, entry]) => [id, {...entry, connected: false}]),
  );
}

function withEntry(
  state: ConversationStoreState,
  conversationId: string,
  update: (entry: ConversationEntry) => ConversationEntry,
): ConversationStoreState {
  const entry = state.entries[conversationId];
  if (!entry) return state;
  return {...state, entries: {...state.entries, [conversationId]: update(entry)}};
}

function sameRequest(state: ConversationStoreState, token: RequestToken) {
  return token.generation === state.generation && token.requestId === state.requestId;
}

function sameStream(state: ConversationStoreState, token: StreamToken) {
  if (token.generation !== state.generation || state.activeId !== token.conversationId) return false;
  const entry = state.entries[token.conversationId];
  return Boolean(
    entry
    && entry.streamToken === token.streamToken
    && entry.streamRunId === token.runId,
  );
}

function updateRunStatus(snapshot: Snapshot, runId: string, status: RunStatus): Snapshot {
  return {
    ...snapshot,
    active_run_id: status === 'succeeded' || status === 'failed' || status === 'cancelled' || status === 'interrupted'
      ? (snapshot.active_run_id === runId ? null : snapshot.active_run_id)
      : snapshot.active_run_id,
    runs: snapshot.runs.map(run => (run.id === runId ? {...run, status} : run)),
  };
}

/** 运行态 payload 只接受页面需要的窄字段，未知结构一律忽略。 */
function approvalPayload(payload: Record<string, unknown>): ApprovalPayload | null {
  if (
    typeof payload.approval_id !== 'string'
    || typeof payload.title !== 'string'
    || typeof payload.description !== 'string'
    || typeof payload.action !== 'string'
  ) {
    return null;
  }
  const stringList = (value: unknown): string[] => Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
  const record = (value: unknown): Record<string, unknown> | null => (
    value !== null && typeof value === 'object' && !Array.isArray(value)
      ? value as Record<string, unknown>
      : null
  );
  const contentSummary = record(payload.content_summary);
  return {
    approval_id: payload.approval_id,
    title: payload.title,
    description: payload.description,
    action: payload.action,
    kind: typeof payload.kind === 'string' ? payload.kind : null,
    tool_name: typeof payload.tool_name === 'string' ? payload.tool_name : null,
    parameters: record(payload.parameters) ?? {},
    paths: stringList(payload.paths),
    content_summary: contentSummary
      ? Object.fromEntries(Object.entries(contentSummary).filter((entry): entry is [string, number] => typeof entry[1] === 'number'))
      : null,
    risk: record(payload.risk),
    allowed_decisions: stringList(payload.allowed_decisions),
    action_hash: typeof payload.action_hash === 'string' ? payload.action_hash : null,
    expires_at: typeof payload.expires_at === 'string' ? payload.expires_at : null,
    answer_chars: typeof payload.answer_chars === 'number' ? payload.answer_chars : null,
  };
}

function validReset(state: ConversationStoreState, action: Extract<Action, {type: 'stream.reset'}>): boolean {
  const latest = action.event.payload.latest_seq;
  return action.event.type === 'run.reset'
    && action.event.conversation_id === action.token.conversationId
    && action.event.run_id === action.token.runId
    && action.snapshot.conversation.id === action.token.conversationId
    && typeof latest === 'number'
    && Number.isInteger(latest)
    && latest >= 0
    && latest === action.event.seq
    && action.snapshot.last_seq === latest
    && action.snapshot.runs.some(run => run.id === action.token.runId)
    && sameStream(state, action.token);
}

function applyEvent(entry: ConversationEntry, event: RunEvent): ConversationEntry {
  const events = [...entry.events.filter(item => item.seq !== event.seq), event].sort((left, right) => left.seq - right.seq);
  const status = terminalStatus[event.type];
  if (status) {
    return {
      ...entry,
      events,
      approval: null,
      connected: false,
      snapshot: updateRunStatus(entry.snapshot, event.run_id, status),
    };
  }
  if (event.type === 'message.delta') {
    const text = typeof event.payload.text === 'string' ? event.payload.text : '';
    return {...entry, events, draft: entry.draft + text};
  }
  if (event.type === 'message.reasoning') {
    const text = typeof event.payload.text === 'string' ? event.payload.text : '';
    return {...entry, events, reasoning: entry.reasoning + text};
  }
  if (event.type === 'approval.required') {
    return {
      ...entry,
      events,
      approval: approvalPayload(event.payload),
      snapshot: updateRunStatus(entry.snapshot, event.run_id, 'waiting_for_approval'),
    };
  }
  if (event.type === 'artifact.available') {
    const payload = event.payload;
    if (
      typeof payload.id === 'string'
      && typeof payload.name === 'string'
      && typeof payload.relative_path === 'string'
      && typeof payload.content_type === 'string'
      && typeof payload.size === 'number'
    ) {
      const artifact = {
        id: payload.id,
        workspace_id: entry.snapshot.conversation.workspace_id,
        expert_owner_id: entry.snapshot.conversation.expert_owner_id,
        run_id: event.run_id,
        name: payload.name,
        root_kind: typeof payload.root_kind === 'string' ? payload.root_kind : null,
        relative_path: payload.relative_path,
        content_type: payload.content_type,
        size: payload.size,
        content_hash: typeof payload.content_hash === 'string' ? payload.content_hash : null,
        created_at: new Date().toISOString(),
      };
      return {
        ...entry,
        events,
        snapshot: {
          ...entry.snapshot,
          artifacts: [
            ...entry.snapshot.artifacts.filter(item => item.id !== artifact.id),
            artifact,
          ],
        },
      };
    }
  }
  return {...entry, events};
}

export function conversationStoreReducer(
  state: ConversationStoreState,
  action: Action,
): ConversationStoreState {
  switch (action.type) {
    case 'switch.begin':
    case 'reload.begin':
      return {
        ...state,
        generation: action.generation,
        requestId: action.requestId,
        error: '',
        entries: markDisconnected(state.entries),
      };
    case 'snapshot.begin':
      if (action.generation !== state.generation) return state;
      return {...state, requestId: action.requestId};
    case 'snapshot.apply': {
      if (!sameRequest(state, action.token)) return state;
      const previous = state.entries[action.snapshot.conversation.id];
      const reset = action.resetTransient || state.activeId !== action.snapshot.conversation.id;
      const entry: ConversationEntry = {
        snapshot: action.snapshot,
        draft: action.snapshot.draft,
        approval: action.snapshot.approval ?? null,
        events: reset ? [] : previous?.events ?? [],
        reasoning: reset ? '' : previous?.reasoning ?? '',
        connected: reset ? false : previous?.connected ?? false,
        sending: previous?.sending ?? false,
        streamRunId: reset ? null : previous?.streamRunId ?? null,
        streamToken: reset ? 0 : previous?.streamToken ?? 0,
        a2uiResetVersion: (previous?.a2uiResetVersion ?? 0) + (reset ? 1 : 0),
      };
      return {
        ...state,
        activeId: action.snapshot.conversation.id,
        error: '',
        entries: {...state.entries, [action.snapshot.conversation.id]: entry},
      };
    }
    case 'snapshot.fail':
      if (!sameRequest(state, action.token)) return state;
      return {...state, error: action.message};
    case 'snapshot.clear':
      if (!sameRequest(state, action.token)) return state;
      return {...state, activeId: null, error: ''};
    case 'error.set':
      if (action.generation !== state.generation) return state;
      if (action.conversationId && action.conversationId !== state.activeId) return state;
      return {...state, error: action.message};
    case 'error.clear':
      if (action.generation !== state.generation) return state;
      if (action.conversationId && action.conversationId !== state.activeId) return state;
      return state.error ? {...state, error: ''} : state;
    case 'conversation.update':
      if (action.generation !== state.generation || state.activeId !== action.conversation.id) return state;
      return withEntry(state, action.conversation.id, entry => ({
        ...entry,
        snapshot: {...entry.snapshot, conversation: action.conversation},
      }));
    case 'stream.begin':
      if (action.token.generation !== state.generation || state.activeId !== action.token.conversationId) return state;
      return withEntry(state, action.token.conversationId, entry => ({
        ...entry,
        streamRunId: action.token.runId,
        streamToken: action.token.streamToken,
        connected: false,
      }));
    case 'stream.connection':
      if (!sameStream(state, action.token)) return state;
      return withEntry(state, action.token.conversationId, entry => ({
        ...entry,
        connected: action.connected,
      }));
    case 'stream.event':
      if (!sameStream(state, action.token)) return state;
      if (
        action.event.conversation_id !== action.token.conversationId
        || action.event.run_id !== action.token.runId
      ) {
        return state;
      }
      return withEntry(state, action.token.conversationId, entry => applyEvent(entry, action.event));
    case 'stream.reset': {
      if (!validReset(state, action)) return state;
      const previous = state.entries[action.token.conversationId];
      if (previous && action.event.seq <= previous.snapshot.last_seq) return state;
      return withEntry(state, action.token.conversationId, entry => ({
        ...entry,
        snapshot: action.snapshot,
        draft: action.snapshot.draft,
        reasoning: '',
        events: [action.event],
        approval: action.snapshot.approval ?? null,
        a2uiResetVersion: entry.a2uiResetVersion + 1,
      }));
    }
    case 'stream.end':
      if (!sameStream(state, action.token)) return state;
      return withEntry(state, action.token.conversationId, entry => ({
        ...entry,
        connected: false,
        streamRunId: null,
        streamToken: 0,
      }));
    case 'run.prepare':
      if (action.generation !== state.generation || state.activeId !== action.conversationId) return state;
      return withEntry(state, action.conversationId, entry => ({
        ...entry,
        sending: true,
        events: [],
        draft: '',
        reasoning: '',
        approval: null,
      }));
    case 'run.setSending':
      if (action.generation !== state.generation) return state;
      return withEntry(state, action.conversationId, entry => ({...entry, sending: action.sending}));
    case 'run.begin':
      if (action.generation !== state.generation || state.activeId !== action.conversationId) return state;
      return withEntry(state, action.conversationId, entry => ({
        ...entry,
        sending: true,
        events: [],
        draft: '',
        reasoning: '',
        approval: null,
        snapshot: {
          ...entry.snapshot,
          active_run_id: action.run.id,
          runs: [action.run, ...entry.snapshot.runs.filter(run => run.id !== action.run.id)],
        },
      }));
    case 'approval.decided':
      if (action.generation !== state.generation || state.activeId !== action.conversationId) return state;
      return withEntry(state, action.conversationId, entry => ({
        ...entry,
        approval: null,
        snapshot: updateRunStatus(entry.snapshot, action.runId, 'running'),
      }));
    default:
      return state;
  }
}

/**
 * 会话状态唯一 owner：generation 隔离切换/重载生命周期，requestId 丢弃迟到快照，
 * streamToken 丢弃旧 Run 事件。React state 只由 reducer 写入。
 */
export function useConversationStore() {
  const [state, dispatch] = useReducer(conversationStoreReducer, initialStoreState);
  const generation = useRef(0);
  const request = useRef(0);
  const stream = useRef(0);
  const activeId = useRef<string | null>(null);
  const currentStream = useRef<StreamToken | null>(null);

  const beginSwitch = useCallback((conversationId: string): RequestToken => {
    generation.current += 1;
    request.current += 1;
    currentStream.current = null;
    const token = {generation: generation.current, requestId: request.current, conversationId};
    dispatch({type: 'switch.begin', generation: token.generation, requestId: token.requestId});
    return token;
  }, []);

  const beginReload = useCallback((): RequestToken => {
    generation.current += 1;
    request.current += 1;
    currentStream.current = null;
    const token = {generation: generation.current, requestId: request.current};
    dispatch({type: 'reload.begin', generation: token.generation, requestId: token.requestId});
    return token;
  }, []);

  const beginSnapshot = useCallback((conversationId: string): RequestToken => {
    request.current += 1;
    const token = {generation: generation.current, requestId: request.current, conversationId};
    dispatch({type: 'snapshot.begin', generation: token.generation, requestId: token.requestId});
    return token;
  }, []);

  const applySnapshot = useCallback((token: RequestToken, snapshot: Snapshot, resetTransient = false) => {
    if (token.generation !== generation.current || token.requestId !== request.current) return false;
    activeId.current = snapshot.conversation.id;
    dispatch({type: 'snapshot.apply', token, snapshot, resetTransient});
    return true;
  }, []);

  const failRequest = useCallback((token: RequestToken, message: string) => {
    dispatch({type: 'snapshot.fail', token, message});
  }, []);

  const clearSnapshot = useCallback((token: RequestToken) => {
    if (token.generation !== generation.current || token.requestId !== request.current) return;
    activeId.current = null;
    dispatch({type: 'snapshot.clear', token});
  }, []);

  const setError = useCallback((message: string, tokenGeneration = generation.current, conversationId?: string) => {
    dispatch({type: 'error.set', generation: tokenGeneration, conversationId, message});
  }, []);

  const clearError = useCallback((conversationId?: string) => {
    dispatch({type: 'error.clear', generation: generation.current, conversationId});
  }, []);

  const updateConversation = useCallback((conversation: Conversation) => {
    dispatch({type: 'conversation.update', generation: generation.current, conversation});
  }, []);

  const beginStream = useCallback((conversationId: string, runId: string): StreamToken => {
    stream.current += 1;
    const token = {
      generation: generation.current,
      conversationId,
      runId,
      streamToken: stream.current,
    };
    currentStream.current = token;
    dispatch({type: 'stream.begin', token});
    return token;
  }, []);

  const setConnected = useCallback((token: StreamToken, connected: boolean) => {
    dispatch({type: 'stream.connection', token, connected});
  }, []);

  const applyEvent = useCallback((token: StreamToken, event: RunEvent) => {
    dispatch({type: 'stream.event', token, event});
  }, []);

  const applyReset = useCallback((token: StreamToken, event: RunEvent, snapshot: Snapshot) => {
    dispatch({type: 'stream.reset', token, event, snapshot});
  }, []);

  const endStream = useCallback((token: StreamToken) => {
    if (currentStream.current?.streamToken === token.streamToken) currentStream.current = null;
    dispatch({type: 'stream.end', token});
  }, []);

  const prepareRun = useCallback((conversationId: string) => {
    dispatch({type: 'run.prepare', generation: generation.current, conversationId});
  }, []);

  const beginRun = useCallback((conversationId: string, run: Run) => {
    dispatch({type: 'run.begin', generation: generation.current, conversationId, run});
  }, []);

  const setSending = useCallback((conversationId: string, sending: boolean, tokenGeneration: number) => {
    dispatch({type: 'run.setSending', generation: tokenGeneration, conversationId, sending});
  }, []);

  const decideApproval = useCallback((conversationId: string, runId: string) => {
    dispatch({type: 'approval.decided', generation: generation.current, conversationId, runId});
  }, []);

  const isGenerationCurrent = useCallback((value: number) => value === generation.current, []);
  const isStreamCurrent = useCallback((token: StreamToken) => {
    const current = currentStream.current;
    return Boolean(
      current
      && current.streamToken === token.streamToken
      && current.runId === token.runId
      && current.conversationId === token.conversationId
      && current.generation === generation.current,
    );
  }, []);
  const currentGeneration = useCallback(() => generation.current, []);
  const currentConversationId = useCallback(() => activeId.current, []);

  return {
    state,
    active: state.activeId ? state.entries[state.activeId] ?? null : null,
    error: state.error,
    beginSwitch,
    beginReload,
    beginSnapshot,
    applySnapshot,
    failRequest,
    clearSnapshot,
    setError,
    clearError,
    updateConversation,
    beginStream,
    setConnected,
    applyEvent,
    applyReset,
    endStream,
    prepareRun,
    beginRun,
    setSending,
    decideApproval,
    isGenerationCurrent,
    isStreamCurrent,
    currentGeneration,
    currentConversationId,
  };
}
