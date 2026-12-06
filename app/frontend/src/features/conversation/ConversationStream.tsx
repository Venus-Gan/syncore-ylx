import {LoaderCircle} from 'lucide-react';
import {useMemo} from 'react';
import type {Message} from '../../api/types';
import {MessageContent, MessageCopy} from './MessageContent';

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

interface ConversationStreamProps {
  messages: readonly Message[];
  draft: string;
  reasoning: string;
  waiting?: boolean;
}

/** 会话阅读区：同角色连续消息合组，用户右对齐、助手左对齐，reasoning 独立于正文。 */
export function ConversationStream({messages, draft, reasoning, waiting}: ConversationStreamProps) {
  const groups = useMemo(() => groupMessages(messages), [messages]);
  return (
    <div className="conversation-stream">
      {reasoning && (
        <details className="reasoning-panel" open>
          <summary><span>思考过程</span><span>REASONING</span></summary>
          <p>{reasoning}</p>
        </details>
      )}

      {groups.map(group => {
        const role = group[0].role;
        return (
          <section
            className={'message-group message-group-' + role}
            key={group[0].id}
            aria-label={role === 'user' ? '用户消息' : '助手消息'}
          >
            {group.map((message, index) => (
              <article className={'message message-' + role} key={message.id}>
                <div className="message-meta">
                  <span className="message-author">
                    {index === 0 ? (role === 'user' ? 'YOU' : 'SYNCORE') : <span className="message-thread-mark" aria-hidden="true" />}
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
        );
      })}

      {waiting && !draft && (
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
              <span className="message-author">SYNCORE / STREAMING</span>
              <div className="message-meta-actions"><span className="streaming-cursor" aria-hidden="true" /></div>
            </div>
            <MessageContent content={draft} streaming />
          </article>
        </section>
      )}
    </div>
  );
}