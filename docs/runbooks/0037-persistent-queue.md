# 0037 持久 Queue 迁移计划

> 迁移 ID：0037_h4_persistent_queue
> 所属模块：`agent-workbench`
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-16，隔离库旧数据升级、重复升级、部分 DDL 失败恢复、空表降级与有行降级保护
> 关联变更：H4-R2-C1 [#23](https://github.com/Venus-Gan/syncore-ylx/issues/23)

## 结构与数据变化

[0037 迁移](../../app/backend/migrations/versions/0037_h4_persistent_queue.py)接续 [0036](0036-shell-approval-attempt.md)，新增 `queued_inputs`。会话内分别按操作 ID 和顺序号唯一，按会话、状态、顺序号索引队首。原始 Run 与 Attempt 供回执重放，`ready_after_attempt_id` 约束自动领取，`consumed_run_id` 记录投递结果。永久清理先删除 Run 或 Attempt，回执随原始目标 Attempt 或会话级联删除。归档和取消保留回执。既有 Run 不回填输入。

[中断、取消和重试](../contracts/README.md#工作台中断与取消)也使用此表的操作键与顺序。只有 `queued` 参与队首选择。Retry 行通过 `ready_after_attempt_id` 保存创建的 Attempt，对外投影为 `result_attempt_id`。停止中重启时，核对 `interrupted` 回执及未知标志。已写入控制回执的库不可直接交给只识别 Queue、Steer 的旧 Host。

## Expand / Contract 阶段

1. 停止 Host 写入，按[数据库手册](database-migrations.md)备份并验证 SQLite。备份含输入正文，权限和保留策略与会话数据一致。
2. 在隔离副本上由 Host Alembic 执行器从 0036 升至 `0037_h4_persistent_queue`。建表与索引期间需要写锁，无历史批处理。按目标库实测预留备份、升级和校验时间。
3. 核对 `alembic_version`、历史 Run 身份、`PRAGMA integrity_check` 返回 `ok`、`PRAGMA foreign_key_check` 无行。首次升级后新表为空。重复执行升级不能重建表或重复投递。
4. 先升级 Host，再启用[会话控制输入](../contracts/README.md#会话控制输入)客户端。旧客户端的 Run 和 SSE 接口保持兼容。

## 验证与可观察性

在仓库根运行 `mise exec -- uv run --directory app/backend --no-sync pytest tests/test_h4_r2_persistent_queue.py tests/test_h2_f07_migrations.py -k "queue or 0037"`。核对 FIFO、消费回执、重启和写入故障。Host 日志通过目标 Run 和 Attempt 定位 `queue.promotion_failed`，禁止打印输入、SQL 参数或异常正文。

## 备份、失败处理与恢复

若存在同名残表或校验失败，停止启动并保留故障库。用 `verify_backup` 校验升级前备份，`restore_backup` 恢复到新目录，复核旧 revision 后重新升级。默认恢复会将活动 Run 结算为 interrupted。核对已有回执和 Run 绑定，禁止自动重发。仅空表允许降到 0036，任何回执都会触发 `0037_downgrade_requires_review`。退回升级前副本会缺失此后的输入与执行记录，先保留新库并逐项核对。

## 保留队首的处理

1. 读取[会话控制输入](../contracts/README.md#会话控制输入)，核对最早 `queued` 的正文、原始目标及 `ready_after_attempt_id`。取消、中断、失败、Host 重启或 `queue.promotion_failed` 后禁止用新操作 ID 重发同一输入。
2. 恢复归档的会话，等待当前活动 Run 结束。若前置 Attempt 有未对账副作用，先核对相应 Run 的副作用记录并逐项对账。只有历史汇总且无明细时使用原汇总结算入口。
3. 用户明确同意投递该条后，对其回执 ID 调用 `POST /api/workbench/conversations/{conversation_id}/inputs/{input_id}/confirm`。以 `consumed_run_id` 查看结果。响应丢失时按原 ID 重试，禁止自动确认下一条。

## 历史链接

见[故障恢复测试](../../app/backend/tests/test_h2_f07_migrations.py)、[工作台历史](../history/agent-workbench/2026-12.md)和[ADR-0033](../adr/0033-h4-recovery-control-evidence.md)。
