# H4 工作区：长任务可靠性与可控性

> 状态与当前 frontier：见[项目当前状态](../../status.md)。
> 本文件只维护阶段范围、票据依赖与证据入口，不复制 Spec 字段或实施进度。

## 1. 正式事实源

- [H4 Spec](../../specs/local-harness/h4-run-reliability.md)：副作用、显式恢复、控制、预算、观测、备份与真实 Eval 的目标行为。
- [ADR-0033](../../adr/0033-h4-recovery-control-evidence.md)：Host 统一控制事实、门禁式恢复与系统工程取舍。
- [执行模型](../../specs/local-harness/execution-model.md)：Run/Attempt/Snapshot 不变量与跨阶段恢复能力等级。
- [一手源码调研](reference-research.md)：Syncore、octop-harness、Octop、ZCode、Codex 与 DSH 的固定版本证据。
- [交付计划](../../specs/local-harness/delivery-plan.md)与[需求追踪](../../specs/local-harness/traceability.md)：工作包顺序、条件 R1b 与目标验证入口。

## 2. 实施票与依赖

| 切片 | Issue | Blocked by | 可独立验证的交付 |
| --- | --- | --- | --- |
| H4-P1 | [#18 统一实例准入与活动执行身份](https://github.com/Venus-Gan/syncore-ylx/issues/18) | 无 | 统一锁序、取消释放、持久活动事实与迟到写入防护 |
| H4-P2 | [#19 有界 SQLite 写 worker 与 SSE 等待语义](https://github.com/Venus-Gan/syncore-ylx/issues/19) | #18 | 写事务移出事件循环、worker 落定、心跳/backlog 与提交后顺序 |
| H4-R1-S1 | [#20 Shell SideEffectRecord 与逐项对账](https://github.com/Venus-Gan/syncore-ylx/issues/20) | #19 | [放行与崩溃窗口](../../../app/backend/tests/test_h4_r1_shell_side_effect_windows.py)、[逐项查询与对账](../../contracts/README.md#shell-逐项对账) |
| H4-R1-S2 | [#21 文件写与主/子 Invocation 副作用覆盖](https://github.com/Venus-Gan/syncore-ylx/issues/21) | #20 | [调用树恢复与迟到证据](../../../app/backend/tests/test_h4_r1_s2_file_and_invocation_side_effects.py)、[真实 Octop 放行与回滚](../../../app/backend/tests/test_g2a_security_hitl.py) |
| H4-R1-S3 | [#22 显式 Resume、兼容 Retry 与受控 Replay](https://github.com/Venus-Gan/syncore-ylx/issues/22) | #21 | [恢复故障矩阵](../../../app/backend/tests/test_h4_r1_explicit_resume.py)、[接口与冲突](../../contracts/README.md#工作台显式恢复) |
| H4-R2-C1 | [#23 持久 Queue 与 Steer 不可用回执](https://github.com/Venus-Gan/syncore-ylx/issues/23) | #22 | 持久排队、FIFO 提升、异常保留与显式降级选择 |
| H4-R2-C2 | [#24 Interrupt、Cancel 与迟到控制统一结算](https://github.com/Venus-Gan/syncore-ylx/issues/24) | #23 | [停止、结算、HITL 与迟到事件回归](../../../app/backend/tests/test_h4_r2_interrupt_cancel.py)、[接口兼容](../../contracts/README.md#工作台中断与取消) |
| H4-R2-B1 | [#25 RunBudget 基础、可信计量与调用次数硬限](https://github.com/Venus-Gan/syncore-ylx/issues/25) | #24 | [预算与争用回归](../../../app/backend/tests/test_h4_r2_run_budget.py)、[Middleware 行为](../../../app/backend/tests/test_h4_r2_budget_middleware.py)、[只读投影](../../contracts/README.md#run-预算读模型) |
| H4-R2-B2 | [#26 时间、成本、输出与循环治理](https://github.com/Venus-Gan/syncore-ylx/issues/26) | #25 | 时间/成本/进程/输出预算与重复、无进展治理 |
| H4-R3-T1 | [#27 RunTrace 权威事实投影与覆盖声明](https://github.com/Venus-Gan/syncore-ylx/issues/27) | #26 | 统一观测投影、关联 ID、真实 hook 与 unavailable 边界 |
| H4-R3-B1 | [#28 离线完整所有者备份与隔离恢复](https://github.com/Venus-Gan/syncore-ylx/issues/28) | #22 | 停写一致性、所有权 manifest、Secret 排除与隔离只读恢复 |
| H4-R3-E1 | [#29 七组真实 Eval 矩阵与版本化基线](https://github.com/Venus-Gan/syncore-ylx/issues/29) | #27、#28 | 七组任务、独立采样、原始分母、成本与不可覆盖证据 |
| H4-CLOSE | [#30 全量集成、迁移复核与阶段收尾](https://github.com/Venus-Gan/syncore-ylx/issues/30) | #29 | 全量回归、契约/迁移复核、文档与阶段完成证据 |

依赖图：

~~~text
#18 → #19 → #20 → #21 → #22 → #23 → #24 → #25 → #26 → #27 ─┐
                         │                                  ├→ #29 → #30
                         └──────────────→ #28 ──────────────┘
~~~

#28 只依赖 #22，可与 #23–#27 并行；其余当前可工作项以 blockers 全部关闭的 frontier 为准。

## 3. 固定边界

- H4 的目标恢复能力为 `verified_explicit_resume`，默认保持 `exit` durability；不宣称任意点恢复、外部副作用 exactly-once 或非幂等动作自动重放。
- R1b 逐步 checkpoint 持久化是条件工作包，仅由 recovery 证据触发并另做 ADR；本批没有对应实施票。
- 本批只要求 Steer 的能力声明、不可用回执与显式 Queue 选择；真实安全点 Steer 需要另行验证后再增票。
- H7 自动恢复与 H8 跨平台交付只复用本阶段契约，不在 H4 提前实现或宣称完成。
- 生产授权、部署与生产迁移不因票据发布而变化。

## 4. 验证入口

阶段验证边界与已验证结果只在[项目当前状态](../../status.md)登记，本文件不重复。
