import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, describe, expect, it, vi} from 'vitest';
import type {ExecutionSnapshot, Run, RunAttempt} from '../../api/types';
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

describe('RunTrace 执行者快照', () => {
  it('展示历史 Attempt 的 WorkspaceExpert 作用域与模型', () => {
    const snapshot: ExecutionSnapshot = {
      id: 'snapshot-2',
      scope_kind: 'workspace_expert',
      scope_id: 'workspace-expert-1234',
      workspace_id: 'workspace-1',
      runtime_id: 'workspace-expert-1234',
      provider_id: null,
      model: 'override-model',
      thinking: true,
      reasoning_level: null,
      runtime_revision: 3,
      config_hash: 'a'.repeat(64),
      prompt_hash: 'c'.repeat(64),
      policy_hash: 'b'.repeat(64),
      resolved_capabilities: {},
      working_root: '/tmp/workspace',
      runtime_home: '/tmp/workspace/runtime/participants/workspace-expert-1234',
      memory_namespace: 'syncore_shared',
      a2ui_enabled: true,
      created_at: NOW,
    };
    const attempts = [attempt(1, 'failed'), {...attempt(2, 'succeeded'), snapshot}];
    render(
      <RunTrace
        run={run({attempts})}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/执行者 · WorkspaceExpert workspace-expert-1234/)).toBeInTheDocument();
    expect(screen.getByText(/override-model/)).toBeInTheDocument();
  });
});

describe('RunTrace 专家调用树', () => {
  it('展示 WorkspaceExpert 调用状态与错误', () => {
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1',
          status: 'interrupted',
          usage: null,
          started_at: NOW,
          ended_at: NOW,
          steps: [],
          invocations: [{
            id: 'invocation-1',
            run_id: 'run-1',
            attempt_id: 'attempt-2',
            parent_invocation_id: null,
            workspace_expert_id: 'workspace-expert-1234',
            invocation_thread_id: 'thread-1',
            status: 'interrupted',
            usage: null,
            error: 'ask_expert_unknown_side_effects',
            created_at: NOW,
            started_at: NOW,
            ended_at: NOW,
          }],
        }}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/专家调用树/)).toBeInTheDocument();
    expect(screen.getByText(/WorkspaceExpert workspac/)).toBeInTheDocument();
    expect(screen.getByText(/ask_expert_unknown_side_effects/)).toBeInTheDocument();
  });
});

describe('RunTrace 请求级组合', () => {
  it('展示冻结的主执行者、参与者数量与组合 hash 前缀', () => {
    render(
      <RunTrace
        run={run({
          composition: {
            primary_kind: 'workspace_expert',
            primary_id: 'workspace-expert-1234',
            participant_workspace_expert_ids: ['workspace-expert-1234', 'workspace-expert-5678'],
            requested_revision: 3,
            created_at: NOW,
            hash: 'c'.repeat(64),
          },
        })}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/请求组合 · WorkspaceExpert workspace-expert-1234 · 2 位参与者 · cccccccc/)).toBeInTheDocument();
  });
});

