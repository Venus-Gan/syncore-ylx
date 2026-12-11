import {ArrowUpRight, Braces, Orbit, ShieldCheck, Zap} from 'lucide-react';
import {AnimatePresence, motion} from 'motion/react';
import {
  type CSSProperties,
  type FormEvent,
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {clearLocalToken, newOperationId, streamRun, workbenchApi} from '../api/client';
import {AppRail} from './AppRail';
import {SettingsPage, type SettingsSection} from './SettingsPage';
import type {WorkspaceRuntimeConfig, WorkspaceRuntimeConfigUpdate} from '../api/types';
import {Sidebar, type SidebarActions} from './Sidebar';
import {Topbar, type RunStatusTone} from './Topbar';
import {ResizeHandle} from '../components/ResizeHandle';
import {ComposerDock} from '../features/conversation/ComposerDock';
import {ConversationComposition} from '../features/conversation/ConversationComposition';
import {activeCompositionParticipantIds} from '../features/conversation/composition';
import {ConversationStream} from '../features/conversation/ConversationStream';
import {InspectorPanel} from '../features/conversation/InspectorPanel';
import {PANEL_LIMITS, usePanelLayout} from './usePanelLayout';
import {ModelPicker} from '../features/provider/ModelPicker';
import {isTerminalEvent, useConversationStore} from './conversationStore';
import type {
  Artifact,
  Bootstrap,
  Conversation,
  ContextUsage,
  Expert,
  WorkspaceExpert,
  WorkspaceExpertCreate,
  RunEvent,
  RunStatus,
  RunTrace as HistoricalTrace,
  Snapshot,
} from '../api/types';

const A2uiMessages = lazy(() =>
  import('../features/a2ui/A2uiMessages').then(module => ({default: module.A2uiMessages})),
);

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');
const terminalStatuses: RunStatus[] = ['succeeded', 'failed', 'cancelled', 'interrupted'];

type Route = {view: 'workbench'} | {view: 'settings'; section: SettingsSection};

function parseRoute(): Route {
  const hash = window.location.hash.replace(/^#\/?/, '');
  if (hash === 'settings' || hash.startsWith('settings/')) {
    const section: SettingsSection = hash.includes('appearance')
      ? 'appearance'
      : hash.includes('experts')
        ? 'experts'
        : hash.includes('memory')
          ? 'memory'
          : hash.includes('runtime')
            ? 'runtime'
            : 'providers';
    return {view: 'settings', section};
  }
  return {view: 'workbench'};
}

const runStatusMeta: Record<RunStatus, {label: string; tone: RunStatusTone}> = {
  pending: {label: '排队中', tone: 'active'},
  running: {label: '执行中', tone: 'active'},
  waiting_for_approval: {label: '等待确认', tone: 'active'},
  cancelling: {label: '正在取消', tone: 'active'},
  succeeded: {label: '已完成', tone: 'done'},
  failed: {label: '失败', tone: 'failed'},
  cancelled: {label: '已取消', tone: 'failed'},
  interrupted: {label: '已中断', tone: 'failed'},
};

function resetSnapshotFor(
  event: RunEvent,
  conversationId: string,
  runId: string,
): Snapshot | null {
  const latest = event.payload.latest_seq;
  const snapshot = event.payload.snapshot as Snapshot | undefined;
  if (
    event.type !== 'run.reset'
    || event.conversation_id !== conversationId
    || event.run_id !== runId
    || !snapshot
    || snapshot.conversation?.id !== conversationId
    || typeof latest !== 'number'
    || !Number.isInteger(latest)
    || latest < 0
    || latest !== event.seq
    || snapshot.last_seq !== latest
    || !snapshot.runs?.some(run => run.id === runId)
  ) {
    return null;
  }
  return snapshot;
}

function initialTheme(): 'dark' | 'light' {
  const saved = localStorage.getItem('syncore-theme');
  if (saved === 'dark' || saved === 'light') return saved;
  // 明亮主题是产品默认；用户切换后以本地保存的选择为准。
  return 'light';
}

export function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(initialTheme);
  const [route, setRoute] = useState<Route>(parseRoute);
  const [settingsNavCollapsed, setSettingsNavCollapsed] = useState(false);
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [experts, setExperts] = useState<Expert[] | null>(null);
  const [workspaceExperts, setWorkspaceExperts] = useState<WorkspaceExpert[]>([]);
  const [input, setInput] = useState('');
  const [contextUsage, setContextUsage] = useState<ContextUsage | null>(null);
  const [contextError, setContextError] = useState('');
  const [contextLoading, setContextLoading] = useState(false);
  const [historicalTrace, setHistoricalTrace] = useState<HistoricalTrace | null>(null);
  const [approvalAnswer, setApprovalAnswer] = useState('');
  const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [artifactDownloadId, setArtifactDownloadId] = useState<string | null>(null);
  const [workspaceSaving, setWorkspaceSaving] = useState(false);
  const [runtimeConfig, setRuntimeConfig] = useState<WorkspaceRuntimeConfig | null>(null);
  const subscription = useRef<AbortController | null>(null);
  const runtimeConfigRequest = useRef(0);
  const streamTask = useRef<Promise<void> | null>(null);
  const contextRequest = useRef(0);
  const conversationStore = useConversationStore();
  const initialLoad = useRef<{
    token: ReturnType<typeof conversationStore.beginReload>;
    request: Promise<Bootstrap>;
  } | null>(null);
  const conversationView = conversationStore.active;
  const snapshot = conversationView?.snapshot ?? null;
  const events = conversationView?.events ?? [];
  const draft = conversationView?.draft ?? '';
  const reasoning = conversationView?.reasoning ?? '';
  const approval = conversationView?.approval ?? null;
  const sending = conversationView?.sending ?? false;
  const connected = conversationView?.connected ?? false;
  const error = conversationStore.error;
  const setError = (message: string) => conversationStore.setError(message);
  const clearError = () => conversationStore.clearError();
  const {layout, setLeft, setRight, resetLeft, resetRight, toggleLeft, toggleRight, keyboardStep} = usePanelLayout();

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('syncore-theme', theme);
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#0b0d12' : '#f3f4f7');
  }, [theme]);

  useEffect(() => {
    const syncRoute = () => {
      setRoute(parseRoute());
      setSettingsNavCollapsed(false);
    };
    window.addEventListener('hashchange', syncRoute);
    window.addEventListener('popstate', syncRoute);
    return () => {
      window.removeEventListener('hashchange', syncRoute);
      window.removeEventListener('popstate', syncRoute);
    };
  }, []);

  const openSettings = (section: SettingsSection = 'providers') => {
    window.location.hash = '#/settings/' + section;
    setRoute({view: 'settings', section});
    setSettingsNavCollapsed(false);
  };

  const closeSettings = () => {
    window.location.hash = '#/';
    setRoute({view: 'workbench'});
  };

  const loadRuntimeConfig = async (workspaceId: string) => {
    const ticket = ++runtimeConfigRequest.current;
    try {
      const config = await workbenchApi.runtimeConfig(workspaceId);
      if (ticket === runtimeConfigRequest.current) setRuntimeConfig(config);
    } catch {
      if (ticket === runtimeConfigRequest.current) setRuntimeConfig(null);
    }
  };

  const saveRuntimeConfig = async (body: WorkspaceRuntimeConfigUpdate) => {
    if (!bootstrap) return;
    await workbenchApi.updateRuntimeConfig(bootstrap.current_workspace_id, body);
    await reloadBootstrap();
  };

  /** Expert 列表以 /experts 为运行时事实源；Bootstrap 仅作首屏 API 失败时的兜底。 */
  const loadExperts = async () => {
    try {
      setExperts(await workbenchApi.listExperts());
    } catch {
      // 保留上一次 API 结果或 Bootstrap 兜底，不把本地读取失败伪装成空列表。
    }
  };

  const loadWorkspaceExperts = async (workspaceId: string) => {
    try {
      const [active, archived] = await Promise.all([
        workbenchApi.listWorkspaceExperts(workspaceId),
        workbenchApi.listWorkspaceExperts(workspaceId, true),
      ]);
      setWorkspaceExperts([...active, ...archived]);
    } catch {
      // 实例列表是独立读模型；读取失败时保留上一次结果，不伪装成空列表。
    }
  };

  const createExpert = async (body: Parameters<typeof workbenchApi.createExpert>[0]) => {
    await workbenchApi.createExpert(body);
    await loadExperts();
  };

  const updateExpert = async (expertId: string, body: Parameters<typeof workbenchApi.updateExpert>[1]) => {
    await workbenchApi.updateExpert(expertId, body);
    await loadExperts();
  };

  const archiveExpert = async (expertId: string) => {
    await workbenchApi.archiveExpert(expertId);
    await loadExperts();
  };

  const unarchiveExpert = async (expertId: string) => {
    await workbenchApi.unarchiveExpert(expertId);
    await loadExperts();
  };

  const deleteExpert = async (expertId: string) => {
    await workbenchApi.deleteExpert(expertId);
    await loadExperts();
    await reloadBootstrap();
  };

  const createWorkspaceExpert = async (body: WorkspaceExpertCreate) => {
    await workbenchApi.createWorkspaceExpert(body);
    await loadWorkspaceExperts(body.workspace_id);
  };

  const syncWorkspaceExpert = async (workspaceExpertId: string) => {
    const instance = await workbenchApi.syncWorkspaceExpert(workspaceExpertId);
    await loadWorkspaceExperts(instance.workspace_id);
  };

  const archiveWorkspaceExpert = async (workspaceExpertId: string) => {
    const instance = await workbenchApi.archiveWorkspaceExpert(workspaceExpertId);
    await loadWorkspaceExperts(instance.workspace_id);
  };

  const deleteWorkspaceExpert = async (workspaceExpertId: string) => {
    const instance = workspaceExperts.find(item => item.id === workspaceExpertId);
    await workbenchApi.deleteWorkspaceExpert(workspaceExpertId);
    if (instance) await loadWorkspaceExperts(instance.workspace_id);
  };

  const createExpertConversation = async (expertId: string) => {
    const conversation = await workbenchApi.createExpertConversation(expertId, '未命名探索');
    await reloadBootstrap();
    closeSettings();
    await selectConversation(conversation.id);
  };

  /** 每次快照请求都有独立 ticket；切换会话会让迟到响应在 reducer 前就被拒绝。 */
  const refreshSnapshot = async (conversationId?: string, resetTransient = false) => {
    const id = conversationId ?? conversationStore.currentConversationId();
    if (!id) return null;
    const token = conversationStore.beginSnapshot(id);
    try {
      const fresh = await workbenchApi.snapshot(id);
      return conversationStore.applySnapshot(token, fresh, resetTransient) ? fresh : null;
    } catch (cause) {
      conversationStore.failRequest(token, cause instanceof Error ? cause.message : '无法读取会话快照');
      throw cause;
    }
  };

  /** 上下文用量按会话读取；用请求序号丢弃切换会话后迟到的响应。 */
  const refreshContextUsage = async (conversationId?: string) => {
    const id = conversationId ?? conversationStore.currentConversationId();
    if (!id) return;
    const ticket = ++contextRequest.current;
    setContextLoading(true);
    try {
      const usage = await workbenchApi.contextUsage(id);
      if (ticket !== contextRequest.current) return;
      setContextUsage(usage);
      setContextError('');
    } catch (cause) {
      if (ticket !== contextRequest.current) return;
      setContextUsage(null);
      setContextError(cause instanceof Error ? cause.message : '无法读取上下文用量');
    } finally {
      if (ticket === contextRequest.current) setContextLoading(false);
    }
  };

  const followRun = async (
    runId: string,
    after = 0,
    generation = conversationStore.currentGeneration(),
  ) => {
    const conversationId = conversationStore.currentConversationId();
    if (!conversationId || !conversationStore.isGenerationCurrent(generation)) return;
    subscription.current?.abort();
    const controller = new AbortController();
    subscription.current = controller;
    const streamToken = conversationStore.beginStream(conversationId, runId);
    let cursor = after;
    let terminal = false;
    while (!controller.signal.aborted && !terminal) {
      let needsSnapshot = false;
      try {
        conversationStore.clearError(conversationId);
        conversationStore.setConnected(streamToken, true);
        await streamRun(
          runId,
          cursor,
          event => {
            if (!conversationStore.isStreamCurrent(streamToken)) return;
            if (event.conversation_id !== conversationId || event.run_id !== runId) return;
            if (event.seq <= cursor) return;

            if (event.type === 'run.reset') {
              const resetSnapshot = resetSnapshotFor(event, conversationId, runId);
              if (!resetSnapshot) {
                // reset 自身字段不可信时不能部分消费，直接以权威快照重新对齐。
                needsSnapshot = true;
                throw new Error('run_reset_invalid');
              }
              conversationStore.applyReset(streamToken, event, resetSnapshot);
              cursor = resetSnapshot.last_seq;
              const resetRun = resetSnapshot.runs.find(run => run.id === runId);
              if (
                resetSnapshot.active_run_id !== runId
                || !resetRun
                || terminalStatuses.includes(resetRun.status)
              ) {
                terminal = true;
                conversationStore.setConnected(streamToken, false);
                if (resetSnapshot.messages.length > 0 || resetSnapshot.a2ui_messages.length > 0) {
                  void refreshContextUsage(conversationId);
                }
              }
              return;
            }

            if (event.seq !== cursor + 1) {
              // 服务端应先用 run.reset 覆盖缺口；客户端仍保留跳号防线。
              needsSnapshot = true;
              throw new Error('event_seq_gap');
            }
            cursor = event.seq;
            conversationStore.applyEvent(streamToken, event);
            if (event.type === 'approval.required') {
              // 权威快照带回 conversation.active_run_status，左栏状态不应等到终态才变。
              void refreshSnapshot(conversationId).catch(() => undefined);
            }
            if (isTerminalEvent(event.type)) {
              terminal = true;
              conversationStore.setConnected(streamToken, false);
              void refreshSnapshot(conversationId)
                .then(fresh => {
                  if (
                    fresh
                    && conversationStore.isGenerationCurrent(generation)
                    && (fresh.messages.length > 0 || fresh.a2ui_messages.length > 0)
                  ) {
                    void refreshContextUsage(fresh.conversation.id);
                  }
                })
                .catch(() => undefined);
            }
          },
          controller.signal,
        );
        conversationStore.setConnected(streamToken, false);
      } catch (cause) {
        if (controller.signal.aborted) break;
        conversationStore.setConnected(streamToken, false);
        if (!conversationStore.isStreamCurrent(streamToken)) break;
        if (!needsSnapshot) {
          const message = cause instanceof Error && cause.name !== 'TypeError'
            ? cause.message
            : '事件连接中断，正在从快照恢复';
          conversationStore.setError(message, generation, conversationId);
        }
      }
      if (controller.signal.aborted || terminal || !conversationStore.isStreamCurrent(streamToken)) break;
      try {
        // 跳号/非法 reset 的恢复必须丢弃 transient，避免旧 delta 拼到新快照上。
        const fresh = await refreshSnapshot(conversationId, needsSnapshot);
        if (!fresh?.active_run_id || fresh.active_run_id !== runId) break;
        cursor = fresh.last_seq;
        if (needsSnapshot) continue;
        await new Promise(resolve => setTimeout(resolve, 700));
      } catch {
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
    }
    if (subscription.current === controller) subscription.current = null;
    conversationStore.endStream(streamToken);
  };

  useEffect(() => {
    // StrictMode 会先清理再重跑 effect；复用同一个首屏请求，避免两次并发 bootstrap。
    if (!initialLoad.current) {
      const token = conversationStore.beginReload();
      initialLoad.current = {token, request: workbenchApi.bootstrap()};
    }
    const {token, request} = initialLoad.current;
    let alive = true;
    request
      .then(data => {
        if (!alive || !conversationStore.isGenerationCurrent(token.generation)) return;
        setBootstrap(data);
        void loadExperts();
        void loadRuntimeConfig(data.current_workspace_id);
        if (!conversationStore.applySnapshot(token, data.snapshot, true)) return;
        if (data.snapshot.messages.length > 0 || data.snapshot.a2ui_messages.length > 0) {
          void refreshContextUsage(data.snapshot.conversation.id);
        }
        if (data.snapshot.active_run_id) {
          streamTask.current = followRun(data.snapshot.active_run_id, data.snapshot.last_seq, token.generation);
        }
      })
      .catch(cause => {
        if (!alive) return;
        conversationStore.setError(
          cause instanceof Error ? cause.message : '无法连接本地后端',
          token.generation,
        );
      });
    return () => {
      alive = false;
      subscription.current?.abort();
    };
  }, []);


  useEffect(() => {
    if (route.view !== 'settings' || route.section !== 'experts' || !bootstrap) return;
    void loadWorkspaceExperts(bootstrap.current_workspace_id);
  }, [route.view, route.view === 'settings' ? route.section : null, bootstrap?.current_workspace_id]);

  // 后端在首次 Run 时改写会话标题与更新时间，左栏列表必须跟随当前快照，不等刷新。
  useEffect(() => {
    if (!snapshot) return;
    setBootstrap(previous => {
      if (!previous) return previous;
      const fresh = snapshot.conversation;
      const exists = previous.conversations.some(item => item.id === fresh.id);
      const conversations = exists
        ? previous.conversations.map(item => (item.id === fresh.id ? fresh : item))
        : [fresh, ...previous.conversations];
      return {...previous, conversations};
    });
  }, [snapshot]);

  // default 配置属于 Workspace，不属于 Expert；会话级覆盖为空时才回退 WRC。
  const currentRuntimeConfig = runtimeConfig?.workspace_id === bootstrap?.current_workspace_id
    ? runtimeConfig
    : null;
  const effectiveProviderId = snapshot?.conversation.provider_id ?? currentRuntimeConfig?.provider_id ?? null;
  const effectiveModel = snapshot?.conversation.model ?? currentRuntimeConfig?.model ?? null;
  const effectiveThinking = snapshot?.conversation.thinking ?? currentRuntimeConfig?.thinking ?? null;
  const selectedProvider = bootstrap?.providers?.find(
    provider => provider.id === effectiveProviderId && provider.enabled && provider.secret_configured,
  ) ?? null;
  const selectedModel = selectedProvider?.models?.find(model => model.id === effectiveModel) ?? null;
  const effectiveReasoningLevel = snapshot?.conversation.reasoning_level
    ?? currentRuntimeConfig?.reasoning_level
    ?? selectedModel?.default_reasoning_level
    ?? null;
  const modelReady = Boolean(selectedModel) || bootstrap?.runtime === 'fake';
  const modelLabel = selectedModel?.display_name
    ?? (bootstrap?.runtime === 'fake' ? currentRuntimeConfig?.model ?? bootstrap.model : '未选择模型');
  const currentWorkspace = bootstrap?.workspaces.find(
    workspace => workspace.id === bootstrap.current_workspace_id,
  ) ?? null;
  const a2uiEnabled = currentWorkspace?.a2ui_enabled !== false;
  const workspaceNames = useMemo(
    () => new Map((bootstrap?.workspaces ?? []).map(workspace => [workspace.id, workspace.name])),
    [bootstrap?.workspaces],
  );

  const activeRun = useMemo(
    () => snapshot?.runs.find(run => run.id === snapshot.active_run_id && !terminalStatuses.includes(run.status)) ?? null,
    [snapshot],
  );
  const focusRun = activeRun ?? snapshot?.runs[0] ?? null;
  const busy = sending || Boolean(activeRun);

  useEffect(() => {
    setHistoricalTrace(null);
    if (!focusRun || !terminalStatuses.includes(focusRun.status)) return;
    let alive = true;
    workbenchApi.runTrace(focusRun.id)
      .then(trace => {
        if (alive) setHistoricalTrace(trace);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [focusRun?.id, focusRun?.status]);

  const applyConversation = (conversation: Conversation) => {
    conversationStore.updateConversation(conversation);
  };

  /** 管理操作成功后统一重拉 bootstrap；当前工作区没有会话时 snapshot 置空，主区显示空态。 */
  const reloadBootstrap = async () => {
    const token = conversationStore.beginReload();
    subscription.current?.abort();
    const data = await workbenchApi.bootstrap();
    if (!conversationStore.isGenerationCurrent(token.generation)) return;
    setBootstrap(data);
    void loadExperts();
    void loadRuntimeConfig(data.current_workspace_id);
    setContextUsage(null);
    setContextError('');
    if (data.snapshot.conversation.workspace_id !== data.current_workspace_id) {
      conversationStore.clearSnapshot(token);
      return;
    }
    if (!conversationStore.applySnapshot(token, data.snapshot, true)) return;
    if (data.snapshot.messages.length > 0 || data.snapshot.a2ui_messages.length > 0) {
      void refreshContextUsage(data.snapshot.conversation.id);
    }
    if (data.snapshot.active_run_id) {
      streamTask.current = followRun(data.snapshot.active_run_id, data.snapshot.last_seq, token.generation);
    }
  };

  const selectConversation = async (conversationId: string) => {
    const previousId = conversationStore.currentConversationId();
    if (conversationId === previousId) return;
    const token = conversationStore.beginSwitch(conversationId);
    subscription.current?.abort();
    contextRequest.current += 1;
    setContextUsage(null);
    setContextError('');
    setContextLoading(false);
    try {
      const fresh = await workbenchApi.snapshot(conversationId);
      if (!conversationStore.applySnapshot(token, fresh, true)) return;
      if (fresh.messages.length > 0 || fresh.a2ui_messages.length > 0) {
        void refreshContextUsage(fresh.conversation.id);
      }
      if (fresh.active_run_id) {
        streamTask.current = followRun(fresh.active_run_id, fresh.last_seq, token.generation);
      }
    } catch (cause) {
      // 切换失败时 reducer 仍保留旧会话，避免主对话区被清空。
      if (!conversationStore.isGenerationCurrent(token.generation)) return;
      conversationStore.setError(
        cause instanceof Error ? cause.message : '无法加载会话',
        token.generation,
        previousId ?? undefined,
      );
    }
  };

  const send = async (event?: FormEvent) => {
    event?.preventDefault();
    const message = input.trim();
    if (!message || !snapshot || busy) return;
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    if (!modelReady) {
      setError('请先在输入区选择模型');
      return;
    }
    conversationStore.prepareRun(conversationId);
    try {
      const result = await workbenchApi.createRun(conversationId, message, newOperationId());
      if (
        !conversationStore.isGenerationCurrent(generation)
        || conversationStore.currentConversationId() !== conversationId
      ) {
        return;
      }
      setInput('');
      conversationStore.beginRun(conversationId, result.run);
      const fresh = await refreshSnapshot(conversationId);
      if (!conversationStore.isGenerationCurrent(generation)) return;
      streamTask.current = followRun(result.run.id, fresh?.last_seq ?? 0, generation);
    } catch (cause) {
      if (conversationStore.isGenerationCurrent(generation)) {
        conversationStore.setError(
          cause instanceof Error ? cause.message : 'Run 创建失败',
          generation,
          conversationId,
        );
      }
    } finally {
      conversationStore.setSending(conversationId, false, generation);
    }
  };

  const sendAction = async (action: unknown) => {
    if (!a2uiEnabled) {
      setError('当前 Workspace 已关闭 A2UI，不能发起界面操作');
      return;
    }
    if (!snapshot || busy) {
      setError('当前 Run 结束后才能发起新的界面操作');
      return;
    }
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    conversationStore.prepareRun(conversationId);
    try {
      const result = await workbenchApi.action(conversationId, action, newOperationId());
      if (
        !conversationStore.isGenerationCurrent(generation)
        || conversationStore.currentConversationId() !== conversationId
      ) {
        return;
      }
      conversationStore.beginRun(conversationId, result.run);
      const fresh = await refreshSnapshot(conversationId);
      if (!conversationStore.isGenerationCurrent(generation)) return;
      streamTask.current = followRun(result.run.id, fresh?.last_seq ?? 0, generation);
    } catch (cause) {
      if (conversationStore.isGenerationCurrent(generation)) {
        conversationStore.setError(
          cause instanceof Error ? cause.message : '界面操作失败',
          generation,
          conversationId,
        );
      }
    } finally {
      conversationStore.setSending(conversationId, false, generation);
    }
  };

  /** 模型与思考模式保存到当前会话，并就地同步 snapshot，避免整页 bootstrap 与串会话。 */
  const selectModel = async (providerId: string, model: string) => {
    if (!snapshot) return;
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    conversationStore.clearError(conversationId);
    try {
      const updated = await workbenchApi.updateConversationModel(conversationId, {
        provider_id: providerId,
        model,
        thinking: effectiveThinking,
      });
      if (conversationStore.isGenerationCurrent(generation)) applyConversation(updated);
    } catch (cause) {
      if (conversationStore.isGenerationCurrent(generation)) {
        conversationStore.setError(
          cause instanceof Error ? cause.message : '模型切换失败',
          generation,
          conversationId,
        );
      }
      throw cause;
    }
  };

  const selectThinking = async (thinking: boolean | null) => {
    if (!snapshot) return;
    if (!effectiveProviderId || !effectiveModel) {
      const cause = new Error('请先选择模型');
      setError(cause.message);
      throw cause;
    }
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    conversationStore.clearError(conversationId);
    try {
      const updated = await workbenchApi.updateConversationModel(conversationId, {
        provider_id: effectiveProviderId,
        model: effectiveModel,
        thinking,
        reasoning_level: effectiveReasoningLevel,
      });
      if (conversationStore.isGenerationCurrent(generation)) applyConversation(updated);
    } catch (cause) {
      if (conversationStore.isGenerationCurrent(generation)) {
        conversationStore.setError(
          cause instanceof Error ? cause.message : '思考模式切换失败',
          generation,
          conversationId,
        );
      }
      throw cause;
    }
  };

  const selectReasoningLevel = async (level: string | null) => {
    if (!snapshot) return;
    if (!effectiveProviderId || !effectiveModel) {
      const cause = new Error('请先选择模型');
      setError(cause.message);
      throw cause;
    }
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    conversationStore.clearError(conversationId);
    try {
      const updated = await workbenchApi.updateConversationModel(conversationId, {
        provider_id: effectiveProviderId,
        model: effectiveModel,
        thinking: effectiveThinking,
        reasoning_level: level,
      });
      if (conversationStore.isGenerationCurrent(generation)) applyConversation(updated);
    } catch (cause) {
      if (conversationStore.isGenerationCurrent(generation)) {
        conversationStore.setError(
          cause instanceof Error ? cause.message : 'Reasoning 档位切换失败',
          generation,
          conversationId,
        );
      }
      throw cause;
    }
  };


  const refreshComposition = async (conversationId: string) => {
    await refreshSnapshot(conversationId);
  };

  const attachCompositionParticipant = async (workspaceExpertId: string) => {
    const conversationId = snapshot?.conversation.id;
    if (!conversationId) return;
    await workbenchApi.attachConversationParticipant(conversationId, workspaceExpertId);
    await refreshComposition(conversationId);
  };

  const detachCompositionParticipant = async (workspaceExpertId: string) => {
    const conversationId = snapshot?.conversation.id;
    if (!conversationId) return;
    await workbenchApi.detachConversationParticipant(conversationId, workspaceExpertId);
    await refreshComposition(conversationId);
  };

  const changeCompositionPrimary = async (workspaceExpertId: string | null) => {
    const conversationId = snapshot?.conversation.id;
    if (!conversationId) return;
    const participantIds = snapshot ? activeCompositionParticipantIds(snapshot.conversation) : [];
    await workbenchApi.updateConversationNextComposition(conversationId, {
      primary_workspace_expert_id: workspaceExpertId,
      participant_workspace_expert_ids: participantIds,
    });
    await refreshComposition(conversationId);
  };

  const createConversation = async (workspaceId: string) => {
    const conversation = await workbenchApi.createConversation('未命名探索', workspaceId);
    await reloadBootstrap();
    await selectConversation(conversation.id);
  };

  const sidebarActions: SidebarActions = {
    selectConversation: conversationId => void selectConversation(conversationId),
    createConversation,
    renameConversation: async (conversationId, title) => {
      await workbenchApi.renameConversation(conversationId, title);
      await reloadBootstrap();
    },
    deleteConversation: async conversationId => {
      // 永久删除只发生在归档区；后端在当前工作区无会话时会播种「新的会话」。
      await workbenchApi.deleteConversation(conversationId);
      await reloadBootstrap();
    },
    archiveConversation: async conversationId => {
      await workbenchApi.archiveConversation(conversationId);
      await reloadBootstrap();
    },
    unarchiveConversation: async conversationId => {
      await workbenchApi.unarchiveConversation(conversationId);
      await reloadBootstrap();
    },
    loadArchive: () => workbenchApi.archive(),
    createWorkspaceFromPicker: async () => {
      const created = await workbenchApi.pickWorkspace();
      if (created) await reloadBootstrap();
    },
    renameWorkspace: async (workspaceId, name) => {
      await workbenchApi.renameWorkspace(workspaceId, name);
      await reloadBootstrap();
    },
    activateWorkspace: async workspaceId => {
      await workbenchApi.activateWorkspace(workspaceId);
      await reloadBootstrap();
    },
    archiveWorkspace: async workspaceId => {
      await workbenchApi.archiveWorkspace(workspaceId);
      await reloadBootstrap();
    },
    unarchiveWorkspace: async workspaceId => {
      await workbenchApi.unarchiveWorkspace(workspaceId);
      await reloadBootstrap();
    },
    deleteWorkspace: async workspaceId => {
      await workbenchApi.deleteWorkspace(workspaceId);
      await reloadBootstrap();
    },
    revealWorkspace: async workspaceId => {
      await workbenchApi.revealWorkspace(workspaceId);
    },
  };

  const cancel = async () => {
    if (!activeRun) return;
    const conversationId = snapshot?.conversation.id;
    try {
      await workbenchApi.cancel(activeRun.id);
      if (conversationId) void refreshSnapshot(conversationId).catch(() => undefined);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '取消 Run 失败');
    }
  };

  const decide = async (decision: 'approve' | 'reject' | 'respond') => {
    if (!activeRun || !snapshot || !approval || approvalSubmitting) return;
    const answer = approvalAnswer.trim();
    if (decision === 'respond' && !answer) {
      setError('回答不能为空');
      return;
    }
    const conversationId = snapshot.conversation.id;
    const generation = conversationStore.currentGeneration();
    setApprovalSubmitting(true);
    // 长连接会占用浏览器到同一 origin 的请求槽；先释放 SSE，决策成功后再重连。
    subscription.current?.abort();
    subscription.current = null;
    // abort 只发出取消信号；优先等 follow loop 退出并 endStream，但设置
    // 上限，避免异常/被代理卡住的长连接永久阻塞审批。
    await Promise.race([
      streamTask.current?.catch(() => undefined) ?? Promise.resolve(),
      new Promise(resolve => setTimeout(resolve, 500)),
    ]);
    try {
      await workbenchApi.approve(activeRun.id, {
        decision,
        answer: decision === 'respond' ? answer : null,
        expected_action_hash: approval.action_hash ?? null,
        interrupt_id: approval.approval_id,
      });
      // 只有服务端确认成功才收起卡片；失败保留并允许重试。
      conversationStore.decideApproval(conversationId, activeRun.id);
      setApprovalAnswer('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '审批提交失败');
      setApprovalSubmitting(false);
      return;
    }
    try {
      const fresh = await refreshSnapshot(conversationId);
      if (fresh?.active_run_id && conversationStore.isGenerationCurrent(generation)) {
        streamTask.current = followRun(fresh.active_run_id, fresh.last_seq, generation);
      }
    } catch {
      setError('审批已提交，但运行事件重连失败；可刷新会话恢复');
    } finally {
      setApprovalSubmitting(false);
    }
  };

  const toggleWorkspaceA2UI = async () => {
    if (!currentWorkspace || workspaceSaving) return;
    setWorkspaceSaving(true);
    setError('');
    try {
      const updated = await workbenchApi.updateWorkspaceA2UI(
        currentWorkspace.id,
        !a2uiEnabled,
      );
      setBootstrap(previous => previous ? {
        ...previous,
        workspaces: previous.workspaces.map(item => item.id === updated.id ? updated : item),
      } : previous);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'A2UI 设置保存失败');
    } finally {
      setWorkspaceSaving(false);
    }
  };

  const downloadArtifact = async (artifact: Artifact) => {
    if (artifactDownloadId) return;
    setArtifactDownloadId(artifact.id);
    let objectUrl = '';
    try {
      const blob = await workbenchApi.artifactBlob(artifact.id);
      objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = artifact.name;
      link.rel = 'noopener';
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '产物下载失败');
    } finally {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      setArtifactDownloadId(null);
    }
  };

  const suggestion = (text: string) => {
    setInput(text);
    document.getElementById('composer-input')?.focus();
  };

  const stageStyle = {
    '--pointer-x': '72%',
    '--pointer-y': '18%',
  } as CSSProperties;

  useEffect(() => {
    setApprovalAnswer('');
    setApprovalSubmitting(false);
  }, [approval?.approval_id]);

  // token 仅存在于模块内存；页面卸载或离开时立即清空，不写入 URL/Storage。
  useEffect(() => {
    const clear = () => clearLocalToken();
    window.addEventListener('pagehide', clear);
    return () => {
      window.removeEventListener('pagehide', clear);
      clear();
    };
  }, []);


  const workbenchStyle = {
    '--left-width': layout.leftCollapsed ? '0px' : layout.left + 'px',
    '--right-width': layout.rightCollapsed ? '0px' : layout.right + 'px',
    gridTemplateColumns: (layout.leftCollapsed ? '0px' : layout.left + 'px')
      + ' minmax(0, 1fr) '
      + (layout.rightCollapsed ? '0px' : layout.right + 'px'),
  } as CSSProperties;

  if (!bootstrap) {
    return (
      <main className="loading-screen">
        <div className="loading-orbit"><Orbit size={42} /></div>
        <p className="eyebrow">SYNCORE / LOCAL RUNTIME</p>
        <h1>正在建立运行画布</h1>
        {error && <p role="alert">{error}</p>}
      </main>
    );
  }

  return (
    <div className="app-shell" style={stageStyle}>
      <div className="ambient" aria-hidden="true">
        <div className="ambient-grid" />
        <div className="ambient-orb ambient-orb-one" />
        <div className="ambient-orb ambient-orb-two" />
        <div className="ambient-word">SYNCORE</div>
      </div>

      <Topbar
        connected={connected}
        leftCollapsed={route.view === 'settings' ? settingsNavCollapsed : layout.leftCollapsed}
        rightCollapsed={layout.rightCollapsed}
        onToggleLeft={route.view === 'settings' ? () => setSettingsNavCollapsed(previous => !previous) : toggleLeft}
        onToggleRight={toggleRight}
        conversations={bootstrap.conversations}
        workspaceNames={workspaceNames}
        onSelectConversation={conversationId => {
          if (route.view === 'settings') closeSettings();
          void selectConversation(conversationId);
        }}
        runStatus={focusRun ? runStatusMeta[focusRun.status] : null}
        showInspectorToggle={route.view === 'workbench'}
      />

      <div className="app-body">
        <AppRail
          view={route.view}
          onNavigate={view => {
            if (view === 'settings') openSettings();
            else closeSettings();
          }}
        />
        {route.view === 'settings' ? (
          <SettingsPage
            section={route.section}
            theme={theme}
            navCollapsed={settingsNavCollapsed}
            workspaceId={bootstrap.current_workspace_id}
            runtimeConfig={currentRuntimeConfig}
            providers={bootstrap.providers ?? []}
            experts={experts ?? bootstrap.experts}
            workspaceExperts={workspaceExperts}
            conversations={bootstrap.conversations}
            workspaces={bootstrap.workspaces}
            onThemeChange={setTheme}
            onSectionChange={section => openSettings(section)}
            onSaveRuntimeConfig={saveRuntimeConfig}
            onCreateExpert={createExpert}
            onUpdateExpert={updateExpert}
            onArchiveExpert={archiveExpert}
            onUnarchiveExpert={unarchiveExpert}
            onDeleteExpert={deleteExpert}
            onCreateWorkspaceExpert={createWorkspaceExpert}
            onSyncWorkspaceExpert={syncWorkspaceExpert}
            onArchiveWorkspaceExpert={archiveWorkspaceExpert}
            onDeleteWorkspaceExpert={deleteWorkspaceExpert}
            onCreateExpertConversation={createExpertConversation}
            onOpenConversation={conversationId => {
              closeSettings();
              void selectConversation(conversationId);
            }}
            onBack={closeSettings}
            onChanged={reloadBootstrap}
          />
        ) : (
      <div
        className={cx(
          'workbench-grid',
          layout.leftCollapsed && 'is-left-collapsed',
          layout.rightCollapsed && 'is-right-collapsed',
        )}
        style={workbenchStyle}
      >
        {!layout.leftCollapsed && (
          <ResizeHandle
            side="left"
            width={layout.left}
            min={PANEL_LIMITS.left.min}
            max={PANEL_LIMITS.left.max}
            step={keyboardStep}
            label="调整左栏宽度"
            controls="workbench-sidebar"
            onResize={setLeft}
            onReset={resetLeft}
          />
        )}
        {!layout.rightCollapsed && (
          <ResizeHandle
            side="right"
            width={layout.right}
            min={PANEL_LIMITS.right.min}
            max={PANEL_LIMITS.right.max}
            step={keyboardStep}
            label="调整右栏宽度"
            controls="workbench-inspector"
            onResize={setRight}
            onReset={resetRight}
          />
        )}
        <Sidebar
          id="workbench-sidebar"
          workspaces={bootstrap.workspaces}
          experts={experts ?? bootstrap.experts}
          conversations={bootstrap.conversations}
          activeConversationId={snapshot?.conversation.id ?? ''}
          currentWorkspaceId={bootstrap.current_workspace_id}
          currentModel={modelLabel}
          onOpenProviderSettings={() => openSettings('providers')}
          onOpenRuntimeSettings={() => openSettings('runtime')}
          actions={sidebarActions}
        />

        {!snapshot ? (
          <main className="conversation-stage">
            <div className="stage-empty">
              <h2>这个工作区还没有对话</h2>
              <p>当前工作区没有可显示的会话。新建对话后即可开始运行。</p>
              <button
                type="button"
                className="stage-empty-action"
                onClick={() => void createConversation(bootstrap.current_workspace_id)}
              >
                新建对话
              </button>
            </div>
          </main>
        ) : (
        <main className={cx('conversation-stage', snapshot.messages.length > 0 && 'has-messages')}>
          <div className="stage-ruler" aria-hidden="true">
            <span>CONVERSATION / {snapshot.conversation.id.slice(0, 8).toUpperCase()}</span>
            <span>SEQ {String(snapshot.last_seq).padStart(4, '0')}</span>
          </div>

          <AnimatePresence>
            {snapshot.messages.length === 0 && (
              <motion.section
                className="hero"
                initial={{opacity: 0, y: 24}}
                animate={{opacity: 1, y: 0}}
                exit={{opacity: 0, y: -30, scale: 0.98}}
                transition={{type: 'spring', stiffness: 90, damping: 18}}
              >
                <div className="hero-meta"><Zap size={17} /><span>FROM INTENT TO INTERACTION</span></div>
                <h1>
                  <span>让想法</span>
                  <em>开始运行。</em>
                </h1>
                <p className="hero-intro">
                  一个与本地 Agent 共同工作的交互画布。观察每次推理、介入关键决策，
                  让文本之外的结构化界面自然生长。
                </p>
                <div className="suggestion-grid">
                  <button onClick={() => suggestion('展示本次运行指标表格')}>
                    <Braces size={18} /><span>生成 A2UI 表格</span><ArrowUpRight size={16} />
                  </button>
                  <button onClick={() => suggestion('请求审批并写入一份运行报告')}>
                    <ShieldCheck size={18} /><span>体验人工审批</span><ArrowUpRight size={16} />
                  </button>
                </div>
              </motion.section>
            )}
          </AnimatePresence>

          <section className="message-stream" aria-label="会话消息" aria-live="polite">
            <ConversationStream
              messages={snapshot.messages}
              draft={draft}
              reasoning={reasoning}
              waiting={Boolean(activeRun) && !draft && !reasoning && !approval}
              run={focusRun}
              events={events}
              approval={approval}
              historicalTrace={historicalTrace}
              onOpenSettings={() => openSettings('providers')}
            />
            {a2uiEnabled && snapshot.a2ui_messages.length > 0 && (
              <Suspense fallback={<div className="empty-note">正在加载受信界面渲染器…</div>}>
                <A2uiMessages
                  key={snapshot.conversation.id + ':' + conversationView?.a2uiResetVersion}
                  conversationId={snapshot.conversation.id}
                  messages={snapshot.a2ui_messages}
                  resetKey={conversationView?.a2uiResetVersion ?? 0}
                  onAction={action => void sendAction(action)}
                />
              </Suspense>
            )}
            {!a2uiEnabled && snapshot.a2ui_messages.length > 0 && (
              <p className="empty-note a2ui-disabled-note">当前 Workspace 已关闭 A2UI，历史界面不会渲染。</p>
            )}
          </section>
          <ComposerDock
            error={error}
            onDismissError={clearError}
            approval={approval}
            activeRun={Boolean(activeRun)}
            answer={approvalAnswer}
            submitting={approvalSubmitting}
            onAnswerChange={setApprovalAnswer}
            onDecide={decision => void decide(decision)}
            busy={busy}
            input={input}
            onInputChange={setInput}
            onSend={send}
            sending={sending}
            providers={bootstrap.providers ?? []}
            providerId={effectiveProviderId}
            model={effectiveModel ?? ''}
            thinking={effectiveThinking}
            reasoningLevel={effectiveReasoningLevel}
            allowModelWithoutProvider={bootstrap.runtime === 'fake'}
            onSelectModel={selectModel}
            onThinking={selectThinking}
            onReasoningLevel={selectReasoningLevel}
            onOpenSettings={() => openSettings('providers')}
            onCancel={() => void cancel()}
            modelReady={modelReady}
            workspaceName={currentWorkspace?.name}
          />
        </main>
        )}

        <InspectorPanel
          id="workbench-inspector"
          snapshot={snapshot}
          activeRun={activeRun}
          focusRun={focusRun}
          events={events}
          approval={approval}
          contextUsage={contextUsage}
          contextError={contextError}
          contextLoading={contextLoading}
          onRefreshContext={() => void refreshContextUsage()}
          a2uiEnabled={a2uiEnabled}
          a2uiSaving={workspaceSaving}
          canToggleA2ui={Boolean(currentWorkspace)}
          onToggleA2ui={() => void toggleWorkspaceA2UI()}
          artifactDownloadId={artifactDownloadId}
          onDownloadArtifact={artifact => void downloadArtifact(artifact)}
          composition={snapshot ? (
            <ConversationComposition
              conversation={snapshot.conversation}
              busy={Boolean(activeRun)}
              onAttach={attachCompositionParticipant}
              onDetach={detachCompositionParticipant}
              onChangePrimary={changeCompositionPrimary}
            />
          ) : null}
        />
      </div>
        )}
      </div>
    </div>
  );
}