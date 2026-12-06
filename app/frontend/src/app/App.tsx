import {
  Activity,
  ArrowUp,
  ArrowUpRight,
  Braces,
  Check,
  CheckCircle2,
  CircleStop,
  Clock3,
  Cpu,
  Download,
  FileText,
  Layers3,
  LoaderCircle,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  MessageSquare,
  Moon,
  Orbit,
  ShieldCheck,
  Sun,
  Gauge,
  RefreshCw,
  X,
  Zap,
} from 'lucide-react';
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
import {Sidebar, type SidebarActions} from './Sidebar';
import {ResizeHandle} from '../components/ResizeHandle';
import {ConversationStream} from '../features/conversation/ConversationStream';
import {PANEL_LIMITS, usePanelLayout} from './usePanelLayout';
import {ModelPicker} from '../features/provider/ModelPicker';
import {ProviderSettings} from '../features/provider/ProviderSettings';
import {isTerminalEvent, useConversationStore} from './conversationStore';
import type {
  ApprovalPayload,
  Artifact,
  Bootstrap,
  Conversation,
  ContextUsage,
  RunEvent,
  RunStatus,
  Snapshot,
} from '../api/types';

const A2uiMessages = lazy(() =>
  import('../features/a2ui/A2uiMessages').then(module => ({default: module.A2uiMessages})),
);

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');
const terminalStatuses: RunStatus[] = ['succeeded', 'failed', 'cancelled', 'interrupted'];
const statusLabels: Record<RunStatus, string> = {
  pending: '等待调度',
  running: '正在运行',
  waiting_for_approval: '等待审批',
  cancelling: '正在取消',
  succeeded: '运行完成',
  failed: '运行失败',
  cancelled: '已取消',
  interrupted: '已中断',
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

function approvalAction(decision: 'approve' | 'reject' | 'respond'): string {
  if (decision === 'approve') return '批准继续';
  if (decision === 'reject') return '拒绝';
  return '提交回答';
}

function riskLabel(approval: ApprovalPayload): string {
  const level = approval.risk?.level;
  return typeof level === 'string' ? level : '未标注';
}

function formatTokens(value: number) {
  if (!Number.isFinite(value) || value <= 0) return '0';
  if (value >= 1_000_000) return (value / 1_000_000).toFixed(1).replace('.0', '') + 'M';
  if (value >= 1000) return (value / 1000).toFixed(1).replace('.0', '') + 'K';
  return String(Math.round(value));
}

function initialTheme(): 'dark' | 'light' {
  const saved = localStorage.getItem('syncore-theme');
  if (saved === 'dark' || saved === 'light') return saved;
  return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(initialTheme);
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [input, setInput] = useState('');
  const [providerSettingsOpen, setProviderSettingsOpen] = useState(false);
  const [contextUsage, setContextUsage] = useState<ContextUsage | null>(null);
  const [contextError, setContextError] = useState('');
  const [contextLoading, setContextLoading] = useState(false);
  const [approvalAnswer, setApprovalAnswer] = useState('');
  const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [artifactDownloadId, setArtifactDownloadId] = useState<string | null>(null);
  const [workspaceSaving, setWorkspaceSaving] = useState(false);
  const subscription = useRef<AbortController | null>(null);
  const streamTask = useRef<Promise<void> | null>(null);
  const contextRequest = useRef(0);
  const conversationStore = useConversationStore();
  const initialLoad = useRef<{
    token: ReturnType<typeof conversationStore.beginReload>;
    request: Promise<Bootstrap>;
  } | null>(null);
  const activeView = conversationStore.active;
  const snapshot = activeView?.snapshot ?? null;
  const events = activeView?.events ?? [];
  const draft = activeView?.draft ?? '';
  const reasoning = activeView?.reasoning ?? '';
  const approval = activeView?.approval ?? null;
  const sending = activeView?.sending ?? false;
  const connected = activeView?.connected ?? false;
  const error = conversationStore.error;
  const setError = (message: string) => conversationStore.setError(message);
  const clearError = () => conversationStore.clearError();
  const {layout, setLeft, setRight, resetLeft, resetRight, toggleLeft, toggleRight, keyboardStep} = usePanelLayout();

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('syncore-theme', theme);
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#090b10' : '#eeefe9');
  }, [theme]);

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

  const currentProfile = bootstrap?.profiles.find(
    profile => profile.workspace_id === bootstrap.current_workspace_id && profile.kind === 'default',
  ) ?? null;

  // 会话级字段优先；空值回退默认专家 Profile，与服务端 effective_profile 一致。
  const effectiveProviderId = snapshot?.conversation.provider_id ?? currentProfile?.provider_id ?? null;
  const effectiveModel = snapshot?.conversation.model ?? currentProfile?.model ?? null;
  const effectiveThinking = snapshot?.conversation.thinking ?? currentProfile?.thinking ?? null;
  const selectedProvider = bootstrap?.providers?.find(
    provider => provider.id === effectiveProviderId && provider.enabled && provider.secret_configured,
  ) ?? null;
  const selectedModel = selectedProvider?.models?.find(model => model.id === effectiveModel) ?? null;
  const modelReady = Boolean(selectedModel) || bootstrap?.runtime === 'fake';
  const modelLabel = selectedModel?.display_name
    ?? (bootstrap?.runtime === 'fake' ? bootstrap.model : '未选择模型');
  const currentWorkspace = bootstrap?.workspaces.find(
    workspace => workspace.id === bootstrap.current_workspace_id,
  ) ?? null;
  const a2uiEnabled = currentWorkspace?.a2ui_enabled !== false;
  const allowedApprovalDecisions = approval?.allowed_decisions?.length
    ? approval.allowed_decisions
    : ['approve', 'reject'];
  const riskReasons = Array.isArray(approval?.risk?.reasons)
    ? approval.risk.reasons.filter((item): item is string => typeof item === 'string')
    : [];

  const activeRun = useMemo(
    () => snapshot?.runs.find(run => run.id === snapshot.active_run_id && !terminalStatuses.includes(run.status)) ?? null,
    [snapshot],
  );
  const focusRun = activeRun ?? snapshot?.runs[0] ?? null;
  const busy = sending || Boolean(activeRun);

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
      // 后端在当前工作区无会话时会播种「新的会话」，因此删除后统一重拉 bootstrap，不保留特殊分支。
      await workbenchApi.deleteConversation(conversationId);
      await reloadBootstrap();
    },
    createWorkspace: async (rootPath, name) => {
      await workbenchApi.createWorkspace(rootPath, name);
      await reloadBootstrap();
    },
    renameWorkspace: async (workspaceId, name) => {
      await workbenchApi.renameWorkspace(workspaceId, name);
      await reloadBootstrap();
    },
    activateWorkspace: async workspaceId => {
      await workbenchApi.activateWorkspace(workspaceId);
      await reloadBootstrap();
    },
    deleteWorkspace: async (workspaceId, deleteAgentHome) => {
      await workbenchApi.deleteWorkspace(workspaceId, deleteAgentHome);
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

  const usagePercent = contextUsage?.available && contextUsage.max_tokens > 0
    ? Math.min(100, Math.max(0, (contextUsage.used_tokens / contextUsage.max_tokens) * 100))
    : 0;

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

      <header className="topbar">
        <div className="brand-lockup">
          <div className="brand-mark"><Layers3 size={19} /></div>
          <div>
            <strong>syncore</strong>
            <span>local agent operating canvas</span>
          </div>
        </div>
        <div className="topbar-center">
          <span className={cx('live-dot', connected && 'is-live')} />
          <span>{connected ? 'EVENT STREAM CONNECTED' : 'LOCAL RUNTIME READY'}</span>
          <span className="topbar-coordinate">127.0.0.1 / {bootstrap.runtime.toUpperCase()}</span>
        </div>
        <div className="topbar-actions">
          <div className="panel-toggles" role="group" aria-label="面板显示">
            <button
              type="button"
              className="icon-button small"
              onClick={toggleLeft}
              aria-pressed={!layout.leftCollapsed}
              aria-label={layout.leftCollapsed ? '展开左栏' : '收起左栏'}
              title={layout.leftCollapsed ? '展开左栏' : '收起左栏'}
            >
              {layout.leftCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
            </button>
            <button
              type="button"
              className="icon-button small"
              onClick={toggleRight}
              aria-pressed={!layout.rightCollapsed}
              aria-label={layout.rightCollapsed ? '展开右栏' : '收起右栏'}
              title={layout.rightCollapsed ? '展开右栏' : '收起右栏'}
            >
              {layout.rightCollapsed ? <PanelRightOpen size={16} /> : <PanelRightClose size={16} />}
            </button>
          </div>
          <div className="model-chip"><Cpu size={14} /><span>{modelLabel}</span></div>
          <button
            className="icon-button theme-toggle"
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            aria-label={theme === 'dark' ? '切换到明亮主题' : '切换到深色主题'}
          >
            <AnimatePresence mode="wait" initial={false}>
              <motion.span
                key={theme}
                initial={{rotate: -35, opacity: 0}}
                animate={{rotate: 0, opacity: 1}}
                exit={{rotate: 35, opacity: 0}}
              >
                {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
              </motion.span>
            </AnimatePresence>
          </button>
        </div>
      </header>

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
          conversations={bootstrap.conversations}
          profiles={bootstrap.profiles}
          activeConversationId={snapshot?.conversation.id ?? ''}
          currentWorkspaceId={bootstrap.current_workspace_id}
          currentModel={modelLabel}
          onOpenProviderSettings={() => setProviderSettingsOpen(true)}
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
            />
            {a2uiEnabled && snapshot.a2ui_messages.length > 0 && (
              <Suspense fallback={<div className="empty-note">正在加载受信界面渲染器…</div>}>
                <A2uiMessages
                  key={snapshot.conversation.id + ':' + activeView?.a2uiResetVersion}
                  conversationId={snapshot.conversation.id}
                  messages={snapshot.a2ui_messages}
                  resetKey={activeView?.a2uiResetVersion ?? 0}
                  onAction={action => void sendAction(action)}
                />
              </Suspense>
            )}
            {!a2uiEnabled && snapshot.a2ui_messages.length > 0 && (
              <p className="empty-note a2ui-disabled-note">当前 Workspace 已关闭 A2UI，历史界面不会渲染。</p>
            )}
          </section>
          <div className="composer-dock">
            {error && <div className="error-banner" role="alert">{error}<button onClick={clearError} aria-label="关闭错误"><X size={15} /></button></div>}
            <form className={cx('composer', busy && 'is-busy')} onSubmit={send}>
              <div className="composer-topline">
                <span><MessageSquare size={14} /> NEW OPERATION</span>
                <span>ENTER TO SEND / SHIFT + ENTER FOR NEW LINE</span>
              </div>
              <textarea
                id="composer-input"
                value={input}
                onChange={event => setInput(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey) {
                    event.preventDefault();
                    void send();
                  }
                }}
                placeholder="描述一个任务，或输入“展示运行指标表格”…"
                rows={3}
                disabled={!activeRun && sending}
              />
              <div className="composer-actions">
                <div className="composer-context">
                  <ModelPicker
                    providers={bootstrap.providers ?? []}
                    providerId={effectiveProviderId}
                    model={effectiveModel ?? ''}
                    thinking={effectiveThinking}
                    busy={sending || Boolean(activeRun)}
                    allowModelWithoutProvider={bootstrap.runtime === 'fake'}
                    onSelect={selectModel}
                    onThinking={selectThinking}
                    onOpenSettings={() => setProviderSettingsOpen(true)}
                  />
                  <span className="composer-isolation"><ShieldCheck size={14} />隔离 workspace · 本地执行</span>
                </div>
                {activeRun ? (
                  <button type="button" className="send-button stop-button" onClick={() => void cancel()}>
                    <CircleStop size={18} /><span>停止运行</span>
                  </button>
                ) : (
                  <button type="submit" className="send-button" disabled={!input.trim() || sending || !modelReady} title={modelReady ? undefined : '先选择模型'}>
                    {sending ? <LoaderCircle className="spin" size={18} /> : <ArrowUp size={18} />}
                    <span>发起运行</span>
                  </button>
                )}
              </div>
            </form>
          </div>
        </main>
        )}

        <aside className="inspector-panel" id="workbench-inspector">
          <div className="panel-kicker"><span>RUN INSPECTOR</span><Activity size={15} /></div>
          {!snapshot ? (
            <p className="empty-note">新建对话后，这里会显示运行状态、事件轨迹与产物。</p>
          ) : (
          <>
          <section className="run-visual">
            <div className={cx('run-orbit', activeRun && 'is-running')}>
              <div className="run-orbit-ring" />
              <div className="run-orbit-core"><Orbit size={30} /></div>
            </div>
            <div className="run-status-copy">
              <span>CURRENT STATE</span>
              <strong>{focusRun ? statusLabels[focusRun.status] : '等待首次运行'}</strong>
              <small>{focusRun ? 'RUN / ' + focusRun.id.slice(0, 12).toUpperCase() : 'NO ACTIVE PROCESS'}</small>
            </div>
          </section>

          <section className="inspector-section context-usage-section">
            <div className="section-heading">
              <span><Gauge size={14} aria-hidden="true" /> 上下文用量</span>
              <button
                type="button"
                className="section-icon-button"
                onClick={() => void refreshContextUsage()}
                aria-label="刷新上下文用量"
                title="刷新上下文用量"
                disabled={contextLoading}
              >
                <RefreshCw className={cx('section-icon', contextLoading && 'spin')} size={13} />
              </button>
            </div>
            {contextUsage?.available ? (
              <>
                <div className="usage-figure">
                  <strong>{formatTokens(contextUsage.used_tokens)}</strong>
                  <span>/ {formatTokens(contextUsage.max_tokens)} tokens</span>
                </div>
                <div
                  className="usage-meter"
                  role="progressbar"
                  aria-label="上下文窗口占用"
                  aria-valuemin={0}
                  aria-valuemax={contextUsage.max_tokens}
                  aria-valuenow={contextUsage.used_tokens}
                >
                  <span style={{width: usagePercent + '%'}} />
                </div>
                <dl className="usage-breakdown">
                  <div><dt>输入</dt><dd>{formatTokens(contextUsage.input_tokens)}</dd></div>
                  <div><dt>输出</dt><dd>{formatTokens(contextUsage.output_tokens)}</dd></div>
                  <div><dt>推理</dt><dd>{formatTokens(contextUsage.reasoning_tokens)}</dd></div>
                </dl>
                <p className="usage-source">source / {contextUsage.source}</p>
              </>
            ) : (
              <div className="usage-unknown" role="status">
                <strong>未知</strong>
                <span>{contextError || 'runtime 尚未返回可用的上下文用量，不能用 0% 代替。'}</span>
              </div>
            )}
          </section>

          {focusRun?.usage && (
            <section className="inspector-section run-usage-section">
              <div className="section-heading"><span>运行用量</span><span>{focusRun.usage.calls} calls</span></div>
              <dl className="usage-breakdown">
                <div><dt>输入</dt><dd>{formatTokens(focusRun.usage.input_tokens ?? 0)}</dd></div>
                <div><dt>输出</dt><dd>{formatTokens(focusRun.usage.output_tokens ?? 0)}</dd></div>
                <div><dt>缓存读</dt><dd>{formatTokens(focusRun.usage.cache_read_tokens ?? 0)}</dd></div>
              </dl>
              <p className="usage-source">total / {formatTokens(focusRun.usage.total_tokens ?? 0)} tokens</p>
            </section>
          )}

          <AnimatePresence>
            {approval && activeRun && (
              <motion.section
                className="approval-card"
                initial={{opacity: 0, scale: 0.96, y: 12}}
                animate={{opacity: 1, scale: 1, y: 0}}
                exit={{opacity: 0, scale: 0.96}}
              >
                <div className="approval-icon"><ShieldCheck size={20} /></div>
                <span className="eyebrow">HUMAN IN THE LOOP</span>
                <h3>{approval.title}</h3>
                <p>{approval.description}</p>
                <dl className="approval-meta">
                  <div><dt>动作</dt><dd>{approval.tool_name || approval.action}</dd></div>
                  <div><dt>风险</dt><dd className={'risk-' + riskLabel(approval)}>{riskLabel(approval)}</dd></div>
                  {approval.expires_at && <div><dt>过期</dt><dd>{approval.expires_at}</dd></div>}
                </dl>
                {riskReasons.length > 0 && (
                  <ul className="approval-risk-reasons">
                    {riskReasons.map(reason => <li key={reason}>{reason}</li>)}
                  </ul>
                )}
                {approval.paths && approval.paths.length > 0 && (
                  <div className="approval-block">
                    <span>路径</span>
                    <ul className="approval-paths">
                      {approval.paths.map(path => <li key={path}><code>{path}</code></li>)}
                    </ul>
                  </div>
                )}
                {approval.parameters && Object.keys(approval.parameters).length > 0 && (
                  <div className="approval-block">
                    <span>脱敏参数</span>
                    <pre className="approval-json">{JSON.stringify(approval.parameters, null, 2)}</pre>
                  </div>
                )}
                {approval.content_summary && (
                  <p className="approval-summary">正文摘要：{approval.content_summary.chars} 字符</p>
                )}
                {allowedApprovalDecisions.includes('respond') && (
                  <label className="approval-answer">
                    <span>回答</span>
                    <textarea
                      value={approvalAnswer}
                      onChange={event => setApprovalAnswer(event.target.value)}
                      placeholder="输入非空回答后提交"
                      maxLength={4000}
                      rows={3}
                      disabled={approvalSubmitting}
                    />
                  </label>
                )}
                <div className={'approval-actions decisions-' + allowedApprovalDecisions.length}>
                  {allowedApprovalDecisions.includes('approve') && (
                    <button type="button" className="approve" onClick={() => void decide('approve')} disabled={approvalSubmitting}>
                      <Check size={16} />{approvalSubmitting ? '提交中…' : approvalAction('approve')}
                    </button>
                  )}
                  {allowedApprovalDecisions.includes('reject') && (
                    <button type="button" className="reject" onClick={() => void decide('reject')} disabled={approvalSubmitting}>
                      <X size={16} />{approvalAction('reject')}
                    </button>
                  )}
                  {allowedApprovalDecisions.includes('respond') && (
                    <button
                      type="button"
                      className="approve"
                      onClick={() => void decide('respond')}
                      disabled={approvalSubmitting || !approvalAnswer.trim()}
                    >
                      <Check size={16} />{approvalSubmitting ? '提交中…' : approvalAction('respond')}
                    </button>
                  )}
                </div>
              </motion.section>
            )}
          </AnimatePresence>

          <section className="inspector-section">
            <div className="section-heading"><span>事件轨迹</span><span>{String(events.length).padStart(2, '0')}</span></div>
            <div className="event-timeline">
              {events.length === 0 && <p className="empty-note">发起运行后，事件将按序在这里出现。</p>}
              {events.slice(-7).reverse().map(event => (
                <div className="event-row" key={event.seq}>
                  <span className="event-seq">{String(event.seq).padStart(2, '0')}</span>
                  <span className="event-line" />
                  <div><strong>{event.type}</strong><small>operation / {event.operation_id.slice(0, 8)}</small></div>
                </div>
              ))}
            </div>
          </section>

          <section className="inspector-section workspace-a2ui-section">
            <div className="section-heading">
              <span><Braces size={14} aria-hidden="true" /> Workspace A2UI</span>
              <span>{a2uiEnabled ? 'ON' : 'OFF'}</span>
            </div>
            <div className="workspace-a2ui-row">
              <div>
                <strong>受信界面渲染</strong>
                <small>关闭后不加载 renderer，也不发送 A2UI action。</small>
              </div>
              <button
                type="button"
                role="switch"
                className={cx('workspace-a2ui-switch', a2uiEnabled && 'is-on')}
                aria-label="启用 A2UI 界面"
                aria-checked={a2uiEnabled}
                onClick={() => void toggleWorkspaceA2UI()}
                disabled={workspaceSaving || !currentWorkspace}
              >
                <span />
              </button>
            </div>
          </section>

          <section className="inspector-section artifact-section">
            <div className="section-heading"><span>本地产物</span><FileText size={15} /></div>
            {snapshot.artifacts.length === 0 && <p className="empty-note">经过审批生成的文件会出现在这里。</p>}
            {snapshot.artifacts.map(artifact => (
              <button
                type="button"
                className="artifact-card"
                key={artifact.id}
                onClick={() => void downloadArtifact(artifact)}
                disabled={artifactDownloadId === artifact.id}
                title={'下载 ' + artifact.name}
              >
                <FileText size={17} />
                <div>
                  <strong>{artifact.name}</strong>
                  <small>{artifact.root_kind ?? 'unknown'} · {artifact.relative_path}</small>
                  <small>{artifact.size} bytes · {artifact.content_type}{artifact.content_hash ? ' · ' + artifact.content_hash.slice(0, 12) : ''}</small>
                </div>
                <Download size={15} />
              </button>
            ))}
          </section>

          <div className="inspector-foot">
            <Clock3 size={14} /><span>快照恢复已启用</span><CheckCircle2 size={14} />
          </div>
          </>
          )}
        </aside>
      </div>

      <ProviderSettings
        open={providerSettingsOpen}
        onClose={() => setProviderSettingsOpen(false)}
        onChanged={reloadBootstrap}
      />
    </div>
  );
}