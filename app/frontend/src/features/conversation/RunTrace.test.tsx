import {cleanup, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {Run, RunAttempt} from '../../api/types';
import {RunTrace} from './RunTrace';

const NOW = '2026-12-10T00:00:00Z';

function attempt(no: number, status: RunAttempt['status']): RunAttempt {
  return {
    id: 'attempt-' + no,
    run_id: 'run-1',
    execution_snapshot_id: 'snapshot-' + no,
    attempt_no: no,
    parent_attempt_id: no === 1 ? null : 'attempt-1',
    status,
    error: null,
    usage: null,
    unknown_side_effects: false,
    created_at: NOW,
    started_at: NOW,
    ended_at: NOW,
    updated_at: NOW,
    snapshot: null,
  };
}

function run(overrides: Partial<Run> = {}): Run {
  return {
    id: 'run-1',
    conversation_id: 'conversation-1',
    operation_id: 'operation-1',
    status: 'succeeded',
    seq: 3,
    error: null,
    a2ui_enabled: true,
    reasoning_level: null,
    usage: null,
    created_at: NOW,
    updated_at: NOW,
    active_attempt_id: null,
    attempts: [attempt(1, 'failed'), attempt(2, 'succeeded')],
    ...overrides,
  };
}

afterEach(cleanup);

describe('RunTrace Attempt 展示', () => {
  it('终态展示最后一次执行的序号', () => {
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/第 2 次执行/)).toBeInTheDocument();
  });

  it('活动 Run 优先展示 active_attempt_id 对应的执行序号', () => {
    render(
      <RunTrace
        run={run({
          status: 'running',
          active_attempt_id: 'attempt-2',
          attempts: [attempt(1, 'failed'), attempt(2, 'running')],
        })}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1',
          status: 'running',
          usage: null,
          started_at: NOW,
          ended_at: null,
          steps: [{
            id: 'tool-1',
            seq: 1,
            kind: 'tool',
            title: '工具调用',
            status: 'done',
            started_at: NOW,
            duration_ms: 1,
            detail: null,
          }],
        }}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/第 2 次执行/)).toBeInTheDocument();
  });
});
