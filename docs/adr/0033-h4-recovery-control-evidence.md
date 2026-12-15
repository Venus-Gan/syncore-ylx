# ADR-0033：H4 采用门禁式显式恢复与统一控制事实

> ID：ADR-0033  
> 状态：accepted  
> 范围：agent-workbench、execution、contracts、observability  
> 日期：2026-12-15  
> Supersedes：无  
> Superseded by：无

## 背景与问题

H3 已交付 Linux 沙箱内 Shell、精确升级审批、持久执行事件和 ChangeSet，但 H4 的恢复、控制、预算、观测与备份如果分别照搬参考项目，会形成互不兼容的事实源和故障语义。

一手调研确认了若干具体约束：octop-harness 对有 checkpointer 的图默认使用 `exit` durability；LangGraph 恢复未完成任务时可能重新进入节点；Host 已有终态 Retry 与人工副作用结算；多锁获取存在中途取消窗口；Run 累计 usage 被复制到终态 Attempt；恢复副本的历史 Snapshot 仍可能指向旧运行根。证据见[H4 一手源码调研](../work/h4/reference-research.md)。

因此，本决策先确定 Syncore 的系统不变量，再选择参考实现中的局部机制，不以“各家最优特性组合”代替整体设计。

## 决策

1. **Host 统一控制事实。** Host DB 是 Run、RunAttempt、Approval 与 SideEffectRecord 的唯一控制事实源；Runtime Checkpoint 只是恢复证据。启动恢复只结算 interrupted，不自动续图。
2. **门禁式显式 Resume。** 只有精确 checkpoint、thread、scope、policy、配置、工具链、事件水位和逐项副作用对账全部匹配时，用户才可显式恢复。终态恢复创建新 Attempt；普通 HITL 留在原 Attempt；不支持任意历史点回放或 exactly-once 承诺。
3. **Retry、Resume、Replay 分离。** 保留 succeeded Run 可 Retry 的兼容行为；Retry 使用新 Snapshot 且不继承旧授权。只有明确幂等、逐项对账并经用户单独确认时才允许 Side Effect Replay。
4. **统一控制与并发边界。** Queue 和 Interrupt 是 H4 必备能力；Steer 只在主 Agent 具有安全点和 received/claimed/applied 回执时开放，否则明确拒绝且不静默降级。主执行、ask_expert 和实例变更共用身份与加锁顺序，内存锁只覆盖短准入，持久活动 Attempt/Invocation 和条件写入承担正确性。
5. **诚实预算。** RunBudget 跨 Attempt 汇总，Attempt 通过 ExecutionSnapshot 固化限额。只硬限制 Host 能观测并拦截的维度；wall clock 不暂停，执行等待时间另计；不可信价格、usage 缺失和无可靠进展判据必须显式降级。
6. **权威事实投影。** RunTrace 复用执行、审批、Invocation、Artifact 和事件事实，不重复保存输出或另建终态来源。模型、计划与压缩信号按真实 hook 覆盖，缺口标 unavailable。
7. **备份能力分层。** 保留在线 Host DB 备份；完整所有者备份首版采用离线 Host 或明确维护模式。恢复只进入全新隔离根并默认只读，重新绑定 Workspace、策略和工具链后才允许执行。
8. **证据分阶段建设。** 确定性 Fake 与真实模型 Eval 分离；R1 先建 recovery，R2 建控制与预算，R3 汇总七组矩阵。保留原始分母、计量覆盖率与成本边界，不用 pass@k 掩盖首试退化。

恢复能力等级及其跨阶段消费者由[执行模型](../specs/local-harness/execution-model.md) 统一维护。H4 的目标为 `verified_explicit_resume`；`crash_resumable_explicit` 需要条件工作包和独立复审；`policy_gated_automatic_resume` 只适用于 H7 明确支持的持久执行。

## 备选方案

- **组合参考项目的最强特性。** 不采用。不同项目的 checkpoint、控制队列、预算和锁各自依赖不同事实所有权，局部最优组合不能证明系统一致。
- **直接全局切换 `sync` durability。** 不采用。它只能缩小 checkpoint 滞后窗口，不能让外部效果与图状态原子提交，还会增加每步写入成本。
- **长时间持有实例锁或 SQLite 写事务。** 不采用。这会把模型等待、取消和实例变更耦合到同一阻塞链，并增加事件循环与锁顺序风险。
- **中断后自动 Resume 或自动重放未知工具。** 不采用。checkpoint 存在不能证明外部副作用，非幂等动作必须由用户明确处理。
- **首版实现在线全量一致性备份。** 不采用。单本地用户场景下，明确离线边界比未经验证的多库/文件在线屏障更可靠。
- **为覆盖观测或 Eval 条目补造信号。** 不采用。不可观测、未覆盖和失败必须保留，不得通过重复输出、虚构事件或调整分母制造完成。

## 后果

- H4 实施必须先建立放行事务、副作用对账、活动执行身份与恢复冲突矩阵，再开放 Resume；不能只增加 HTTP 路由。
- Queue、RunBudget、SideEffectRecord 和恢复来源会影响 Host SQLite、公共契约、OpenAPI/TypeScript 生成物、前端控制界面与迁移 Runbook，需要按工作包逐项核对生产者和消费者。
- 默认 `exit` 意味着部分硬崩溃可能没有可恢复断点，产品必须诚实返回不可恢复，而不是把旧 checkpoint 当作最新状态。
- 内存锁不再被解释为崩溃后的占用事实；迟到回调必须受 Run/Attempt/Invocation/execution identity 约束。
- 完整所有者备份需要明确停写窗口和恢复演练成本；在线 Host DB 备份与完整灾备不得混称。
- 本 ADR 不实现功能，也不改变当前生产授权、迁移 revision 或阶段完成状态。

## 当前架构落点

目标行为见[H4 Spec](../specs/local-harness/h4-run-reliability.md)，跨阶段恢复等级见[执行模型](../specs/local-harness/execution-model.md)，条件工作包见[交付计划](../specs/local-harness/delivery-plan.md)。H7 的自动化边界与 H8 的交付复验分别由各自 Spec 承担，模块现状以[项目当前状态](../status.md)为准。

## 验证与复审

- 在放行前、实际效果后、结果提交后和 checkpoint 保存前后分别注入故障，验证不自动重放、逐项对账和稳定冲突。
- 验证多锁获取取消、worker 已提交但调用方取消、主/子调用与实例 sync 竞争、迟到事件和 SSE 重放。
- 验证预算覆盖缺口、不可信价格、并行预占、重复动作和无进展判据，不能只用成功路径。
- 验证原目录不可访问与可访问两种恢复场景、Secret 排除、路径重绑定和重复打开不重复结算。
- 若未来调整 checkpoint durability、开放自动恢复或改变 Resume/Retry/Replay 语义，必须新增 ADR；仅扩展平台验证不需要改写本决策。
