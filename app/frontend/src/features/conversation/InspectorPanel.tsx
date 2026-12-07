import {
  Activity,
  Braces,
  CheckCircle2,
  Clock3,
  Download,
  FileText,
  FolderTree,
  Gauge,
  ListChecks,
  Orbit,
  Package,
  RefreshCw,
} from 'lucide-react';
import {useMemo, useRef, useState} from 'react';
import type {
  ApprovalPayload,
  Artifact,
  ContextUsage,
  Run,
  RunEvent,
  RunStatus,
  Snapshot,
} from '../../api/types';

export type InspectorTab = 'artifacts' | 'files' | 'run' | 'plan';

interface InspectorPanelProps {
  id: string;
  snapshot: Snapshot | null;
  activeRun: Run | null;
  focusRun: Run | null;
  events: readonly RunEvent[];
  approval: ApprovalPayload | null;
  contextUsage: ContextUsage | null;
  contextError: string;
  contextLoading: boolean;
  onRefreshContext: () => void;
  a2uiEnabled: boolean;
  a2uiSaving: boolean;
  canToggleA2ui: boolean;
  onToggleA2ui: () => void;
  artifactDownloadId: string | null;
  onDownloadArtifact: (artifact: Artifact) => void;
}

interface FileEntry {
  key: string;
  path: string;
  source: '产物' | '待审批';
  detail: string;
}

const cx = (...values: Array<string | false | null | undefined>) => values.filter(Boolean).join(' ');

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

const tabOrder: InspectorTab[] = ['artifacts', 'files', 'run', 'plan'];
const tabLabels: Record<InspectorTab, string> = {
  artifacts: '产物',
  files: '文件',
  run: '运行',
  plan: '计划',
};

function formatTokens(value: number) {
  if (!Number.isFinite(value) || value <= 0) return '0';
  if (value >= 1_000_000) return (value / 1_000_000).toFixed(1).replace('.0', '') + 'M';
  if (value >= 1000) return (value / 1000).toFixed(1).replace('.0', '') + 'K';
  return String(Math.round(value));
}

/** 文件页签只汇总快照里真实存在的路径：产物相对路径 + 当前审批涉及的路径。 */
function collectFiles(artifacts: readonly Artifact[], approval: ApprovalPayload | null): FileEntry[] {
  const entries: FileEntry[] = artifacts.map(artifact => ({
    key: 'artifact-' + artifact.id,
    path: artifact.relative_path,
    source: '产物' as const,
    detail: (artifact.root_kind ?? 'unknown') + ' · ' + artifact.size + ' bytes · ' + artifact.content_type,
  }));
  for (const path of approval?.paths ?? []) {
    entries.push({key: 'approval-' + path, path, source: '待审批', detail: '当前审批涉及的路径'});
  }
  return entries;
}

