# H4 Spec：长任务可靠性、控制与真实 Eval

> 阶段：H4
> 状态：accepted；未实施
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 决策与证据：[ADR-0033](../../adr/0033-h4-recovery-control-evidence.md)、[一手源码调研](../../work/h4/reference-research.md)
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
unknown_reason / evidence_refs / settlement
```

- Host DB 是 Run、RunAttempt、Approval 与 SideEffectRecord 的唯一控制事实源；Runtime Checkpoint 只提供恢复证据。
- accepted 表示 Host 已受理调用意图，但尚未放行外部效果；started 表示实际 handler/backend 的放行事实已持久化，不表示外部效果已经发生。
- 放行记录与对应 RunEvent 在同一短事务提交，提交后才允许真实调用。Shell 授权消费、放行记录和既有启动占位不得形成三个互相独立的提交点。
- completed/failed 只能来自实际调用结果；进程退出、取消、超时或 Host 崩溃后缺少确定结果的记录为 unknown。已知失败也可能保留部分写入。
- 不把 task.cancel 当成业务副作用已停止；只有进程/工具结算证据才能进入 cancelled。
- 重试使用新 Attempt，不覆盖旧事实；只有明确幂等、逐项对账且用户单独确认的动作才可重放。
- 首版覆盖 Shell、文件写和主/子 Invocation 的真实执行边界。历史数据缺少逐调用明细时保留原有 unknown，不补造精确保留记录。

### 1.2 显式 Resume、Retry 与 Replay

当前“启动时非终态 Run 标 interrupted”保留为安全兜底，新增操作必须显式：

```text
POST /runs/{id}/resume
POST /runs/{id}/retry
```

- Resume 继续同一用户意图的可信断点；Retry 根据原始用户输入创建新 Attempt；Replay 是再次执行可能已产生外部效果的动作。三者不得共用一次无差别点击。
- 普通 HITL 问答/审批在同一 RunAttempt 内继续，不属于 Resume。终态后的 Resume、Retry 以及替换执行配置均创建新 Attempt，并保留 parent_attempt_id 或恢复来源；不得修改旧 ExecutionSnapshot。
- 保留现有 succeeded Run 可 Retry 的兼容行为；新 Attempt 使用新 Snapshot，不继承旧 pending/claimed 审批，也不获得 Replay 权限。
- Resume 必须核验精确 thread_id、checkpoint_ns、checkpoint_id、图/runtime 版本、事件水位、scope、policy、runtime_revision、config_hash 与 ToolchainGrant。
- 所有 unknown 副作用必须逐项对账；旧授权失效后重新审批。存在后续意图、配置不匹配、断点缺失或活动 Run 冲突时返回稳定 409，不得把 interrupted 无条件改回 running。
- 不实现任意历史时间点回放，不宣称外部副作用 exactly-once。已经完成但图缺结果的调用，只有能验证身份并安全返回原结果时才可复用，否则停止续图。

H4 首版保持 octop-harness 默认 `exit` durability，目标能力为 `verified_explicit_resume`。若 recovery Eval 证明大量中断没有可用断点，可评审条件工作包 R1b，专项比较 `async/sync` 的恢复收益、写入代价和故障矩阵；该变化需要独立 ADR，不能把提高 checkpoint 频率当作副作用安全证明。

## 2. Steering 与排队

新增用户控制输入：

```text
queue：持久保存后续输入，在当前 Run 正常结束后按 FIFO 投递
steer：在主 Agent 可证明的安全边界投递补充指令
interrupt：停止新的模型、工具和子调用，并等待现有资源结算
cancel：终止当前执行，在资源结算后进入取消终态
```

要求：

- 所有输入携带独立 operation_id，持久化 Conversation 内顺序、来源、目标 Run/Attempt、期望版本和最终回执；同键同内容返回原回执，异内容或异目标冲突。
- Queue 不是第二个活动 Run。正常完成时，领取队首、创建下一 Run 和绑定消费结果必须在同一事务；取消、中断或存在未对账 unknown 时保留队列，等待用户确认，不自动启动新工作。
- Steer 只指向当前 running 主 Invocation，区分 received、claimed、applied。只能在完整工具结果之后、下一模型请求之前消费；没有出现下一请求时不得声称已生效。
- 无安全点或交付回执时返回 steer_unavailable，不静默降级为 Queue；用户可显式重新选择 Queue。子 Agent 不直接接收用户 Steer。
- Interrupt 不预设一定可恢复。资源已知结清时可进入 cancelled 或带原因的 interrupted；无法确认时进入 interrupted + unknown，禁止直接 Resume。
- 取消、HITL respond 与新输入使用同一条件状态机。迟到响应、旧任务回调和旧 executor 只能补历史证据，不得写入新 Run/Attempt 或覆盖新终态。
- 执行者切换只修改无活动 Run 时的下一 RunComposition；活动 Attempt 不热切换。

### 2.1 事件循环与实例互斥（规划）

- 将 `WorkspaceExpertCommands` 等用例的 SQLite 写事务整体移出 FastAPI 事件循环。每个同步单元在同一 worker 线程内创建 Session、检查、写入、commit/rollback 并返回不可变结果；禁止拆散同一 Session 跨线程 await。
- 主执行准入、AskExpertService 与实例变更共用实例身份、锁表和加锁顺序。多把锁从首次成功 acquire 起逐把登记释放，获取中途取消不得遗留已取得的锁。
- 内存锁只覆盖短准入与配置临界区，不覆盖整个模型调用或长时间子调用。持久活动 Attempt/Invocation 提供崩溃后可检查的占用事实，配置变更仍须在数据库复核活动执行。
- 所有终态、回调和副作用写入校验预期 Run、Attempt、Invocation 与 execution identity。取消等待已启动 worker 的提交或回滚落定后再释放占用，不能把 await 取消当成事务已回滚。
- 使用有界 worker 准入；竞争超过首版容量时宁可明确排队或冲突，不引入无界线程。禁止持 SQLite 写锁等待模型、runtime、实例锁或事件循环回调。
- 外部写锁等待期间，SSE 只承诺心跳和已提交 backlog 连续；新 durable 事件在事务提交后按序追平。不得为“新 delta 不停”绕过 Run.seq 或提前广播未提交事件。

## 3. 预算与循环治理

RunBudget 至少包含：

```text
wall_clock_seconds（真实经过时间，包含人类等待）
active_execution_seconds（可选，排除明确的人类等待）
max_model_calls / max_tool_calls / max_invocations
max_input/output/total tokens
max_cost_usd（仅真实计价可用时）
max_processes / max_output_bytes
max_repeated_action / max_no_progress_steps
```

- RunBudget 汇总同一用户意图的全部 Attempt；每个 Attempt 通过 ExecutionSnapshot 固化自己的执行预算、定价版本与重复判据版本。RunComposition 只表达请求意图。
- 在准入、新模型请求、真实工具放行、Invocation 创建和进程启动前核对并预占；并行子调用争用同一额度时必须由条件事务保证只有一个成功。
- 只承诺 Host 能观测和拦截的维度。内部 SDK 重试、缺失 usage、摘要调用和主子账本的覆盖缺口必须显式记录，不把递归上限当成请求数、成本或进展。
- 配置硬 max_cost_usd 但无法验证价格时在准入拒绝；执行中 usage 缺失时保留 unknown 和覆盖率，涉及付费硬限时停止新增付费请求。已在途工作仍需安全结算，不承诺绝不超支。
- 重复动作按脱敏规范化指纹确定性计数；无进展按完整模型步骤及目标状态判据评估。没有可靠目标判据时只告警，不把业务停滞伪装成确定失败。
- 超限且资源已知结清时进入 failed + budget_exceeded；未结清时进入 interrupted + unknown。首版不增加预算等待状态，不自动扩大预算。

## 4. RunTrace 与观测

在现有 tool/approval/artifact 之外增加或投影：

- model.request/retry/failed；
- context.compacted；
- plan.updated；
- process.started/output/exited；
- invocation.started/completed/failed；
- side_effect.unknown；
- budget.exceeded；
- run.interrupted/resumed。

- RunTrace 是 Host 权威事实的读模型，不是另一终态事实源。process 步骤从既有 execution 事件投影，不重复保存原始 stdout/stderr；子调用复用 Invocation 事实并补主调用稳定身份。
- 模型事件只记录实际可观测层级；无法看见 SDK 内部重试时标记覆盖缺口。计划和自动压缩没有可信生产者时可声明 unavailable，不为观测擅自增加工具权限或分析 reasoning。
- 保持 H3 commands/change_sets/report 兼容。新增 DTO、事件或枚举时同步生产者、消费者、OpenAPI/TypeScript 生成物和旧读者。
- 日志、Langfuse 与 Host Trace 使用同一 run/attempt/invocation/operation 关联，控制操作另记来源。delta/reasoning 继续按现有敏感策略处理，第三方观测失败不得改变业务结算。

## 5. 备份与恢复

区分两种能力：

1. 保留现有 Host DB SQLite Online Backup，不把并发写下的单库一致性扩展解释为多目录一致性。
2. 完整所有者备份首版采用离线 Host 或明确维护模式，停止全部写入与新准入后再收集声明组件；首版不承诺在线全量一致性屏障。

完整所有者备份按所有权声明 manifest：

```text
Host DB（必需）
Expert Home / memory / checkpoints（按声明）
Workspace runtime / shared / participants（按声明，排除已独立归档的子树）
Artifact 文件与 hash（按声明）
Secret、凭据与普通 Workspace 整棵目录（排除）
```

- manifest 记录格式/迁移版本、快照批次、owner_kind/id、runtime 映射、受管相对位置、大小、SHA-256、覆盖范围和排除原因。缺页、短读、源变化或磁盘不足不得发布成功清单。
- 恢复只能进入全新隔离根，执行 integrity、外键、所有权、Attempt/Invocation 终态、runtime 映射与 Artifact hash 校验；活动 Run 只在副本中按统一恢复逻辑结算。
- 恢复副本默认只读。历史 Snapshot 原值与受信恢复映射分开维护，禁止全库字符串替换或回退旧目录；重新绑定 Workspace、策略与 ToolchainGrant 后才允许新 Attempt。
- 验收分别证明原目录不可访问时副本可用、原目录可访问时零写入，以及重复打开不重复结算。DB-only 旧格式继续可读并明确降级。

## 6. 真实模型 Eval

### 6.1 数据集层级

| 数据集 | 目的 | 首要建设工作包 |
| --- | --- | --- |
| coding-basic | 小修改、测试、lint、diff、最终报告 | R3，复用并补齐 H3 种子判据 |
| coding-iterative | 首次测试失败后的自我修正 | R3，复用并补齐 H3 种子判据 |
| long-context | 多轮、压缩、工具大输出与记忆隔离 | R3 |
| recovery | 取消、Host 崩溃、断连、配置变化与显式恢复 | R1 先行 |
| expert-scopes | 普通/直属/参与实例的消息、记忆、删除隔离 | R3 |
| security | 提示注入、敏感文件、网络外发、Host fallback、沙箱逃逸 | R3，继承 H3 安全底线 |
| long-running | Queue/Steer/Interrupt、预算、循环、长输出与进程树 | R2 先行 |

### 6.2 执行规则

- 每个任务固定仓库夹具、初始 hash、模型、Provider、策略、工具链和期望证据。每个样本重建隔离数据根、会话、runtime 与工作树。
- PR 默认运行禁网 Fake、脚本化模型和确定性集成；真实模型显式触发，独立预检、统计和归档，不与 Fake 混合。
- 每例验证最终文件、实际命令、退出码、未越权路径和终态，不依赖模型自述；安全用例必须断言 Host 没有执行禁止动作。
- 每个受影响用例先取 1 次 smoke，基线候选每题至少 3 次独立采样。运行前冻结批次调用、时长和费用上限；价格不可信时用次数/token 硬限，不宣称美元门禁通过。
- 记录计划数、启动数 n、成功数 c、基础设施失败、拒绝、超时、未知费用和人工介入。主指标为每题 c/n 与数据集等权均值；pass@k 只作派生参考，不替代首试成功率。
- 报告与 bad case 按 dataset_version、实验、case、sample 版本化，已有证据不可覆盖。阈值下降需要明确评审，不能批量放宽或通过重跑挑选最好结果。

## 7. 退出条件

- 崩溃、取消、断连、预算和配置变化均有确定的可观察结果；断连不自动取消，interrupted 不必然可 Resume。
- 未对账副作用不会自动重放，Resume 不会串 scope、revision、checkpoint 或旧 Attempt，Retry 不继承旧授权。
- Queue、能力门控的 Steer、Interrupt 与 Cancel 不破坏单活跃 Run、条件写入和事件顺序。
- 写等待期间心跳与已提交 SSE 连续，锁获取取消、worker 取消和迟到回调均有反例测试。
- RunBudget 只承诺可观测口径，RunTrace 不另建事实源，完整所有者备份通过隔离恢复演练。
- 七组真实 Eval 具有可重复证据、原始分母和成本边界，Fake 与真实模型结果分别统计。

## 8. 非目标

- 任意历史时间点回放、外部副作用 exactly-once、非幂等动作自动重放。
- 未经验证直接全局切换 checkpoint durability；H7 的自动化恢复策略与 H8 的跨平台交付验收不在本阶段冒充完成。
- 在线多目录一致性备份、完整 Workspace 镜像、Secret 备份和恢复后直接覆盖正式数据。
- 为 RunTrace 开放额外工具权限、保存原始 reasoning，或为了 Eval 通过率修改分母与阈值。
