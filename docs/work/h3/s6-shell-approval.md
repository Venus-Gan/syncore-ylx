# H3-S6 阶段 A：最小 Shell 输入与精确一次性升级审批

> 状态：阶段 A 实现完成，定向测试通过，待 Lead 验收；未接 Agent、未执行真实 Shell、未开放生产白名单。
> 事实源：Issue #13、[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)、[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。
> 关系：阶段 A 只冻结工具输入与审批 seam；B 阶段才接 execution adapter、事件、Artifact 和真实 Agent 调用。

## 1. 范围与接缝

阶段 A 新增两个纯领域事实和一个持久化聚合：

| seam | 位置 | 作用 |
| --- | --- | --- |
| 模型输入 | domain/shell.py 的 ShellToolRequest | 只接受 command、description、相对 workdir、timeout_ms、sandbox_permissions、justification；拒绝任何 Host 上下文字段 |
| 精确审批 | domain/shell.py 的 ShellApprovalRequest | 规范化 payload、command_sha256、policy/snapshot/grant/scope/run/attempt/tool_call 绑定与 TTL |
| 一次性状态 | shell_approvals 表与 ShellApprovalRepository | pending → claimed → consumed；claim 与 spawn 前都重新复核 |
| Store facade | WorkbenchStore.create/claim/consume_shell_approval | 为未来 Shell adapter 提供唯一消费入口；不启动进程 |

模型不能传 env、roots、snapshot、policy、hash 或 action 参数；这些只能由 Host 从 ShellToolContext 注入。standing sandbox 内的普通命令不创建审批。workspace_write 只能从 read_only 升级；git_write 以 workspace_write 为基础并仅对精确命令生效。network 与 danger_full_access 一律拒绝。

## 2. 生产者、消费者与兼容

| 事实 | 生产者 | 直接消费者 | 迁移/兼容 |
| --- | --- | --- | --- |
| ShellToolRequest | 未来 Agent 工具适配器 | Store 输入校验、future execution adapter | 纯领域，无 DB/API 变化 |
| ShellApprovalRequest | Store.create_shell_approval | shell_approvals.action_payload/action_hash | payload 保存完整脱敏 command_display；敏感调用整段 [redacted]；旧库无行 |
| shell_approvals | Store.create_shell_approval | Store.claim/consume；Conversation/Workspace/Expert 删除；备份/恢复 | 0032 新增表；旧库为空，不生成 pending 授权；pending/claimed 行拒绝降级，cancelled 不阻塞 |
| Store 审批方法 | 未来 Agent 工具循环 | 未来 B 阶段 spawn 入口 | 无 HTTP/OpenAPI/TypeScript 契约变化 |

已同步的删除与恢复消费者：conversations.py、workspaces.py、persistence/expert_service.py 在删除 owner 前清理本表；backup.py 在 0032 后要求该表并随活动 Run 恢复取消 pending/claimed 审批。

## 3. 不变量

- action_hash 由规范化 payload 重算，绑定 command/cwd/scope/snapshot/policy/toolchain/run/attempt/tool_call/TTL；payload 保留完整脱敏 command_display 与 command_sha256，长命令不得截断到不可审阅。
- claim 仅允许 pending；spawn 仅允许 claimed；两者均复核活动 Attempt、冻结 Snapshot、policy、toolchain grant、过期时间与 action_hash。
- 篡改、过期、二次 claim、二次 spawn、终态 Run、上下文变化均拒绝；不存在命令前缀、已有命令复用或永久 session 授权。
- .git 写需要显式 git_write 策略和每个 tool_call 的审批；网络和 danger 不因普通审批开放。
- domain/policy.py 的 bash/execute 生产白名单保持 disabled；阶段 A 不注册工具，也不启动真实 Shell。

## 4. 测试与验收证据

- tests/test_h3_shell_approval.py：模型字段白名单、相对 workdir、timeout 上限、network/danger 拒绝、workspace_write/git_write 语义、action_hash 全字段绑定；复审补 AWS_SECRET_ACCESS_KEY、Cookie、URL userinfo、CLI --api-key/--password、Bearer、前后缀键名，以及 curl -u/--user、sshpass -p、mysql -p 的整段脱敏回归。
- tests/test_h3_shell_approval_persistence.py：一次性 claim/consume、重复领取、篡改 payload、过期状态；复审补 cancelling 与四类终态下 create/claim/consume 全拒绝、领取后过期、cwd/snapshot/grant/policy 变化拒绝、expires_at 列/payload 精确一致（含重算 hash）、cancelled 行降级、Workspace/Expert 删除清理、0032 索引与空 pending 行断言。
- 定向回归同时覆盖 loop 取消与 failed/interrupted 终态取消、备份恢复取消审批、现有 HITL Approval、spool 生命周期、Toolchain Snapshot、H1 Shell disabled 与 H2 Attempt 回填。

## 5. 后续 B 阶段接缝

B 阶段必须在真实 spawn 前调用 consume_shell_approval_for_spawn，把返回的已验证 payload 交给 execution adapter；不得在 adapter 内重新解释 command、policy、roots 或 toolchain。事件必须继续使用同一 tool_call_id。阶段 A 不声称真实 Shell 编码闭环或生产可用。