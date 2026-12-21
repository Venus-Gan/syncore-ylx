# H7 Spec：自动化、LSP 与 Headless

> 阶段：H7  
> 状态：accepted；未实施  
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)  
> 恢复边界：[ADR-0033](../../adr/0033-h4-recovery-control-evidence.md)
> 前置：H1–H6 的所有权、ExecutionSnapshot、依赖、审批与恢复契约稳定  
> 非目标：Kafka/Worker、隐式审批、第二套业务模型

## 1. 共同所有权与关联

所有自动化对象必须同时记录 owner_kind/owner_id。由执行产生的 Job、PTY、ScheduledTask 投递、Goal Round、工具与副作用同时携带 run_id/attempt_id（适用时）及 operation/trace 关联，不使用裸 owner_id 或只凭 parent_run_id 推导实际执行。

无人值守 ask_user=False 时，任何需要实时审批的动作拒绝或转待处理，不视为已经批准；后台、定时和 Headless 都复用 SandboxPolicy 与 ExecutionSnapshot。

## 2. BackgroundJob

```text
BackgroundJob
  id / owner_kind / owner_id / parent_run_id / parent_attempt_id
  kind / status / created_at / started_at / ended_at
  output_cursor / exit_result / error
```

状态为 queued/running/succeeded/failed/cancelled/interrupted；list/output/wait/cancel 按 owner_kind+owner_id 精确隔离。

- application/automation 拥有 start/list/output/wait/cancel 用例 interface，进程实现是 adapter。
- 进程内 Job 与持久 Run 不共用状态机；Host 重启后未完成 Job 标 interrupted。
- BackgroundJob 不因 H7 引入自动化而自动获得恢复能力；只有改由持久 Run 承载并满足 `policy_gated_automatic_resume` 全部证据时才可另行评审。
- 完成事件按 owner 的会话路由，包含 output_cursor 与终态，不伪造仍运行的进程。
- 取消覆盖后代并等待资源清理；不能确认副作用时进入 unknown/interrupted。

## 3. PTY

```text
PtySessionHandle
  session_id / generation / owner_kind / owner_id / attempt_id
```

- readiness/send/output cursor/resize/close/dispose 均校验 handle、owner 与 generation，防止旧 handle 操作新 session。
- 保留 cwd/env/子进程与有界输出，输出进入 OutputStore，资源关闭可等待。
- 首版不承诺 Host 重启后恢复 PTY；重启后明确 interrupted。
- 策略变化前关闭活动会话，新策略只用于新 RunAttempt。

## 4. ScheduledTask

```text
ScheduledTask
  id / owner_kind / owner_id / title / prompt / rrule / target
  requested_composition / approval_policy / sandbox_policy
  enabled / next_occurrence / last_receipt / created_at / updated_at
```

- target 支持 existing conversation、new_once、new，按产品需要逐类开放。
- existing conversation 使用投递时的 next_composition；每次投递创建独立 Run 和完全解析的 ExecutionSnapshot，不修改历史 Attempt。
- 每次投递是带幂等键的新用户意图，不把下一次 occurrence 伪装成旧 Run 的 Resume。
- 使用 IANA timezone，处理 DST gap/ambiguous；默认只补最新错过 occurrence，保存 scheduled_at 与幂等键。
- 同一目标已有活动 Run 时跳过或合并，不重复执行；已运行任务跳过 occurrence 不消耗运行预算。
- 暂停/恢复/删除/立即执行均有明确状态、审计和所有权检查。

## 5. Goal

- 每个 Conversation 最多一个 active Goal，记录 objective、phase、roundsStarted、maxGoalRounds 和 blockedReason。
- Goal continuation 是本地顺序 Round，不是 ScheduledTask；每个 Round 创建新 RunAttempt，并受 RunBudget 与 composition 约束。
- Goal 只有在可信断点、剩余预算、scope/config/policy、所有权和自动化策略均匹配，且无未知副作用或实时审批需求时，才可使用 `policy_gated_automatic_resume`；否则保持 interrupted 或 blocked，等待显式处理。
- 自动续跑不授予 Side Effect Replay；非幂等调用仍需显式对账与确认。
- 同一阻塞条件连续达到阈值后转 blocked，不无限自我续跑。
- 配置、参与者或依赖变化时不得修改旧 Attempt；新 Round 使用新的 ExecutionSnapshot。

## 6. LSP

application 只依赖只读 CodeNavigation interface：definition/references/implementation/hover。语言服务器是 adapter，文件、行列、URI、owner、attempt、超时与错误语义统一。

命令、扩展映射、子进程环境、cwd 和输出上限显式配置；未配置或崩溃返回 unavailable，可回退 grep/glob/read，但不把文本搜索冒充 LSP 结果。

## 7. Headless CLI

```text
ylx run [task] [--json] [--session-id ID] [--permission-mode MODE]
```

- 复用 application 创建 Conversation/Run/RunAttempt，不解析 Web DTO 或复制业务规则。
- 默认最终答案 stdout、诊断 stderr；--json 输出 NDJSON，事件包含 run_id/attempt_id/seq。
- 退出码映射 Run/Attempt 终态；工具返回成功不等于 Shell 内部退出码为 0，二者分别报告。
- --session-id 校验 cwd、所有权、RunComposition、权限与活动 Run，不跨作用域接管。
- 无实时审批通道时，approval_policy=never 的审批需求失败或转待处理。

## 8. SDK

Headless 稳定后提供 JSON-RPC/client：open/send/events/cancel/close。SDK 使用同一 application ports 与 Run/Attempt 模型，明确结构化错误、事件序号、重连、关闭和资源回收，不建立第二 runtime 或第二事实源。

## 9. 验收与追踪

- LH-AUTO-001：BackgroundJob/PTY 的 owner、generation、取消后代、输出、关闭与重启终态正确。
- LH-AUTO-002：ScheduledTask 的时区/DST、幂等、活动冲突、无人审批和 composition 快照通过。
- LH-AUTO-003：Goal 的预算、连续阻塞、Attempt 代次与终态一致；自动恢复只覆盖满足门禁的持久执行，BackgroundJob/PTY/ScheduledTask 的排除项保持有效。
- LH-LSP-001：真实只读导航、不可用与文本回退语义明确。
- LH-HEADLESS-001：文本/NDJSON、退出码、resume 校验、审批拒绝、SDK 与 Web 事实一致。
