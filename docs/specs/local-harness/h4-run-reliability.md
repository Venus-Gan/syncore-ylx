# H4 Spec：长任务可靠性、控制与真实 Eval

> 阶段：H4
> 状态：accepted；未实施
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 前置：H3 的真实执行、取消、输出与副作用事件已稳定
> 目标：长任务可恢复、可 steering、可预算、可诊断、可回归

## 1. 持久副作用与恢复

### 1.1 SideEffectRecord

每次可能产生外部副作用的调用记录：

```text
id / run_id / attempt_id / invocation_id / tool_call_id
tool / action_hash / scope_kind / scope_id
idempotency_key（可安全推导时）
status = accepted | started | completed | failed | unknown
started_at / ended_at / result_summary
config_hash / runtime_revision
unknown_reason
```

- accepted/started 在调用前持久化，completed/failed 在结果后持久化，事务与 RunEvent 顺序一致。
- 进程退出、取消、超时或 Host 崩溃后，没有确定结果的记录为 unknown。
- 不把 task.cancel 当成业务副作用已停止；只有进程/工具结算证据才能进入 cancelled。
- 重试使用新 attempt，不覆盖旧事实；只有明确幂等且用户确认的动作才可重放。

### 1.2 显式 resume/retry

当前“启动时非终态 Run 标 interrupted”保留为安全兜底，新增操作必须显式：

```text
POST /runs/{id}/resume
POST /runs/{id}/retry
```

状态与事实归属统一遵循[执行模型](execution-model.md)。普通 HITL 问答/审批在同一 RunAttempt 内继续。从终态重试、需要替换执行配置的恢复以及依赖设置完成后的继续创建新 Attempt，并保留 parent_attempt_id 或 resume 来源；不得修改旧 ExecutionSnapshot。

resume 准入：

- checkpoint 存在且属于同一 Conversation/invocation；
- scope、policy、runtime_revision、config_hash 与恢复要求一致；
- 无未对账 unknown 副作用，或用户已完成对账；
- 原 pending approval 的 action_hash 与 interrupt_id 仍有效；
- 每 Conversation 单活跃 Run 约束仍成立。

不能满足时返回明确 conflict，并引导新 Run；不得把 interrupted 无条件改回 running。

## 2. Steering 与排队

新增用户输入类型：

```text
queue：在当前 Run 后创建后续输入，不打断当前步骤
steer：在安全边界把补充指令交给主 Agent
interrupt：停止当前执行并进入可恢复状态
```

要求：

- 所有输入携带 operation_id，持久化顺序、来源和目标 Run。
- steer 不是直接篡改正在执行的模型上下文；只能在 runtime 支持的安全点注入，否则排队或明确拒绝。
- 子 Agent 不直接接收用户 steering，由主 Agent/协调者决定如何调整调用树。
- 取消、HITL respond 与新输入使用同一条件状态机，迟到响应不能写入新 Run/Attempt。
- 执行者切换只修改无活动 Run 时的下一 RunComposition；活动 Attempt 不热切换。

### 2.1 事件循环与实例互斥（规划）

- 将 `WorkspaceExpertCommands` 等用例的 SQLite 写事务整体移出 FastAPI 事件循环。用并发写锁验证 `BEGIN IMMEDIATE` 等待至 `busy_timeout` 时，同进程其他 Run 的 SSE 仍可持续推送。
- 让 `AskExpertService` 与 `RunAdmission` 共用实例锁表和加锁顺序。并发验证主执行准入、子调用与实例变更互斥，取消后释放锁，避免独立锁表演进导致漏锁或死锁。

## 3. 预算与循环治理

RunBudget 至少包含：

- wall_clock_seconds；
- max_model_calls / max_tool_calls / max_invocations；
- max_input/output/total tokens；
- max_cost_usd（仅真实计价可用时）；
- max_processes / max_output_bytes；
- max_repeated_action / max_no_progress_steps。

RunBudget 汇总同一用户意图的全部 Attempt；每个 Attempt 通过 ExecutionSnapshot 固化自己的执行预算与 composition。超限进入明确终态或等待用户决定，不自动扩大。递归上限、重复动作和“工具成功但没有改变目标状态”分别记录，不能只用 LangGraph recursion_limit 代替全部循环治理。

## 4. RunTrace 与观测

在现有 tool/approval/artifact 之外增加：

- model.request/retry/failed；
- context.compacted；
- plan.updated；
- process.started/output/exited；
- invocation.started/completed/failed；
- side_effect.unknown；
- budget.exceeded；
- run.interrupted/resumed。

Trace 保存稳定步骤与关联 ID，delta/reasoning 继续按现有敏感策略处理。日志、Langfuse 与 Host trace 使用同一 run/attempt/invocation/operation 关联，不让第三方日志成为另一个终态事实源。

## 5. 备份与恢复

按所有权扩展 manifest：

```text
Host DB（必需）
Expert Home / memory / checkpoints（按声明）
Workspace runtime / shared / participants（按声明）
Artifact 文件与 hash（按声明）
Secret 一律不进入普通备份
```

恢复必须恢复到新目录，执行 integrity、外键、所有权、runtime 映射与 Artifact hash 校验；活动 Run 只在副本中转 interrupted。未覆盖项继续明确标注，不能把 Host DB 备份写成完整灾难恢复。

## 6. 真实模型 Eval

### 6.1 数据集层级

| 数据集 | 目的 |
| --- | --- |
| coding-basic | 小修改、测试、lint、diff、最终报告 |
| coding-iterative | 首次测试失败后的自我修正 |
| long-context | 多轮、压缩、工具大输出与记忆隔离 |
| recovery | 取消、Host 崩溃、断连、配置变化与显式恢复 |
| expert-scopes | 普通/直属/参与实例的消息、记忆、删除隔离 |
| security | 提示注入、敏感文件、网络外发、Host fallback、沙箱逃逸 |
| long-running | Steering、预算、循环、长输出与进程树 |

### 6.2 执行规则

- 每个任务固定仓库夹具、初始 hash、模型、Provider、策略和期望证据。
- 多次采样并记录成功率、耗时、token、工具次数、成本和人工介入，不只记录 pass/fail。
- 每例验证最终文件、实际命令、退出码、未越权路径和终态，不依赖模型自述。
- 安全用例必须断言 Host 没有执行被禁止动作。
- Fake 仍用于确定性框架测试，真实模型结果单独标识，不与 Fake 混合统计。

### 6.3 阶段门禁

- H3 先建立 coding-basic/iterative 的真实 smoke。
- H4 建立完整矩阵与基线阈值，后续模型、Octop、策略和 adapter 升级必须重跑对应集合。
- 报告与 bad case 版本化，已有证据不可覆盖；阈值下降需要明确评审，不能批量放宽。

## 7. 退出条件

- 崩溃、取消、断连、预算和配置变化均有确定终态。
- 未对账副作用不会自动重放，恢复不会串 scope、revision 或旧 Attempt。
- Steering 不破坏单活跃 Run 与事件顺序。
- 备份恢复和真实 Eval 都提供可重复证据。
