# 0034 Shell 逐调用副作用账本迁移计划

> 迁移 ID：0034_h4_side_effect_ledger
> 所属模块：agent-workbench
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-16，隔离库升级、重复升级、保留旧 unknown、完整性、部分 DDL 故障恢复与降级保护
> 关联变更：[H4-R1-S1 #20](https://github.com/Venus-Gan/syncore-ylx/issues/20)

## 结构与数据变化

[0034 迁移](../../app/backend/migrations/versions/0034_h4_side_effect_ledger.py)接续 0033，新增 `side_effects` 表及 Run、Attempt、Invocation、会话和状态索引。每个 Run 的每次 Attempt 内按 tool call 唯一。历史 Run、审批和事件保持原样。

## Expand / Contract 阶段

仅新增表和索引。旧数据缺少调用证据时保留 Attempt 的 `unknown_side_effects`，禁止用命令摘要、审批或历史事件推断调用结果。新表有记录后，旧版本无法保留对账证据。

## 执行与运行影响

新表初始为零行，建表和六个空索引一次完成，无历史回填或分批处理。单 Run 隔离库的完整恢复演练约 0.13 秒，包含建库、备份和重复升级。实际停写窗口还需按目标库大小和磁盘速度预留备份及校验时间。

1. 停止写入并按[数据库手册](database-migrations.md)备份。在全新隔离目录验证副本，保留源库。
2. 通过 Host 现有 Alembic 入口升级 0033 副本。SQLite 建表与索引期间占用写锁，避免新旧 Host 并行访问。
3. 核对版本、表和索引。首次升级后、接受新任务前，账本应为空。复核历史 Attempt 的未知标志，并按[工作台手册](agent-workbench.md#shell-副作用对账)检查新调用。

## 验证与可观察性

- `PRAGMA integrity_check` 应返回 `ok`，`PRAGMA foreign_key_check` 应为空。确认重复升级不增加记录。备份校验从本 revision 起要求包含 `side_effects`。
- [迁移测试](../../app/backend/tests/test_h4_r1_side_effect_ledger.py)验证旧数据和回退。[放行测试](../../app/backend/tests/test_h4_r1_shell_side_effect_windows.py)覆盖审批消费后尚未启动、启动后证据未提交、结果已提交但图未保存三个窗口。恢复只中断，不重新执行。

## 备份、失败处理与恢复

若 DDL 部分成功或完整性检查失败，停止启动，保留故障库，从升级前备份恢复到新目录并复核。仅空表允许退回 0033。有记录时 `0034_downgrade_requires_review` 拒绝降级，包括已对账记录。保留原账本核查，禁止删行绕过守卫。

2026-12-16 在单 Run 隔离库执行[恢复演练](../../app/backend/tests/test_h4_r1_side_effect_ledger.py)。校验 0033 备份后制造第二个索引重名，确认故障库已建表和首个索引、版本仍为 0033。从备份恢复到新目录后连续升级两次，版本到达 0034，旧未知标志保留、账本为空，完整性与外键检查通过。未操作生产库。

## 历史链接

见[工作台历史](../history/agent-workbench/2026-12.md)、[ADR-0033](../adr/0033-h4-recovery-control-evidence.md)及[项目当前状态](../status.md)。
