import {AnimatePresence} from 'motion/react';
import {ArrowUp, CircleStop, FolderOpen, LoaderCircle, MessageSquare, ShieldCheck, X} from 'lucide-react';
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
  workspaceName?: string;
}

/** 普通 Harness 输入区：只呈现已实现的模型与本地工作区能力，不放专家/附件死按钮。 */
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
  workspaceName = '当前工作区',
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
        <>
          <form className={'composer' + (busy ? ' is-busy' : '')} onSubmit={onSend}>
            <div className="composer-topline" aria-label="当前运行环境">
              <span className="composer-context-chip"><FolderOpen size={14} />{workspaceName}</span>
              <span className="composer-context-chip" title="当前版本固定为工作区隔离、本地执行"><ShieldCheck size={14} />工作区可写</span>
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
              placeholder="描述一个任务，或继续推进…"
              rows={3}
              disabled={!activeRun && sending}
            />
            <div className="composer-actions">
              <div className="composer-context">
                <span className="composer-harness"><MessageSquare size={14} />本地 Harness</span>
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
              </div>
              {activeRun ? (
                <button type="button" className="send-button stop-button" onClick={onCancel} aria-label="停止运行" title="停止运行">
                  <CircleStop size={19} />
                </button>
              ) : (
                <button
                  type="submit"
                  className="send-button"
                  disabled={!input.trim() || sending || !modelReady}
                  title={modelReady ? '发起运行' : '先选择模型'}
                  aria-label="发起运行"
                >
                  {sending ? <LoaderCircle className="spin" size={19} /> : <ArrowUp size={19} />}
                </button>
              )}
            </div>
          </form>
          <div className="composer-footnote">
            <span>Enter 发送 · Shift+Enter 换行</span>
            <span>普通对话 · 本地执行</span>
          </div>
        </>
      )}
    </div>
  );
}
