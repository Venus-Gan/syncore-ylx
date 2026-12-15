import {Check, ChevronDown, Circle, LoaderCircle, TriangleAlert} from 'lucide-react';
import type {ApprovalPayload, Run, RunAttempt, RunEvent, RunInvocation, RunTrace as HistoricalTrace, RunTraceStep} from '../../api/types';

interface RunTraceProps {
  run: Run | null;
  events: readonly RunEvent[];
  reasoning: string;
  draft: string;
  approval: ApprovalPayload | null;
  historical?: HistoricalTrace | null;
  onOpenSettings?: () => void;
  onDownloadArtifact?: (artifactId: string) => void;
}

type MutableTraceStep = {-readonly [K in keyof RunTraceStep]: RunTraceStep[K]};

const terminalStatuses = new Set(['succeeded', 'failed', 'cancelled', 'interrupted']);

const statusCopy: Record<string, string> = {
  pending: '排队中',
  running: '执行中',
  waiting_for_approval: '等待确认',
  cancelling: '正在取消',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
};

function currentAttempt(attempts: readonly RunAttempt[], activeAttemptId?: string | null): RunAttempt | undefined {
  const active = attempts.find(attempt => attempt.id === activeAttemptId);
  return active ?? attempts[attempts.length - 1];
}

function compositionLabel(composition: Run['composition'], attempt: RunAttempt | undefined): string {
  if (!composition) return '';
  const participants = (composition.participant_workspace_expert_ids ?? []).length;
  const primary = composition.primary_kind === 'workspace_expert'
    ? 'WorkspaceExpert ' + composition.primary_id
    : composition.primary_kind === 'expert'
      ? 'Expert ' + composition.primary_id
      : 'Workspace 主 Agent';
  const hash = attempt?.snapshot?.composition?.hash ?? composition.hash;
  return '请求组合 · ' + primary + ' · ' + participants + ' 位参与者 · ' + hash.slice(0, 8);
}

function attemptLabel(attempt: RunAttempt | undefined): string {
  return attempt ? '第 ' + attempt.attempt_no + ' 次执行' : '';
}

function executorLabel(attempt: RunAttempt | undefined): string {
  const snapshot = attempt?.snapshot;
  if (!snapshot) return '';
  if (snapshot.scope_kind === 'workspace_expert') {
    return 'WorkspaceExpert ' + snapshot.scope_id + ' · ' + snapshot.model;
  }
  if (snapshot.scope_kind === 'expert') return 'Expert ' + snapshot.scope_id + ' · ' + snapshot.model;
  return 'Workspace 主 Agent · ' + snapshot.model;
}

function durationLabel(start: string, end?: string | null): string {
  const started = Date.parse(start);
  const finished = end ? Date.parse(end) : Date.now();
  if (Number.isNaN(started) || Number.isNaN(finished)) return '';
  const seconds = Math.max(0, (finished - started) / 1000);
  if (seconds < 60) return seconds.toFixed(1) + 's';
  const minutes = Math.floor(seconds / 60);
  return minutes + 'm ' + String(Math.floor(seconds % 60)).padStart(2, '0') + 's';
}

function payloadText(event: RunEvent, key: string): string {
  const value = event.payload[key];
  return typeof value === 'string' ? value : '';
}

function liveSteps(events: readonly RunEvent[], reasoning: string): RunTraceStep[] {
  const steps: MutableTraceStep[] = [];
  const tools = new Map<string, MutableTraceStep>();
  for (const event of events) {
    if (event.type === 'tool.started' || event.type === 'tool.completed' || event.type === 'tool.failed') {
      const id = payloadText(event, 'tool_call_id') || 'seq:' + event.seq;
      let step = tools.get(id);
      if (!step) {
        step = {
          id,
          seq: event.seq,
          kind: 'tool',
          title: payloadText(event, 'name') || '工具调用',
          status: 'running',
          started_at: new Date().toISOString(),
          duration_ms: 0,
        };
        tools.set(id, step);
        steps.push(step);
      }
      if (event.type === 'tool.completed') {
        step.status = 'done';
        step.duration_ms = typeof event.payload.duration_ms === 'number' ? event.payload.duration_ms : 0;
      } else if (event.type === 'tool.failed') {
        step.status = 'failed';
        step.duration_ms = typeof event.payload.duration_ms === 'number' ? event.payload.duration_ms : 0;
        step.detail = payloadText(event, 'error_code') || null;
      }
    } else if (event.type === 'approval.required') {
      steps.push({
        id: 'approval:' + event.seq,
        seq: event.seq,
        kind: 'approval',
        title: payloadText(event, 'title') || '等待确认',
        status: 'waiting',
        started_at: new Date().toISOString(),
        detail: payloadText(event, 'kind') || null,
      });
    } else if (event.type === 'artifact.available') {
      steps.push({
        id: 'artifact:' + event.seq,
        seq: event.seq,
        kind: 'artifact',
        title: payloadText(event, 'name') || '产物已生成',
        status: 'done',
        started_at: new Date().toISOString(),
        detail: payloadText(event, 'relative_path') || null,
      });
    }
  }
  if (reasoning.trim()) {
    steps.push({
      id: 'reasoning:live',
      seq: Number.MAX_SAFE_INTEGER,
      kind: 'tool',
      title: '思考',
      status: 'running',
      started_at: new Date().toISOString(),
      detail: reasoning.trim().slice(0, 180),
    });
  }
  return steps;
}

