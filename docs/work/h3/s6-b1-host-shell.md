# H3-S6 B1：Host Shell 执行器与真实 standing sandbox

> 状态：B1 实现与真实 bwrap 定向验证完成，待 Lead 验收；未接 Agent/模型，生产 bash/execute 白名单仍关闭。
> 事实源：Issue #13、[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)、[S6-A](s6-shell-approval.md)。

## 1. 范围与接缝

B1 新增 Host 侧一次性执行编排 [host_shell.py](../../../app/backend/src/composition/host_shell.py)，不注册 Agent 工具，不修改生产白名单：

| 接缝 | 行为 |
| --- | --- |
| ShellToolRequest → ExecutionRequest | command、description、相对 workdir、timeout_ms 从最小输入进入；env 为空，scope/snapshot/toolchain 来自冻结上下文 |
| standing sandbox | 直接 execute_tool + BwrapExecutionBackend(require_toolchain=True)，连续命令不需要审批 |
| 升级审批 | Host 先建立 pending；用户决策批准后 claim，spawn 前 consume；拒绝、过期、取消、篡改、上下文变化和二次消费均不启动 bwrap |
| git_write | 仅 workspace_write 基础下将 working_root 与 working_root/.git 放入有效策略；普通 standing 的 .git 仍只读；gitfile/linked worktree fail closed |
| 网络与 danger | 领域输入和 bwrap 双重拒绝，审批不能开放 network 或 danger_full_access |

## 2. 冻结事实与消费顺序

ExecutionRequest 仍从 ExecutionSnapshot、RuntimeScope、SandboxPolicy 与 ToolchainGrant 构造。timeout_seconds 只收窄本次执行，不改变 Snapshot；策略升级只通过已消费的精确审批进入同一次执行：

1. request_approval 写入绑定 command/cwd/scope/snapshot/policy/toolchain/run/attempt/tool_call/TTL 的 pending 审批。
2. 用户批准后 claim_shell_approval；无决策或拒绝不领取。
3. consume_shell_approval_for_spawn 在 bwrap 启动前完成最后复核并原子置为 consumed。
4. Store 复核 ExecutionRequest 时只接受 Snapshot 原策略，或与同 tool_call 的 consumed 审批 payload 完全一致的有效策略。

## 3. Git 挂载

- 普通 workspace_write：working_root 使用 --bind，.git 在其上以 --ro-bind 覆盖。
- git_write 单次批准：有效策略只额外包含 working_root/.git，bwrap 对该目录使用 --bind；其他 writable roots 一律拒绝。
- .git 为 symlink、gitfile 或 linked worktree 时在 spawn 前返回 sandbox_unrepresentable，不尝试改挂 gitdir。
- GIT_OPTIONAL_LOCKS=0 仍用于只读命令；写操作只由本次审批命令承担。

## 4. 测试证据

- tests/test_h3_host_shell.py 使用真实 bwrap 与真实 git：连续 standing 命令、standing .git 只读、单次 git_write、审批无决策/取消/过期/篡改/上下文变化/二次消费、gitfile fail closed、越权输入、Artifact 与 RunEvent 关联。
- tests/test_h3_execution_bwrap*.py 与 test_h3_toolchain_bwrap.py 覆盖既有 mount、网络、env、ToolchainGrant 和 bwrap 失败关闭回归。
- 审批仍由 tests/test_h3_shell_approval*.py 覆盖持久状态、TTL 与列/payload 一致性。

## 5. B2 接缝

Agent B2 只负责工具注册、模型参数到 ShellToolRequest、审批 UI/决策和结果投影；必须调用 HostShellExecutor 的 request_approval/execute，不得自行构造 ExecutionRequest、重解释 policy/roots/toolchain 或直接启动 bwrap。事件与 Artifact 继续使用同一 tool_call_id、execution_id 和 attempt_id。B1 不声称生产白名单开放或真实模型闭环。