export function InspectorPanel({
  id,
  snapshot,
  activeRun,
  focusRun,
  events,
  approval,
  contextUsage,
  contextError,
  contextLoading,
  onRefreshContext,
  a2uiEnabled,
  a2uiSaving,
  canToggleA2ui,
  onToggleA2ui,
  artifactDownloadId,
  onDownloadArtifact,
}: InspectorPanelProps) {
  const [tab, setTab] = useState<InspectorTab>('run');
  const tabRefs = useRef<Record<InspectorTab, HTMLButtonElement | null>>({
    artifacts: null,
    files: null,
    run: null,
    plan: null,
  });
  const files = useMemo(() => collectFiles(snapshot?.artifacts ?? [], approval), [snapshot?.artifacts, approval]);
  const usagePercent = contextUsage?.available && contextUsage.max_tokens > 0
    ? Math.min(100, Math.round((contextUsage.used_tokens / contextUsage.max_tokens) * 100))
    : 0;
  const counts: Partial<Record<InspectorTab, number>> = {
    artifacts: snapshot?.artifacts.length ?? 0,
    files: files.length,
    run: events.length,
  };
  const icons: Record<InspectorTab, typeof Package> = {
    artifacts: Package,
    files: FolderTree,
    run: Activity,
    plan: ListChecks,
  };

  /** 左右方向键在页签间移动并立即切换，Home / End 跳到首尾。 */
  const onTabKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const index = tabOrder.indexOf(tab);
    let next = index;
    if (event.key === 'ArrowRight') next = (index + 1) % tabOrder.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabOrder.length) % tabOrder.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabOrder.length - 1;
    else return;
    event.preventDefault();
    const target = tabOrder[next];
    setTab(target);
    tabRefs.current[target]?.focus();
  };

  return (
    <aside className="inspector-panel" id={id}>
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

          <div className="inspector-tabs" role="tablist" aria-label="检查器页签" onKeyDown={onTabKeyDown}>
            {tabOrder.map(item => {
              const Icon = icons[item];
              const count = counts[item];
              return (
                <button
                  key={item}
                  ref={element => { tabRefs.current[item] = element; }}
                  type="button"
                  role="tab"
                  id={'inspector-tab-' + item}
                  aria-controls={'inspector-panel-' + item}
                  aria-selected={tab === item}
                  tabIndex={tab === item ? 0 : -1}
                  className={cx('inspector-tab', tab === item && 'is-active')}
                  onClick={() => setTab(item)}
                >
                  <Icon size={14} aria-hidden="true" />
                  <span>{tabLabels[item]}</span>
                  {count != null && <span className="inspector-tab-count">{count}</span>}
                </button>
              );
            })}
          </div>

          <div
            className="inspector-tabpanel"
            role="tabpanel"
            id={'inspector-panel-' + tab}
            aria-labelledby={'inspector-tab-' + tab}
          >
            {tab === 'artifacts' && (
              <section className="inspector-section artifact-section">
                <div className="section-heading"><span>本地产物</span><FileText size={15} /></div>
                {snapshot.artifacts.length === 0 && <p className="empty-note">经过审批生成的文件会出现在这里。</p>}
                {snapshot.artifacts.map(artifact => (
                  <button
                    type="button"
                    className="artifact-card"
                    key={artifact.id}
                    onClick={() => onDownloadArtifact(artifact)}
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
            )}

            {tab === 'files' && (
              <section className="inspector-section file-section">
                <div className="section-heading"><span>涉及文件</span><FolderTree size={15} /></div>
                {files.length === 0 ? (
                  <p className="empty-note">这次运行还没有涉及任何文件路径。</p>
                ) : (
                  <ul className="file-list">
                    {files.map(entry => (
                      <li className="file-row" key={entry.key}>
                        <code className="file-path">{entry.path}</code>
                        <span className="file-source">{entry.source}</span>
                        <small>{entry.detail}</small>
                      </li>
                    ))}
                  </ul>
                )}
                <p className="file-note">只列出快照中的产物路径与当前审批涉及的路径，不显示未核实的改动行数。</p>
              </section>
            )}

            {tab === 'run' && (
              <>
                <section className="inspector-section context-usage-section">
                  <div className="section-heading">
                    <span><Gauge size={14} aria-hidden="true" /> 上下文用量</span>
                    <button
                      type="button"
                      className="section-icon-button"
                      onClick={onRefreshContext}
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
                      onClick={onToggleA2ui}
                      disabled={a2uiSaving || !canToggleA2ui}
                    >
                      <span />
                    </button>
                  </div>
                </section>
              </>
            )}

            {tab === 'plan' && (
              <section className="inspector-section plan-section">
                <div className="section-heading"><span>计划</span><ListChecks size={15} /></div>
                <p className="empty-note">
                  后端快照里没有计划数据，这里保持空态；计划字段接入后再列出步骤与状态。
                </p>
              </section>
            )}
          </div>

          <div className="inspector-foot">
            <Clock3 size={14} /><span>快照恢复已启用</span><CheckCircle2 size={14} />
          </div>
        </>
      )}
    </aside>
  );
}
