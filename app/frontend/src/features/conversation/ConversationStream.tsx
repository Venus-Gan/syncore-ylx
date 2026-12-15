import {ArrowDown, ArrowUp, Clock3, LoaderCircle, Sparkles} from 'lucide-react';
import {Fragment, useMemo} from 'react';
import type {ApprovalPayload, Message, Run, RunEvent, RunTrace as HistoricalTrace} from '../../api/types';
import {MessageContent, MessageCopy} from './MessageContent';
import {RunTrace} from './RunTrace';

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

function messageTime(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : timeFormatter.format(date);
}

function sameGroup(left: Message, right: Message) {
  if (left.role !== right.role) return false;
  const leftTime = Date.parse(left.created_at);
  const rightTime = Date.parse(right.created_at);
  if (Number.isNaN(leftTime) || Number.isNaN(rightTime)) return true;
  return Math.abs(rightTime - leftTime) <= 5 * 60 * 1000;
}

function groupMessages(messages: readonly Message[]) {
  const groups: Message[][] = [];
  for (const message of messages) {
    const last = groups[groups.length - 1];
    if (last && sameGroup(last[last.length - 1], message)) last.push(message);
    else groups.push([message]);
  }
  return groups;
}

function compactTokens(value: number) {
  if (value >= 1_000_000) return (value / 1_000_000).toFixed(1) + 'm';
  if (value >= 1000) return (value / 1000).toFixed(1) + 'k';
  return String(value);
}

function RunCompletionMeta({run}: {run: Run}) {
  const usage = run.usage;
  const elapsed = Math.max(0, Date.parse(run.updated_at) - Date.parse(run.created_at));
  const seconds = Number.isFinite(elapsed) ? elapsed / 1000 : 0;
  const duration = seconds >= 60 ? Math.floor(seconds / 60) + 'm ' + Math.floor(seconds % 60) + 's' : seconds.toFixed(1) + 's';
  return (
    <div className="run-result-meta" aria-label="本次运行用量">
      {typeof usage?.input_tokens === 'number' && <span><ArrowDown size={12} />输入 {compactTokens(usage.input_tokens)}</span>}
      {typeof usage?.output_tokens === 'number' && <span><ArrowUp size={12} />输出 {compactTokens(usage.output_tokens)}</span>}
      <span><Clock3 size={12} />{duration}</span>
    </div>
  );
}

interface ConversationStreamProps {
  messages: readonly Message[];
  draft: string;
  reasoning: string;
  waiting?: boolean;
  run?: Run | null;
  events?: readonly RunEvent[];
  approval?: ApprovalPayload | null;
  historicalTrace?: HistoricalTrace | null;
  onOpenSettings?: () => void;
  onDownloadArtifact?: (artifactId: string) => void;
}

/** 普通 Harness 消息流：过程折叠、结论优先；未选择专家时不渲染专家身份或委派卡。 */
export function ConversationStream({
  messages,
  draft,
  reasoning,
  waiting,
  run = null,
  events = [],
  approval = null,
  historicalTrace = null,
  onOpenSettings,
  onDownloadArtifact,
}: ConversationStreamProps) {
  const groups = useMemo(() => groupMessages(messages), [messages]);
  const settled = Boolean(run && ['succeeded', 'failed', 'cancelled', 'interrupted'].includes(run.status));
  const traceAboveLast = settled && groups[groups.length - 1]?.[0]?.role === 'assistant';
  return (
    <div className="conversation-stream">
      {reasoning && !run && (
        <details className="reasoning-panel">
          <summary><span>思考过程</span><span>REASONING</span></summary>
          <p>{reasoning}</p>
        </details>
      )}

      {groups.map((group, groupIndex) => {
        const role = group[0].role;
        const lastAssistant = traceAboveLast && groupIndex === groups.length - 1;
        return (
          <Fragment key={group[0].id}>
            {lastAssistant && (
              <RunTrace
                run={run}
                events={events}
                reasoning={reasoning}
                draft={draft}
                approval={approval}
                historical={historicalTrace}
                onOpenSettings={onOpenSettings}
                onDownloadArtifact={onDownloadArtifact}
              />
            )}
            <section
              className={'message-group message-group-' + role}
              aria-label={role === 'user' ? '用户消息' : '助手消息'}
            >
              {group.map((message, index) => (
                <article className={'message message-' + role} key={message.id}>
                  <div className="message-meta">
                    <span className="message-author">
                      {index === 0 ? (
                        <>
                          {role === 'assistant' && <span className="message-avatar" aria-hidden="true"><Sparkles size={14} /></span>}
                          <span>{role === 'user' ? '你' : '云灵汐'}</span>
                        </>
                      ) : <span className="message-thread-mark" aria-hidden="true" />}
                    </span>
                    <div className="message-meta-actions">
                      <time dateTime={message.created_at}>{messageTime(message.created_at)}</time>
                      <MessageCopy content={message.content} />
                    </div>
                  </div>
                  <MessageContent content={message.content} />
                </article>
              ))}
            </section>
            {lastAssistant && run && <RunCompletionMeta run={run} />}
          </Fragment>
        );
      })}

      {!traceAboveLast && (
        <RunTrace
          run={run}
          events={events}
          reasoning={reasoning}
          draft={draft}
          approval={approval}
          historical={historicalTrace}
          onOpenSettings={onOpenSettings}
          onDownloadArtifact={onDownloadArtifact}
        />
      )}
      {waiting && !draft && !run && (
        <div className="message-waiting" role="status" aria-live="polite">
          <LoaderCircle className="spin" size={16} aria-hidden="true" />
          <div>
            <strong>等待模型响应</strong>
            <span>请求已发送，首个 token 到达前不会丢弃当前内容。</span>
          </div>
        </div>
      )}

      {draft && (
        <section className="message-group message-group-assistant" aria-label="助手正在生成">
          <article className="message message-assistant is-streaming">
            <div className="message-meta">
              <span className="message-author">
                <span className="message-avatar" aria-hidden="true"><Sparkles size={14} /></span>
                <span>云灵汐</span>
                <span className="message-streaming-label">正在生成</span>
              </span>
              <div className="message-meta-actions"><span className="streaming-cursor" aria-hidden="true" /></div>
            </div>
            <MessageContent content={draft} streaming />
          </article>
        </section>
      )}
    </div>
  );
}