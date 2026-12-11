# 本地执行模型：RunComposition、Run、RunAttempt 与 ExecutionSnapshot

> 文档性质：跨阶段执行契约  
> 状态：accepted；RunAttempt、ExecutionSnapshot、AgentInvocation 基础与执行事实关联已由 0021 实现，Conversation.next_composition 可编辑草稿已由 0022 实现；WorkspaceExpert 作为下一 Run/Attempt 主执行者的执行切换已由 F06/0026 实现，请求级 RunComposition、Snapshot 参与者投影与 `run.composition_selected` 事件已由 F09/0027 实现，完整 system prompt/prompt_hash 冻结已由 F10/0028 实现；SetupRequest、依赖解析与完整恢复/预算语义仍未实施
> 适用范围：H1–H8、Web、Headless、自动化、事件与观测  
> 上级决策：[ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md)

## 1. 对象职责

| 对象 | 可变性 | 拥有的语义 |
| --- | --- | --- |
| Conversation.next_composition | 可编辑草稿 | 下一次用户意图希望使用的主执行者、参与者或团队；只在无活动 Run 时修改 |
| RunComposition | 请求级组合 | 某次 Run 请求的执行者、实例 revision、预算与授权意图 |
| Run | 有生命周期的用户意图 | 用户输入、composition、Attempts、SetupRequests、整体预算与汇总状态 |
| ExecutionSnapshot | 不可变 | 完全解析后的 scope、模型、策略、能力、runtime_revision、依赖代次、config_hash 与完整 system prompt/prompt_hash |
| RunAttempt | 有生命周期的具体执行 | 引用唯一 ExecutionSnapshot，承载一次实际模型/工具执行及其事实 |

RunComposition 表达“准备这样执行”，ExecutionSnapshot 表达“这次 Attempt 实际按什么执行”。RunAttempt 不同时携带另一份可冲突的 policy、capability 或 scope 副本。

## 2. 状态机

### 2.1 RunAttempt

```text
pending → running → succeeded
                 ├─→ failed
                 ├─→ cancelled
                 └─→ interrupted
pending/running/waiting_for_approval → cancelled（资源结算后）
running ⇄ waiting_for_approval（普通 HITL，仍在同一 Attempt）
```

- Attempt 只有一个 ExecutionSnapshot，普通问答或审批不改变它。
- 从终态重试、需要替换执行配置的恢复、依赖设置完成后的继续均创建新 Attempt。
- Attempt 的 interrupted 必须带稳定 reason，例如 host_restart、dependency_required 或 unknown_side_effects。

### 2.2 Run

Run 的展示与操作状态由 Attempt、HITL 和 SetupRequest 汇总，不允许路由或 UI 任意直接改写：

- 有活动 Attempt 时，映射其 pending/running/waiting_for_approval 等状态。
- 有待处理 SetupRequest 时，Run 为 needs_setup。
- 所有 Attempt 与 SetupRequest 结算后，Run 按实际结果进入 succeeded、failed、cancelled 或 interrupted。
- 取消 Run 必须结算当前 Attempt、Invocation 树、进程和未知副作用，不能只取消内存任务。

## 3. 依赖设置与恢复

### 3.1 必需依赖预检失败

Run 可以进入 needs_setup 而不创建 Attempt。用户完成审查、安装和授权后，创建第一个 Attempt。

### 3.2 执行中途发现依赖问题

1. 在安全点暂停并保存 checkpoint。
2. 结算进程与副作用；旧 Attempt 进入 interrupted(dependency_required)，不伪装为模型失败或成功。
3. Run 进入 needs_setup，旧 ExecutionSnapshot 不变。
4. 设置完成后创建新 Attempt，并记录 parent_attempt_id 或 resume 来源。
5. 非幂等副作用不因新 Attempt 自动重放。

用户拒绝依赖时，可选依赖只有经明确降级才能继续；必需依赖导致 Run 失败或取消，不能静默跳过。

## 4. 事实与关联 ID

| 事实 | 主要关联 | 补充规则 |
| --- | --- | --- |
| 用户意图与 RunComposition | Conversation、Run | Run 保留请求级组合 |
| Approval、AgentInvocation、Process、SideEffectRecord | Run、RunAttempt | 必须带 attempt_id，不能只靠 run_id 推导 |
| Artifact | Workspace 或 Expert | 同时保留产生它的 run_id、attempt_id |
| MemoryCommit | Expert 或 Workspace | 记录来源 Conversation/Run/Attempt 与提交者 |
| RunBudget | Run | 汇总全部 Attempt；Attempt 另有自己的执行上限 |
| RunEvent | Run | seq 跨 Attempt 单调递增，payload 带 attempt_id |
| Trace/日志 | operation/request/trace/run/attempt/invocation | 按适用层级传播并脱敏 |

SSE 断线重连沿用 Run 的事件序号；新 Attempt 不复用旧 Attempt 的序号或审批 ID。

## 5. Interface 放置与消费

- domain 定义上述值对象、状态与合法迁移。
- application/runs 拥有创建、切换、设置、恢复和取消的用例 interface。
- application/dependencies 在 Attempt 创建前生成 ExecutionSnapshot 的依赖部分。
- runtime/execution/integration 只消费 ExecutionSnapshot 或其明确子视图，不反查 Conversation 或当前配置。
- API/Headless 展示 Run 与 Attempt 两层事实，兼容 DTO 可保留旧字段，但不得隐藏真实 Attempt 身份。

## 6. 验收要求

- LH-EXEC-001：Attempt 只有一个 ExecutionSnapshot，policy/capability 没有第二事实源。
- LH-EXEC-002：普通 HITL、依赖设置、重试与恢复的状态转换符合本规范。
- LH-EXEC-003：所有执行事实与 SSE/日志关联正确的 attempt_id，Run 事件序号连续。
- LH-EXEC-004：切换只影响后续 Attempt，活动 Attempt 与历史快照不变。
- LH-EXEC-005：取消、崩溃和依赖设置不会自动重放未知副作用。
