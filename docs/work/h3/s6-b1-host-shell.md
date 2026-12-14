# H3-S6 B1：Host Shell 执行器与真实 standing sandbox

> 状态：B1 实现与真实 bwrap 定向验证完成，待 Lead 验收；未接 Agent/模型，生产 bash/execute 白名单仍关闭。
> 事实源：Issue #13、[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)、[S6-A](s6-shell-approval.md)。

## 1. 范围与接缝

B1 新增 Host 侧一次性执行编排 [host_shell.py](../../../app/backend/src/composition/host_shell.py)，不注册 Agent 工具，不修改生产白名单。backend 由冻结 ToolchainGrant 工厂构造，并强制返回的 manifest hash 与 Snapshot 相等，调用方不能另换 grant：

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
2. 独立 approve 方法只 claim，不执行；pending 直接 execute 拒绝。reject 对 pending/claimed 都持久化 cancelled，后续 execute 不再启动。
3. execute 只接受 claimed 审批；冻结 grant 与 backend 工厂返回的 manifest hash 一致后，在 spawn 前 consume。
4. Store 复核 ExecutionRequest 时只接受 Snapshot 原策略，或与同 tool_call 的 consumed 审批 payload 完全一致的有效策略；runtime_home、config_hash 与 env allowlist 也在 claim/consume 前校验。

## 3. Git 挂载

- 普通 workspace_write：working_root 使用 --bind，.git 在其上以 --ro-bind 覆盖。
- git_write 单次批准：有效策略只额外包含 working_root/.git，bwrap 对该目录使用 --bind；其他 writable roots 一律拒绝。
- .git 为 symlink、gitfile 或 linked worktree 时在 spawn 前返回 sandbox_unrepresentable，不尝试改挂 gitdir。
- GIT_OPTIONAL_LOCKS=0 仍用于只读命令；写操作只由本次审批命令承担。

## 4. 测试证据

- tests/test_h3_host_shell.py 使用真实 bwrap 与真实 git：连续 standing 命令、standing .git 只读、单次 git_write、pending/claimed 拒绝、取消/过期/篡改/上下文变化/二次消费、toolchain A/B hash 不一致、gitfile fail closed、越权输入、Artifact 与 RunEvent ID 集合关联。
- tests/test_h3_shell_approval*.py 覆盖完整脱敏 command_display、runtime_home/config_hash 漂移、env allowlist、持久状态、TTL 与列/payload 一致性。
- tests/test_h3_request_timeout.py 与 bwrap/toolchain 回归覆盖 Fake/真实 adapter 的请求级短超时、mount、网络、env 和失败关闭。

## 5. B2 接缝

Agent B2 只负责工具注册、模型参数到 ShellToolRequest、结果投影；必须调用 HostShellExecutor 的 request_approval/execute，不得自行构造 ExecutionRequest、重解释 policy/roots/toolchain 或直接启动 bwrap。事件与 Artifact 继续使用同一 tool_call_id、execution_id 和 attempt_id。

approve/reject 只能来自真实人类 UI/HTTP 决策，并绑定当前 approval 的 request/context/action_hash；模型输出、工具参数或 Agent 循环不得映射到这两个方法。B1 不注册 Agent，不声称生产白名单开放或真实模型闭环。
