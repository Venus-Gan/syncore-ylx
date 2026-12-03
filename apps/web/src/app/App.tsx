import {
  Activity,
  ArrowUp,
  ArrowUpRight,
  Braces,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleStop,
  Clock3,
  Cpu,
  Download,
  FileText,
  FolderKanban,
  Layers3,
  LoaderCircle,
  Menu,
  MessageSquare,
  Moon,
  Orbit,
  Plus,
  ShieldCheck,
  Sun,
  X,
  Zap,
} from 'lucide-react';
import {AnimatePresence, motion, useReducedMotion} from 'motion/react';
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
import type {
  ApprovalPayload,
  Bootstrap,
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

function time(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'}).format(new Date(value));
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
  const [input, setInput] = useState('');
  const [approval, setApproval] = useState<ApprovalPayload | null>(null);
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const [connected, setConnected] = useState(false);
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const subscription = useRef<AbortController | null>(null);
  const snapshotRef = useRef<Snapshot | null>(null);
  const reduceMotion = useReducedMotion();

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
              void refreshSnapshot();
            }
          },
          controller.signal,
        );
        setConnected(false);
      } catch (cause) {
        if (controller.signal.aborted) break;
        setError(cause instanceof Error ? cause.message : '事件连接中断');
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

  const activeRun = useMemo(
    () => snapshot?.runs.find(run => run.id === snapshot.active_run_id && !terminalStatuses.includes(run.status)) ?? null,
    [snapshot],
  );
  const focusRun = activeRun ?? snapshot?.runs[0] ?? null;
  const busy = sending || Boolean(activeRun);

  const selectConversation = async (conversationId: string) => {
    if (conversationId === snapshot?.conversation.id) return;
    subscription.current?.abort();
    setError('');
    setEvents([]);
    setApproval(null);
    setNavigationOpen(false);
    const fresh = await workbenchApi.snapshot(conversationId);
    setSnapshot(fresh);
    setDraft(fresh.draft);
    setApproval(fresh.approval ?? null);
    if (fresh.active_run_id) void followRun(fresh.active_run_id, fresh.last_seq);
  };

  const send = async (event?: FormEvent) => {
    event?.preventDefault();
    const message = input.trim();
    if (!message || !snapshot || busy) return;
    setSending(true);
    setError('');
    setEvents([]);
    setApproval(null);
    setDraft('');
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

  const createConversation = async () => {
    const conversation = await workbenchApi.createConversation('未命名探索');
    setBootstrap(previous => previous ? {...previous, conversations: [conversation, ...previous.conversations]} : previous);
    await selectConversation(conversation.id);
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

  if (!bootstrap || !snapshot) {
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
          <button className="icon-button mobile-only" onClick={() => setNavigationOpen(!navigationOpen)} aria-label="打开会话导航">
            <Menu size={19} />
          </button>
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
          <div className="model-chip"><Cpu size={14} /><span>{bootstrap.model}</span></div>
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
          <button className="icon-button mobile-only" onClick={() => setInspectorOpen(!inspectorOpen)} aria-label="打开运行检查器">
            <Activity size={18} />
          </button>
        </div>
      </header>

      <div className="workbench-grid">
        <aside className={cx('navigation-panel', navigationOpen && 'is-open')}>
          <div className="panel-kicker"><span>AGENT / 001</span><ShieldCheck size={15} /></div>
          <section className="profile-block">
            <div className="profile-monogram">SY</div>
            <div>
              <h2>{snapshot.profile.name}</h2>
              <p>单本地用户 · 隔离工作区</p>
            </div>
          </section>
          <div className="section-heading">
            <span>会话索引</span>
            <button className="icon-button small" onClick={createConversation} aria-label="新建会话"><Plus size={16} /></button>
          </div>
          <nav className="conversation-list" aria-label="会话列表">
            {bootstrap.conversations.map((conversation, index) => (
              <button
                key={conversation.id}
                className={cx('conversation-item', conversation.id === snapshot.conversation.id && 'is-active')}
                onClick={() => void selectConversation(conversation.id)}
              >
                <span className="conversation-index">{String(index + 1).padStart(2, '0')}</span>
                <span className="conversation-copy">
                  <strong>{conversation.title}</strong>
                  <small>{time(conversation.updated_at)}</small>
                </span>
                <ChevronRight size={15} />
              </button>
            ))}
          </nav>
          <div className="navigation-foot">
            <FolderKanban size={17} />
            <p>应用读模型与 runtime 私有状态分离，数据仅保存在本机。</p>
          </div>
        </aside>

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
            <AnimatePresence initial={false}>
              {snapshot.messages.map(message => (
                <motion.article
                  layout={!reduceMotion}
                  key={message.id}
                  className={cx('message', 'message-' + message.role)}
                  initial={{opacity: 0, y: 16, scale: 0.99}}
                  animate={{opacity: 1, y: 0, scale: 1}}
                  transition={{type: 'spring', stiffness: 180, damping: 24}}
                >
                  <div className="message-meta">
                    <span>{message.role === 'user' ? 'YOU' : 'SYNCORE'}</span>
                    <time>{time(message.created_at)}</time>
                  </div>
                  <p>{message.content}</p>
                </motion.article>
              ))}
            </AnimatePresence>
            {draft && (
              <motion.article className="message message-assistant is-streaming" initial={{opacity: 0}} animate={{opacity: 1}}>
                <div className="message-meta"><span>SYNCORE / STREAMING</span><span className="streaming-cursor" /></div>
                <p>{draft}</p>
              </motion.article>
            )}
            <Suspense fallback={<div className="empty-note">正在加载受信界面渲染器…</div>}>
              <A2uiMessages
                conversationId={snapshot.conversation.id}
                messages={snapshot.a2ui_messages}
                onAction={action => void sendAction(action)}
              />
            </Suspense>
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
                <div className="composer-context"><ShieldCheck size={14} /><span>隔离 workspace · 本地执行</span></div>
                {activeRun ? (
                  <button type="button" className="send-button stop-button" onClick={() => void cancel()}>
                    <CircleStop size={18} /><span>停止运行</span>
                  </button>
                ) : (
                  <button type="submit" className="send-button" disabled={!input.trim() || sending}>
                    {sending ? <LoaderCircle className="spin" size={18} /> : <ArrowUp size={18} />}
                    <span>发起运行</span>
                  </button>
                )}
              </div>
            </form>
          </div>
        </main>

        <aside className={cx('inspector-panel', inspectorOpen && 'is-open')}>
          <div className="panel-kicker"><span>RUN INSPECTOR</span><Activity size={15} /></div>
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
        </aside>
      </div>
    </div>
  );
}