function stepIcon(status: RunTraceStep['status']) {
  if (status === 'running') return <LoaderCircle className="spin" size={13} aria-hidden="true" />;
  if (status === 'waiting') return <Circle size={10} aria-hidden="true" />;
  if (status === 'failed') return <TriangleAlert size={13} aria-hidden="true" />;
  return <Check size={13} aria-hidden="true" />;
}

function invocationIcon(status: RunInvocation['status']) {
  if (status === 'running' || status === 'pending') {
    return <LoaderCircle className="spin" size={13} aria-hidden="true" />;
  }
  if (status === 'failed' || status === 'interrupted' || status === 'timed_out') {
    return <TriangleAlert size={13} aria-hidden="true" />;
  }
  if (status === 'cancelled') return <Circle size={10} aria-hidden="true" />;
  return <Check size={13} aria-hidden="true" />;
}

function invocationRows(invocations: readonly RunInvocation[]): {invocation: RunInvocation; depth: number}[] {
  const byId = new Map(invocations.map(invocation => [invocation.id, invocation]));
  const children = new Map<string, RunInvocation[]>();
  const roots: RunInvocation[] = [];
  for (const invocation of invocations) {
    const parent = invocation.parent_invocation_id;
    if (parent && parent !== invocation.id && byId.has(parent)) {
      const siblings = children.get(parent) ?? [];
      siblings.push(invocation);
      children.set(parent, siblings);
    } else {
      roots.push(invocation);
    }
  }
  const rows: {invocation: RunInvocation; depth: number}[] = [];
  const visited = new Set<string>();
  const visit = (invocation: RunInvocation, depth: number) => {
    if (visited.has(invocation.id)) return;
    visited.add(invocation.id);
    rows.push({invocation, depth});
    for (const child of children.get(invocation.id) ?? []) visit(child, depth + 1);
  };
  for (const root of roots) visit(root, 0);
  for (const invocation of invocations) visit(invocation, 0);
  return rows;
}

/** 运行中状态贴底；终态/开始答复后汇总到顶部，过程默认折叠。 */
const reasonLabels: Record<string, string> = {
  non_test_command: '非测试命令',
  test_failed: '测试失败',
  test_unknown: '结果未知',
  test_timed_out: '测试超时',
  test_cancelled: '测试取消',
  test_output_limit: '输出超限',
  change_set_missing: '缺少 ChangeSet',
  change_set_incomplete: 'ChangeSet 不完整',
  history_incomplete: '历史证据不完整',
  no_test_evidence: '没有测试证据',
};

const limitationLabels: Record<string, string> = {
  non_git_workspace: '非 Git 工作区',
  ignored_shell_writes: '忽略文件写入未归因',
  submodule_unattributed: '子模块未归因',
  baseline_lost: '基线丢失',
  finalize_failed: '收尾失败',
  patch_oversized: 'patch 超限',
};

function ReportList({items, empty}: {items: readonly string[]; empty: string}) {
  return (
    <ul className="run-trace-report-list">
      {items.map((item, index) => <li key={String(index) + ':' + item}>{item}</li>)}
      {!items.length && <li className="is-empty">{empty}</li>}
    </ul>
  );
}

