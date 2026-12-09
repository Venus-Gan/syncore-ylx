import {Check, Copy} from 'lucide-react';
import {useEffect, useRef, useState} from 'react';
import {renderMarkdown} from '@a2ui/markdown-it';
import {copyText} from '../../components/clipboard';

interface MessageContentProps {
  content: string;
  streaming?: boolean;
}

/** 消息正文使用仓库内已有的 Markdown 渲染器，并在代码块上提供复制按钮。 */
export function MessageContent({content, streaming}: MessageContentProps) {
  const [html, setHtml] = useState<string | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    renderMarkdown(content)
      .then(rendered => {
        if (alive) setHtml(rendered);
      })
      .catch(() => {
        if (alive) setHtml(null);
      });
    return () => {
      alive = false;
    };
  }, [content]);

  useEffect(() => {
    const body = bodyRef.current;
    if (!body || html === null) return;
    const blocks = Array.from(body.querySelectorAll('pre'));
    const cleanups: Array<() => void> = [];
    blocks.forEach(pre => {
      if (pre.querySelector('.code-copy')) return;
      const code = pre.querySelector('code')?.textContent ?? pre.textContent ?? '';
      if (!code.trim()) return;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'code-copy';
      button.textContent = '复制';
      button.setAttribute('aria-label', '复制代码块');
      const onClick = async () => {
        if (await copyText(code)) {
          button.textContent = '已复制';
          window.setTimeout(() => {
            button.textContent = '复制';
          }, 1600);
        }
      };
      button.addEventListener('click', onClick);
      pre.appendChild(button);
      cleanups.push(() => {
        button.removeEventListener('click', onClick);
        button.remove();
      });
    });
    return () => cleanups.forEach(cleanup => cleanup());
  }, [html]);

  if (html === null) {
    return (
      <div className="message-body is-plain" ref={bodyRef}>
        <p>{content}{streaming && <span className="streaming-cursor" aria-hidden="true" />}</p>
      </div>
    );
  }

  return (
    <div
      className="message-body"
      ref={bodyRef}
      dangerouslySetInnerHTML={{__html: html}}
    />
  );
}

interface MessageCopyProps {
  content: string;
}

export function MessageCopy({content}: MessageCopyProps) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);

  const copy = async () => {
    if (!(await copyText(content))) return;
    setCopied(true);
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <button
      type="button"
      className="message-copy"
      onClick={() => void copy()}
      aria-label={copied ? '已复制消息' : '复制消息'}
      title={copied ? '已复制' : '复制消息'}
    >
      {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      <span>{copied ? '已复制' : '复制'}</span>
    </button>
  );
}