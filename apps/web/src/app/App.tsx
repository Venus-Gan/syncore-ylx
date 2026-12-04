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
import {newOperationId, streamRun, workbenchApi} from '../api/client';
import {Sidebar, type SidebarActions} from './Sidebar';
import {ResizeHandle} from '../components/ResizeHandle';
import {ConversationStream} from '../features/conversation/ConversationStream';
import {PANEL_LIMITS, usePanelLayout} from './usePanelLayout';
import {ModelPicker} from '../features/provider/ModelPicker';
import {ProviderSettings} from '../features/provider/ProviderSettings';
import type {
  ApprovalPayload,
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
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [draft, setDraft] = useState('');
  const [reasoning, setReasoning] = useState('');
  const [input, setInput] = useState('');
  const [approval, setApproval] = useState<ApprovalPayload | null>(null);
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const [connected, setConnected] = useState(false);
  const [providerSettingsOpen, setProviderSettingsOpen] = useState(false);
  const [contextUsage, setContextUsage] = useState<ContextUsage | null>(null);
  const [contextError, setContextError] = useState('');
  const [contextLoading, setContextLoading] = useState(false);
  const subscription = useRef<AbortController | null>(null);
  const snapshotRef = useRef<Snapshot | null>(null);
  const contextRequest = useRef(0);
  const {layout, setLeft, setRight, resetLeft, resetRight, toggleLeft, toggleRight, keyboardStep} = usePanelLayout();

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('syncore-theme', theme);
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#090b10' : '#eeefe9');
  }, [theme]);

  useEffect(() => {
    snapshotRef.current = snapshot;
  }, [snapshot]);

  const refreshSnapshot = async (conversationId?: string) => {
    const id = conversationId ?? snapshotRef.current?.conversation.id;
    if (!id) return;
    const fresh = await workbenchApi.snapshot(id);
    setSnapshot(fresh);
    setDraft(fresh.draft);
    setApproval(fresh.approval ?? null);
    return fresh;
  };

  /** 上下文用量按会话读取；用请求序号丢弃切换会话后迟到的响应。 */
  const refreshContextUsage = async (conversationId?: string) => {
    const id = conversationId ?? snapshotRef.current?.conversation.id;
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

  const followRun = async (runId: string, after = 0) => {
    subscription.current?.abort();
    const controller = new AbortController();
    subscription.current = controller;
    let cursor = after;
    let terminal = false;
    setConnected(false);
    while (!controller.signal.aborted && !terminal) {
      try {
        setConnected(true);
        await streamRun(
          runId,
          cursor,
          event => {
            if (event.seq <= cursor) return;
            cursor = event.seq;
            setEvents(previous => [...previous.filter(item => item.seq !== event.seq), event]);
            if (event.type === 'message.delta') {
              setDraft(previous => previous + String(event.payload.text ?? ''));
            }
            if (event.type === 'message.reasoning') {
              setReasoning(previous => previous + String(event.payload.text ?? ''));
            }
            if (event.type === 'approval.required') {
              setApproval(event.payload as unknown as ApprovalPayload);
              setSnapshot(previous => previous ? {
                ...previous,
                runs: previous.runs.map(run => run.id === runId ? {...run, status: 'waiting_for_approval'} : run),
              } : previous);
            }
            if (event.type === 'run.failed' || event.type === 'run.completed' || event.type === 'run.cancelled') {
              terminal = true;
              setApproval(null);
              setConnected(false);
              void refreshSnapshot().then(fresh => {
                if (fresh && (fresh.messages.length > 0 || fresh.a2ui_messages.length > 0)) {
                  void refreshContextUsage(fresh.conversation.id);
                }
              });
            }
          },
          controller.signal,
        );
        setConnected(false);
      } catch (cause) {
        if (controller.signal.aborted) break;
        setConnected(false);
        const message = cause instanceof Error && cause.name !== 'TypeError' ? cause.message : '事件连接中断，正在从快照恢复';
        setError(message);
      }
      if (controller.signal.aborted || terminal) break;
      try {
        const fresh = await refreshSnapshot();
        if (!fresh?.active_run_id) break;
        cursor = fresh.last_seq;
        await new Promise(resolve => setTimeout(resolve, 700));
      } catch {
        await new Promise(resolve => setTimeout(resolve, 1200));
      }
    }
  };

  useEffect(() => {
    let alive = true;
    workbenchApi.bootstrap()
      .then(data => {
        if (!alive) return;
        setBootstrap(data);
        setSnapshot(data.snapshot);
        setDraft(data.snapshot.draft);
        setApproval(data.snapshot.approval ?? null);
        if (data.snapshot.messages.length > 0 || data.snapshot.a2ui_messages.length > 0) {
          void refreshContextUsage(data.snapshot.conversation.id);
        }
        if (data.snapshot.active_run_id) {
          void followRun(data.snapshot.active_run_id, data.snapshot.last_seq);
        }
      })
      .catch(cause => setError(cause instanceof Error ? cause.message : '无法连接本地后端'));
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
    provider => provider.id === effectiveProviderId && provider.enabled && provider.has_credential,
  ) ?? null;
  const selectedModel = selectedProvider?.models?.find(model => model.id === effectiveModel) ?? null;
  const modelReady = Boolean(selectedModel) || bootstrap?.runtime === 'fake';
  const modelLabel = selectedModel?.display_name
    ?? (bootstrap?.runtime === 'fake' ? bootstrap.model : '未选择模型');

  const activeRun = useMemo(
    () => snapshot?.runs.find(run => run.id === snapshot.active_run_id && !terminalStatuses.includes(run.status)) ?? null,
    [snapshot],
  );
  const focusRun = activeRun ?? snapshot?.runs[0] ?? null;
  const busy = sending || Boolean(activeRun);

  const applyConversation = (conversation: Conversation) => {
    setSnapshot(previous =>
      previous && previous.conversation.id === conversation.id
        ? {...previous, conversation}
        : previous,
    );
  };

  /** 管理操作成功后统一重拉 bootstrap；当前工作区没有会话时 snapshot 置空，主区显示空态。 */
  const reloadBootstrap = async () => {
    const data = await workbenchApi.bootstrap();
    subscription.current?.abort();
    setBootstrap(data);
    setError('');
    setEvents([]);
    setApproval(null);
    setDraft('');
    setReasoning('');
    setContextUsage(null);
    setContextError('');
    if (data.snapshot.conversation.workspace_id !== data.current_workspace_id) {
      setSnapshot(null);
      return;
    }
    setSnapshot(data.snapshot);
    setDraft(data.snapshot.draft);
    setApproval(data.snapshot.approval ?? null);
    if (data.snapshot.messages.length > 0 || data.snapshot.a2ui_messages.length > 0) {
      void refreshContextUsage(data.snapshot.conversation.id);
    }
    if (data.snapshot.active_run_id) void followRun(data.snapshot.active_run_id, data.snapshot.last_seq);
  };

  const selectConversation = async (conversationId: string) => {
    const previous = snapshotRef.current;
    if (conversationId === previous?.conversation.id) return;
    subscription.current?.abort();
    setError('');
    setEvents([]);
    setApproval(null);
    contextRequest.current += 1;
    setContextUsage(null);
    setContextError('');
    setContextLoading(false);
    try {
      const fresh = await workbenchApi.snapshot(conversationId);
      setSnapshot(fresh);
      setDraft(fresh.draft);
      setApproval(fresh.approval ?? null);
      if (fresh.messages.length > 0 || fresh.a2ui_messages.length > 0) {
        void refreshContextUsage(fresh.conversation.id);
      }
      if (fresh.active_run_id) void followRun(fresh.active_run_id, fresh.last_seq);
    } catch (cause) {
      // 切换失败时保持当前会话，避免主对话区被清空。
      if (previous) {
        setSnapshot(previous);
        setDraft(previous.draft);
        setApproval(previous.approval ?? null);
      }
      setError(cause instanceof Error ? cause.message : '无法加载会话');
    }
  };

  const send = async (event?: FormEvent) => {
    event?.preventDefault();
    const message = input.trim();
    if (!message || !snapshot || busy) return;
    if (!modelReady) {
      setError('请先在输入区选择模型');
      return;
    }
    setSending(true);
    setError('');
    setEvents([]);
    setApproval(null);
    setDraft('');
    setReasoning('');
    try {
      const result = await workbenchApi.createRun(
        snapshot.conversation.id,
        message,
        newOperationId(),
      );
      setInput('');
      setSnapshot(previous => previous ? {...previous, active_run_id: result.run.id, runs: [result.run, ...previous.runs]} : previous);
      const fresh = await refreshSnapshot(snapshot.conversation.id);
      setConnected(true);
      void followRun(result.run.id, fresh?.last_seq ?? 0);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Run 创建失败');
    } finally {
      setSending(false);
    }
  };

  const sendAction = async (action: unknown) => {
    if (!snapshot || busy) {
      setError('当前 Run 结束后才能发起新的界面操作');
      return;
    }
    setSending(true);
    setError('');
    setEvents([]);
    try {
      const result = await workbenchApi.action(snapshot.conversation.id, action, newOperationId());
      const fresh = await refreshSnapshot(snapshot.conversation.id);
      void followRun(result.run.id, fresh?.last_seq ?? 0);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '界面操作失败');
    } finally {
      setSending(false);
    }
  };

  /** 模型与思考模式保存到当前会话，并就地同步 snapshot，避免整页 bootstrap 与串会话。 */
  const selectModel = async (providerId: string, model: string) => {
    if (!snapshot) return;
    const conversationId = snapshot.conversation.id;
    setError('');
    try {
      const updated = await workbenchApi.updateConversationModel(conversationId, {
        provider_id: providerId,
        model,
        thinking: effectiveThinking,
      });
      applyConversation(updated);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '模型切换失败');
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
    setError('');
    try {
      const updated = await workbenchApi.updateConversationModel(conversationId, {
        provider_id: effectiveProviderId,
        model: effectiveModel,
        thinking,
      });
      applyConversation(updated);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '思考模式切换失败');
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
    await workbenchApi.cancel(activeRun.id);
  };

  const decide = async (decision: 'approve' | 'reject') => {
    if (!activeRun) return;
    setApproval(null);
    await workbenchApi.approve(activeRun.id, decision);
    setSnapshot(previous => previous ? {
      ...previous,
      runs: previous.runs.map(run => run.id === activeRun.id ? {...run, status: 'running'} : run),
    } : previous);
  };

  const suggestion = (text: string) => {
    setInput(text);
    document.getElementById('composer-input')?.focus();
  };

  const stageStyle = {
    '--pointer-x': '72%',
    '--pointer-y': '18%',
  } as CSSProperties;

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
          fallbackModel={bootstrap.model}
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
            {snapshot.a2ui_messages.length > 0 && (
              <Suspense fallback={<div className="empty-note">正在加载受信界面渲染器…</div>}>
                <A2uiMessages
                  conversationId={snapshot.conversation.id}
                  messages={snapshot.a2ui_messages}
                  onAction={action => void sendAction(action)}
                />
              </Suspense>
            )}
          </section>
          <div className="composer-dock">
            {error && <div className="error-banner" role="alert">{error}<button onClick={() => setError('')} aria-label="关闭错误"><X size={15} /></button></div>}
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
                <code>{approval.action}</code>
                <div className="approval-actions">
                  <button className="approve" onClick={() => void decide('approve')}><Check size={16} />批准继续</button>
                  <button className="reject" onClick={() => void decide('reject')}><X size={16} />拒绝</button>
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

          <section className="inspector-section artifact-section">
            <div className="section-heading"><span>本地产物</span><FileText size={15} /></div>
            {snapshot.artifacts.length === 0 && <p className="empty-note">经过审批生成的文件会出现在这里。</p>}
            {snapshot.artifacts.map(artifact => (
              <a className="artifact-card" key={artifact.id} href={'/api/workbench/artifacts/' + artifact.id} download>
                <FileText size={17} />
                <div><strong>{artifact.name}</strong><small>{artifact.size} bytes · {artifact.content_type}</small></div>
                <Download size={15} />
              </a>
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