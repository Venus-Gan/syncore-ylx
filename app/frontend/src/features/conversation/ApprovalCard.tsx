import {Check, ShieldCheck, X} from 'lucide-react';
import {motion} from 'motion/react';
import type {ApprovalPayload} from '../../api/types';

export type ApprovalDecision = 'approve' | 'reject' | 'respond';

interface ApprovalCardProps {
  approval: ApprovalPayload;
  answer: string;
  submitting: boolean;
  onAnswerChange: (value: string) => void;
  onDecide: (decision: ApprovalDecision) => void;
}

const decisionLabels: Record<ApprovalDecision, string> = {
  approve: '批准继续',
  reject: '拒绝',
  respond: '提交回答',
};

function riskLabel(approval: ApprovalPayload): string {
  const level = approval.risk?.level;
  return typeof level === 'string' ? level : '未标注';
}

/**
 * 提问类审批只有 respond 一个决定；确认类默认 approve + reject。
 * 后端 kind 是事实源，缺省时回退到 allowed_decisions 的形状判断。
 */
export function isQuestionApproval(approval: ApprovalPayload): boolean {
  if (approval.kind === 'question') return true;
  if (approval.kind === 'approval') return false;
  const allowed = approval.allowed_decisions ?? [];
  return allowed.length === 1 && allowed[0] === 'respond';
}

/**
 * 审批 / 提问卡：出现时接管输入框位置。
 * 没有 Esc 跳过，也没有「始终允许」——每次都要明确做出选择，运行才会继续。
 */
export function ApprovalCard({approval, answer, submitting, onAnswerChange, onDecide}: ApprovalCardProps) {
  const allowed = approval.allowed_decisions?.length ? approval.allowed_decisions : ['approve', 'reject'];
  const question = isQuestionApproval(approval);
  const riskReasons = Array.isArray(approval.risk?.reasons)
    ? approval.risk.reasons.filter((item): item is string => typeof item === 'string')
    : [];
  const kindLabel = question ? '待回答' : '待确认';

  return (
    <motion.section
      className={'approval-card' + (question ? ' is-question' : '')}
      aria-label={kindLabel}
      initial={{opacity: 0, scale: 0.96, y: 12}}
      animate={{opacity: 1, scale: 1, y: 0}}
      exit={{opacity: 0, scale: 0.96}}
    >
      <div className="approval-icon"><ShieldCheck size={20} /></div>
      <span className="eyebrow">HUMAN IN THE LOOP</span>
      <span className="approval-kind">{kindLabel}</span>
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
      {allowed.includes('respond') && (
        <label className="approval-answer">
          <span>回答</span>
          <textarea
            value={answer}
            onChange={event => onAnswerChange(event.target.value)}
            placeholder="输入非空回答后提交"
            maxLength={4000}
            rows={3}
            disabled={submitting}
            autoFocus
          />
        </label>
      )}
      <p className="approval-hint">
        {question
          ? '必须先回答，Agent 才会继续；不能用 Esc 跳过。'
          : '必须先批准或拒绝，Agent 才会继续；不能用 Esc 跳过，也不会记住「始终允许」。'}
      </p>
      <div className={'approval-actions decisions-' + allowed.length}>
        {allowed.includes('approve') && (
          <button type="button" className="approve" onClick={() => onDecide('approve')} disabled={submitting}>
            <Check size={16} />{submitting ? '提交中…' : decisionLabels.approve}
          </button>
        )}
        {allowed.includes('reject') && (
          <button type="button" className="reject" onClick={() => onDecide('reject')} disabled={submitting}>
            <X size={16} />{submitting ? '提交中…' : decisionLabels.reject}
          </button>
        )}
        {allowed.includes('respond') && (
          <button
            type="button"
            className="approve"
            onClick={() => onDecide('respond')}
            disabled={submitting || !answer.trim()}
          >
            <Check size={16} />{submitting ? '提交中…' : decisionLabels.respond}
          </button>
        )}
      </div>
    </motion.section>
  );
}