export function RunTrace({run, events, reasoning, draft, approval, historical, onOpenSettings, onDownloadArtifact}: RunTraceProps) {
  if (!run) return null;
  const terminal = terminalStatuses.has(run.status);
  const answering = !terminal && Boolean(draft.trim());
  const steps: RunTraceStep[] = historical?.steps ? [...historical.steps] : liveSteps(events, reasoning);
  const invocations = historical?.invocations ?? [];
  const attempt = currentAttempt(run.attempts ?? [], run.active_attempt_id);
  const executor = executorLabel(attempt);
  const composition = compositionLabel(run.composition, attempt);
  const report = historical?.report ?? null;
  const changeSets = historical?.change_sets ?? [];
  const commands = (historical?.commands ?? []).filter(command => command.command_display);
  if (steps.length === 0 && invocations.length === 0 && !terminal) return null;
  const lastTool = [...steps].reverse().find(step => step.kind === 'tool' && step.status === 'running');
  const current = approval
    ? '等待确认'
    : draft.trim()
      ? '正在答复'
      : lastTool?.title || (reasoning ? '思考中' : statusCopy[run.status] || '执行中');
  const tokenValue = run.usage?.total_tokens;
  const meta = [
    attemptLabel(attempt),
    steps.length ? steps.length + ' 步' : '',
    durationLabel(run.created_at, terminal ? run.updated_at : null),
    typeof tokenValue === 'number' ? tokenValue.toLocaleString('zh-CN') + ' tokens' : '',
  ].filter(Boolean).join(' · ');
  const lastStep = steps[steps.length - 1];
  const processSummary = steps.length
    ? steps.length + ' 个步骤' + (lastStep ? ' · ' + lastStep.title : '')
    : '查看运行过程';
  const summary = (
    <div className="run-trace-summary">
      <span className={'run-trace-summary-icon is-' + (run.status === 'succeeded' ? 'done' : terminal ? 'failed' : 'active')} aria-hidden="true">
        {run.status === 'succeeded' ? <Check size={13} /> : terminal ? <TriangleAlert size={13} /> : <LoaderCircle className="spin" size={13} />}
      </span>
      <b>{statusCopy[run.status] || '运行中'}</b>
      {meta && <span className="run-trace-meta">{meta}</span>}
      <span className="run-trace-spacer" />
      <span className="run-trace-process">{processSummary}</span>
      <span className="run-trace-toggle">过程</span>
      <ChevronDown size={12} aria-hidden="true" />
    </div>
  );
  const invocationRowsList = invocationRows(invocations);
  const invocationList = invocationRowsList.length ? (
    <section className="run-trace-invocations" aria-label="专家调用树">
      <h4>
        专家调用树 <span>{invocationRowsList.length} 个调用</span>
      </h4>
      <ol>
        {invocationRowsList.map(({invocation, depth}) => (
          <li
            key={invocation.id}
            className={'run-trace-invocation is-' + invocation.status}
            style={{paddingLeft: 8 + depth * 14 + 'px'}}
          >
            <span className="run-trace-step-icon">{invocationIcon(invocation.status)}</span>
            <span className="run-trace-invocation-title">
              {invocation.workspace_expert_id
                ? 'WorkspaceExpert ' + invocation.workspace_expert_id.slice(0, 8)
                : '主调用'}
            </span>
            <span className="run-trace-invocation-status">{statusCopy[invocation.status] || invocation.status}</span>
            {invocation.error && <span className="run-trace-step-detail">{invocation.error}</span>}
          </li>
        ))}
      </ol>
    </section>
  ) : null;
  const stepList = (
    <ol className="run-trace-steps" aria-label="运行步骤">
      {steps.map(step => (
        <li key={step.id} className={'run-trace-step is-' + step.status}>
          <span className="run-trace-step-icon">{stepIcon(step.status)}</span>
          <span className="run-trace-step-title">{step.title}</span>
          {step.detail && <span className="run-trace-step-detail">{step.detail}</span>}
          {typeof step.duration_ms === 'number' && step.duration_ms > 0 && (
            <span className="run-trace-step-time">{step.duration_ms}ms</span>
          )}
        </li>
      ))}
    </ol>
  );

  const reportBlock = report || changeSets.length ? (
    <section className="run-trace-report" aria-label="编码报告">
      <h4>
        编码报告
        {report && <span className={'run-trace-report-status is-' + report.status}>{report.status === 'verified' ? '已验证' : '未验证'}</span>}
      </h4>
      <div className="run-trace-report-grid">
        <div>
          <b>修改文件 · {report?.changed_files?.length ?? 0}</b>
          <ReportList
            items={(report?.changed_files ?? []).map(file => {
              const path = file.old_path ? file.old_path + ' → ' + file.path : file.path;
              const flags = [file.binary && '二进制', file.oversized && '超大文件'].filter(Boolean);
              if (flags.length) return [path, ...flags, '仅元数据'].join(' · ');
              return path + '  +' + file.additions + ' -' + file.deletions;
            })}
            empty="无文件变化证据"
          />
        </div>
        <div>
          <b>命令退出码</b>
          <ReportList
            items={commands.map(command => command.command_display + '  exit ' + (command.exit_code === null ? 'unknown' : command.exit_code))}
            empty="无 shell 命令"
          />
        </div>
        <div>
          <b>ChangeSet / patch</b>
          <ul className="run-trace-report-list">
            {changeSets.map(changeSet => {
              const attempt = changeSet.attempt_id
                ? (changeSet.attempt_id.length > 12 ? changeSet.attempt_id.slice(0, 8) : changeSet.attempt_id)
                : '未知';
              const limits = (changeSet.limitations ?? []).length ? (changeSet.limitations ?? []).join(' / ') : '无限制';
              const digest = changeSet.patch_sha256?.slice(0, 12) || '未知';
              const label = changeSet.artifact_id.slice(0, 8) + ' · SHA-256 ' + digest + ' · Attempt ' + attempt + ' · '
                + (changeSet.complete ? '完整' : '不完整') + ' · ' + limits + ' · ' + changeSet.outcome;
              return (
                <li key={changeSet.artifact_id}>
                  {onDownloadArtifact ? (
                    <button
                      type="button"
                      className="run-trace-report-link"
                      title={changeSet.patch_sha256 || label}
                      aria-description={changeSet.patch_sha256 || undefined}
                      onClick={() => onDownloadArtifact(changeSet.artifact_id)}
                    >
                      {label}
                    </button>
                  ) : (
                    <span title={changeSet.patch_sha256 || undefined}>{label}</span>
                  )}
                </li>
              );
            })}
            {!changeSets.length && <li className="is-empty">没有可下载 patch</li>}
          </ul>
        </div>
      </div>
      <div className="run-trace-report-validation">
        <div>
          <b>已验证测试</b>
          <ReportList items={(report?.verified_tests ?? []).map(test => test.command_display + '  exit 0')} empty="无通过测试证据" />
        </div>
        <div>
          <b>未验证原因</b>
          <ReportList
            items={(report?.unverified ?? []).map(item => reasonLabels[item.reason] ?? item.reason)}
            empty="无未验证项"
          />
        </div>
        <div>
          <b>限制</b>
          <ReportList items={(report?.limitations ?? []).map(item => limitationLabels[item] ?? item)} empty="无额外限制" />
        </div>
      </div>
    </section>
  ) : null;

  const errorNotice = terminal && run.error ? (
    <section className="run-error-notice" role="alert">
      <strong>运行错误详情</strong>
      <p>{run.error}</p>
      <p>请根据错误信息检查配置或运行环境，然后重新发起运行。</p>
      <button type="button" className="run-error-action" onClick={onOpenSettings}>检查模型服务配置</button>
    </section>
  ) : null;

  if (terminal || answering) {
    return (
      <>
        <details className="run-trace is-settled">
          <summary>{summary}</summary>
          {executor && <p className="run-trace-executor">执行者 · {executor}</p>}
          {composition && <p className="run-trace-composition">{composition}</p>}
          {stepList}
          {invocationList}
          {reportBlock}
        </details>
        {errorNotice}
      </>
    );
  }

  return (
    <details className="run-trace is-live" aria-label="当前运行">
      <summary>
        <div className="run-trace-livebar" role="status" aria-live="polite">
          <span className="run-live-breath" aria-hidden="true" />
          <span className="run-live-label">LIVE</span>
          <b>{statusCopy[run.status] || '执行中'}</b>
          <span className="run-live-current">{current}</span>
          <span className="run-trace-meta">{meta}</span>
          <span className="run-trace-toggle">过程</span>
          <ChevronDown size={12} aria-hidden="true" />
        </div>
      </summary>
      {executor && <p className="run-trace-executor">执行者 · {executor}</p>}
      {composition && <p className="run-trace-composition">{composition}</p>}
      {stepList}
      {invocationList}
      {reportBlock}
    </details>
  );
}