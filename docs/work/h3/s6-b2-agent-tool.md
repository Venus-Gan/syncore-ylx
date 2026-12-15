# H3-S6 B2 · Agent Shell 工具与人类审批接线

> 状态：B2 已集成验收；基线 dfde7ab。
> [Issue #13](https://github.com/Venus-Gan/syncore-ylx/issues/13) · H3 = docs/specs/local-harness/h3-execution-sandbox.md
> 边界：默认关闭；生产 bash/execute 白名单与 \`ALLOWED_TOOL_NAMES\` 不变。真实模型与生产开放留给 #15。

## 1. Agent 最小工具

- 新工具 \`shell\` 只暴露 command、description、workdir、timeout_ms、sandbox_permissions、justification。
- 所有调用先经 \`ShellToolRequest.from_model_arguments\`；decision、expected_action_hash、env、roots、policy、snapshot 等字段被拒绝。
- 工具只在 \`RuntimeRequest.allow_shell=True\` 时注册；生产 \`from_run\` 保持 False，ChatRequest 的 allowed_tools 也不含 shell。
- standing 命令可直接连续执行。升级命令创建 pending shell approval，通过 LangGraph \`interrupt\` 暂停；恢复后只消费已 claimed 审批。

## 2. 人类审批接线

- \`shell_approvals\` 投影为现有 \`ApprovalDTO\`：action/tool_name=shell、按已定义模式脱敏的 command_display、action_hash、expires_at、tool_call_id。
- 快照与 \`approval.required\` SSE 优先返回 shell 投影；旧 Approval 无 shell 行时保持原行为。
- \`POST /api/workbench/runs/{id}/approval\` 检测 pending shell approval：
  - 只接受 approve/reject；
  - 必须携带 expected_action_hash；
  - `RunCommands.approve` 经 application 拥有的 `ShellApprovalDecisions` port 复核当前 Attempt/Snapshot/context 并 claim 或 cancel；
  - 再由通用 Approval 恢复 Run；路由不再直接持有 Store。
- 前端沿用现有 ApprovalCard，完整命令通过 parameters.command_display 显示；无布局或样式变化。OpenAPI/TS 仅新增可选 \`tool_call_id\`。

## 3. 工具结果

只返回 exit_code、timed_out、cancelled、unknown_side_effects、output_limit_reached、output_truncated、sandbox、stdout_preview、stderr_preview、artifact_ids、spool_errors 与稳定 error。preview 会替换 workspace/runtime 根为占位符；脱敏覆盖已定义敏感模式（URL userinfo/token-only、认证头、CLI 参数、常见 token/Bearer 等），不声称识别所有格式。模型不得传入秘密，工具结果不返回 Host 路径或原始秘密。

## 4. 验证

- Agent 参数越权、standing 连续调用、升级人类批准、模型自我批准拒绝、人类拒绝、路由 expected_action_hash 校验；后端全量 817 项通过。
- 真实 bwrap、审批/persistence、Artifact/RunEvent、快照投影与生产白名单不变；前端 147 项、契约 30 项、typecheck 与生成一致性通过。
- 旧 Approval 路由无 shell 行时行为不变；前端生成类型通过。

## 5. 未完成边界

未接真实模型、未做 #14 ChangeSet、未开放生产 bash/execute 或 shell allowlist。真实模型采样、生产审批体验和开放决策属于 #15。