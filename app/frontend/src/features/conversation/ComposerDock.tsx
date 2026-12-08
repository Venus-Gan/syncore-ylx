import {AnimatePresence} from 'motion/react';
import {ArrowUp, CircleStop, LoaderCircle, MessageSquare, ShieldCheck, X} from 'lucide-react';
import type {FormEvent} from 'react';
import type {ApprovalPayload, Provider} from '../../api/types';
import {ModelPicker} from '../provider/ModelPicker';
import {ApprovalCard, type ApprovalDecision} from './ApprovalCard';

export interface ComposerDockProps {
  error: string;
  onDismissError: () => void;
  approval: ApprovalPayload | null;
  activeRun: boolean;
  answer: string;
  submitting: boolean;
  onAnswerChange: (value: string) => void;
  onDecide: (decision: ApprovalDecision) => void;
  busy: boolean;
  input: string;
  onInputChange: (value: string) => void;
  onSend: (event?: FormEvent) => void | Promise<void>;
  sending: boolean;
  providers: readonly Provider[];
  providerId: string | null;
  model: string;
  thinking: boolean | null;
  reasoningLevel: string | null;
  allowModelWithoutProvider: boolean;
  onSelectModel: (providerId: string, model: string) => Promise<void>;
  onThinking: (thinking: boolean | null) => Promise<void>;
  onReasoningLevel: (level: string | null) => Promise<void>;
  onOpenSettings: () => void;
  onCancel: () => void;
  modelReady: boolean;
}

/**
 * 输入区 dock：出现待确认 / 待回答时由审批卡接管输入框位置，
 * 审批卡不能用 Esc 跳过，也不提供「始终允许」。
 */
export function ComposerDock({
  error,
  onDismissError,
  approval,
  activeRun,
  answer,
  submitting,
  onAnswerChange,
  onDecide,
  busy,
  input,
  onInputChange,
  onSend,
  sending,
  providers,
  providerId,
  model,
  thinking,
  reasoningLevel,
  allowModelWithoutProvider,
  onSelectModel,
  onThinking,
  onReasoningLevel,
  onOpenSettings,
  onCancel,
  modelReady,
}: ComposerDockProps) {
  return (
    <div className="composer-dock">
      {error && (
        <div className="error-banner" role="alert">
          {error}
          <button onClick={onDismissError} aria-label="关闭错误"><X size={15} /></button>
        </div>
      )}
      {approval && activeRun ? (
        <AnimatePresence>
          <ApprovalCard
            approval={approval}
            answer={answer}
            submitting={submitting}
            onAnswerChange={onAnswerChange}
            onDecide={onDecide}
          />
        </AnimatePresence>
      ) : (
        <form className={'composer' + (busy ? ' is-busy' : '')} onSubmit={onSend}>
          <div className="composer-topline">
            <span><MessageSquare size={14} /> NEW OPERATION</span>
            <span>ENTER TO SEND / SHIFT + ENTER FOR NEW LINE</span>
          </div>
          <textarea
            id="composer-input"
            value={input}
            onChange={event => onInputChange(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                void onSend();
              }
            }}
            placeholder="描述一个任务，或输入“展示运行指标表格”…"
            rows={3}
            disabled={!activeRun && sending}
          />
          <div className="composer-actions">
            <div className="composer-context">
              <ModelPicker
                providers={providers}
                providerId={providerId}
                model={model}
                thinking={thinking}
                reasoningLevel={reasoningLevel}
                busy={sending || activeRun}
                allowModelWithoutProvider={allowModelWithoutProvider}
                onSelect={onSelectModel}
                onThinking={onThinking}
                onReasoningLevel={onReasoningLevel}
                onOpenSettings={onOpenSettings}
              />
              <span className="composer-isolation"><ShieldCheck size={14} />隔离 workspace · 本地执行</span>
            </div>
            {activeRun ? (
              <button type="button" className="send-button stop-button" onClick={onCancel}>
                <CircleStop size={18} /><span>停止运行</span>
              </button>
            ) : (
              <button
                type="submit"
                className="send-button"
                disabled={!input.trim() || sending || !modelReady}
                title={modelReady ? undefined : '先选择模型'}
              >
                {sending ? <LoaderCircle className="spin" size={18} /> : <ArrowUp size={18} />}
                <span>发起运行</span>
              </button>
            )}
          </div>
        </form>
      )}
    </div>
  );
}
