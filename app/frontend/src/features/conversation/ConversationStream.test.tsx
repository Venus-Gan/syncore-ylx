import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {ConversationStream} from './ConversationStream';
import type {Message} from '../../api/types';

afterEach(cleanup);

function message(overrides: Partial<Message>): Message {
  return {
    id: 'message-1',
    conversation_id: 'conversation-1',
    run_id: 'run-1',
    role: 'assistant',
    content: '默认内容',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('ConversationStream', () => {
  it('groups messages by role and renders markdown with code copy controls', async () => {
    render(
      <ConversationStream
        messages={[
          message({id: 'user-1', role: 'user', content: '请给出示例'}),
          message({id: 'assistant-1', content: '**加粗**\n\n```ts\nconst answer = 42;\n```'}),
        ]}
        draft=""
        reasoning=""
      />,
    );

    await waitFor(() => expect(document.querySelector('.message-body strong')).toHaveTextContent('加粗'));
    expect(document.querySelector('.message-group-user .message-user')).toBeInTheDocument();
    expect(document.querySelector('.message-group-assistant .message-assistant')).toBeInTheDocument();
    expect(document.querySelector('.message-body pre code')).toHaveTextContent('const answer = 42;');
    await waitFor(() => expect(screen.getByRole('button', {name: '复制代码块'})).toBeInTheDocument());
    expect(screen.getAllByRole('button', {name: '复制消息'})).toHaveLength(2);
  });

  it('keeps collapsible reasoning outside the assistant answer body', () => {
    render(
      <ConversationStream
        messages={[message({content: '最终答案'})]}
        draft=""
        reasoning="内部推理链"
      />,
    );

    const details = screen.getByText('思考过程').closest('details');
    expect(details).not.toHaveAttribute('open');
    fireEvent.click(screen.getByText('思考过程'));
    expect(details).toHaveAttribute('open');
    expect(screen.getByText('内部推理链')).toBeInTheDocument();
    expect(screen.getByText('最终答案').closest('.message-body')).toBeInTheDocument();
    expect(screen.getByText('内部推理链').closest('.message-body')).toBeNull();
  });

  it('shows a waiting state before the first token', () => {
    render(<ConversationStream messages={[]} draft="" reasoning="" waiting />);
    expect(screen.getByRole('status')).toHaveTextContent('等待模型响应');
  });

  it('renders the streaming draft as a separate assistant group', () => {
    render(<ConversationStream messages={[]} draft="正在输出" reasoning="" />);
    expect(screen.getByRole('region', {name: '助手正在生成'})).toBeInTheDocument();
    expect(screen.getByText('正在输出')).toBeInTheDocument();
  });

  it('keeps a settled run collapsed above the answer and shows real usage below it', () => {
    render(
      <ConversationStream
        messages={[message({content: '最终答案'})]}
        draft=""
        reasoning=""
        run={{
          id: 'run-done', conversation_id: 'conversation-1', operation_id: 'operation-1', status: 'succeeded', seq: 3,
          error: null, a2ui_enabled: true,
          usage: {input_tokens: 6800, output_tokens: 2400, reasoning_tokens: 0, total_tokens: 9200, calls: 1},
          created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:04Z',
        }}
        historicalTrace={{run_id: 'run-done', status: 'succeeded', started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T00:00:04Z', steps: [{id: 'tool-1', seq: 1, kind: 'tool', title: '读取文件', status: 'done', started_at: '2026-01-01T00:00:00Z'}]}}
      />,
    );
    const trace = document.querySelector('details.run-trace.is-settled');
    expect(trace).not.toHaveAttribute('open');
    expect(trace).toHaveTextContent('1 个步骤 · 读取文件');
    expect(screen.getByLabelText('本次运行用量')).toHaveTextContent('输入 6.8k');
    expect(screen.getByLabelText('本次运行用量')).toHaveTextContent('输出 2.4k');
  });

  it('keeps live execution collapsed behind a breathing status bar and expands on demand', () => {
    const view = (
      <ConversationStream
        messages={[]}
        draft=""
        reasoning=""
        run={{
          id: 'run-live', conversation_id: 'conversation-1', operation_id: 'operation-1', status: 'running', seq: 2,
          error: null, a2ui_enabled: true, usage: null,
          created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:01Z',
        }}
        historicalTrace={{run_id: 'run-live', status: 'running', started_at: '2026-01-01T00:00:00Z', steps: [{id: 'tool-live', seq: 1, kind: 'tool', title: '写入文件', status: 'running', started_at: '2026-01-01T00:00:00Z'}]}}
      />
    );
    const {rerender} = render(view);
    const trace = document.querySelector('details.run-trace.is-live');
    expect(trace).not.toHaveAttribute('open');
    expect(document.querySelector('.run-live-breath')).toBeInTheDocument();
    expect(trace).toHaveTextContent('LIVE');
    fireEvent.click(trace?.querySelector('summary') as HTMLElement);
    expect(trace).toHaveAttribute('open');
    rerender(view);
    expect(trace).toHaveAttribute('open');
  });

  it('shows the persisted run error and a provider settings action after failure', () => {
    const openSettings = vi.fn();
    render(
      <ConversationStream
        messages={[]}
        draft=""
        reasoning=""
        onOpenSettings={openSettings}
        run={{
          id: 'run-failed',
          conversation_id: 'conversation-1',
          operation_id: 'operation-1',
          status: 'failed',
          seq: 2,
          error: 'Error code: 401 - Invalid API key',
          a2ui_enabled: true,
          usage: null,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:01Z',
        }}
      />,
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Error code: 401 - Invalid API key');
    fireEvent.click(screen.getByRole('button', {name: '检查模型服务配置'}));
    expect(openSettings).toHaveBeenCalledTimes(1);
  });
});