describe('RunTrace 编码报告', () => {
  it('展示修改文件、命令退出码、patch 链接与验证边界', () => {
    const onDownloadArtifact = vi.fn();
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1',
          status: 'succeeded',
          usage: null,
          started_at: NOW,
          ended_at: NOW,
          steps: [],
          commands: [{
            run_id: 'run-1', attempt_id: 'attempt-2', execution_id: 'execution-1',
            tool_call_id: 'call-1', command_display: 'pytest -q', status: 'completed',
            exit_code: 0, timed_out: false, cancelled: false, unknown_side_effects: false,
            output_limit_reached: false, duration_ms: 12, artifact_ids: [], error_code: null,
          }],
          change_sets: [{
            artifact_id: 'abcd1234efgh', attempt_id: 'attempt-2', execution_id: 'execution-1',
            tool_call_id: 'call-1', complete: true, limitations: [], history_limitations: [],
            files: [{path: 'src/a.ts', status: 'modified', binary: false, oversized: false, additions: 2, deletions: 1}],
            summary: {files: 1, added: 0, modified: 1, deleted: 0, renamed: 0, type_changed: 0, binary: 0, oversized: 0, additions: 2, deletions: 1},
            patch_sha256: 'a'.repeat(64), patch_size: 12, outcome: 'succeeded', attempts: [],
          }],
          report: {
            status: 'verified',
            changed_files: [{path: 'src/a.ts', status: 'modified', binary: false, oversized: false, additions: 2, deletions: 1}],
            verified_tests: [{tool_call_id: 'call-1', command_display: 'pytest -q', exit_code: 0}],
            unverified: [],
            limitations: [],
          },
        }}
        onDownloadArtifact={onDownloadArtifact}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText('编码报告')).toBeInTheDocument();
    expect(screen.getByText(/修改文件 · 1/)).toBeInTheDocument();
    expect(screen.getByText(/src\/a.ts/)).toBeInTheDocument();
    expect(screen.getAllByText(/pytest -q exit 0/).length).toBeGreaterThan(0);
    expect(screen.getByText('已验证')).toBeInTheDocument();
    const patch = screen.getByRole('button', {name: /SHA-256 a{12} · Attempt attempt-2 · 完整 · 无限制/});
    expect(patch).toHaveAttribute('title', 'a'.repeat(64));
    expect(screen.getByRole('button', {name: /完整/})).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', {name: /abcd1234/}));
    expect(onDownloadArtifact).toHaveBeenCalledWith('abcd1234efgh');
  });
});

describe('RunTrace 编码报告边界', () => {
  it('无报告时普通对话不显示编码报告', () => {
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1', status: 'succeeded', usage: null,
          started_at: NOW, ended_at: NOW, steps: [], commands: [], change_sets: [], report: null,
        }}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.queryByText('编码报告')).not.toBeInTheDocument();
  });

  it('保留重命名路径，仅为文本差异展示增删行数', () => {
    const file = {path: 'new.ts', old_path: 'old.ts', status: 'renamed', binary: false, oversized: false, additions: 2, deletions: 1};
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1', status: 'succeeded', usage: null,
          started_at: NOW, ended_at: NOW, steps: [], commands: [], change_sets: [],
          report: {
            status: 'unverified', verified_tests: [], unverified: [], limitations: [],
            changed_files: [
              file,
              {...file, path: 'new.png', old_path: 'old.png', binary: true},
              {...file, path: 'large.txt', old_path: null, status: 'modified', oversized: true},
              {...file, path: 'large.bin', old_path: null, status: 'modified', binary: true, oversized: true},
            ],
          },
        }}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText('old.ts → new.ts +2 -1')).toBeInTheDocument();
    expect(screen.getByText('old.png → new.png · 二进制 · 仅元数据')).toBeInTheDocument();
    expect(screen.getByText('large.txt · 超大文件 · 仅元数据')).toBeInTheDocument();
    expect(screen.getByText('large.bin · 二进制 · 超大文件 · 仅元数据')).toBeInTheDocument();
  });

  it('完整展示超过六项文件、长命令和退出码，不截断', () => {
    const files = Array.from({length: 7}, (_, index) => ({
      path: 'src/f' + (index + 1) + '.ts', status: 'modified', binary: false, oversized: false,
      additions: index, deletions: 0,
    }));
    const longCommand = 'uv run --no-sync pytest tests/very_long_test_file_name.py -q --maxfail=1';
    render(
      <RunTrace
        run={run()}
        events={[]}
        reasoning=""
        draft=""
        approval={null}
        historical={{
          run_id: 'run-1', status: 'succeeded', usage: null,
          started_at: NOW, ended_at: NOW, steps: [],
          commands: [{
            run_id: 'run-1', attempt_id: 'attempt-2', execution_id: 'execution-1',
            tool_call_id: 'call-long', command_display: longCommand, status: 'failed',
            exit_code: 137, timed_out: false, cancelled: false, unknown_side_effects: false,
            output_limit_reached: false, duration_ms: 1, artifact_ids: [], error_code: null,
          }],
          change_sets: [],
          report: {
            status: 'unverified', changed_files: files, verified_tests: [],
            unverified: [
              {reason: 'test_failed', command: null},
              {reason: 'test_failed', command: null},
            ],
            limitations: ['ignored_shell_writes'],
          },
        }}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/src\/f7\.ts/)).toBeInTheDocument();
    expect(screen.getByText((content) => content.includes(longCommand) && content.includes('exit 137'))).toBeInTheDocument();
  });
});
