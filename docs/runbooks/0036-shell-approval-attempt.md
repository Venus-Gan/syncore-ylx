# 0036 Shell 审批 Attempt 身份迁移计划

> 迁移 ID：0036_h4_shell_approval_attempt
> 所属模块：`agent-workbench`
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-16，历史回填、跨 Attempt 重新申请、降级守卫与完整性检查
> 关联变更：[H4-R1-S3 #22](https://github.com/Venus-Gan/syncore-ylx/issues/22)

## 结构与数据变化

[0036 迁移](../../app/backend/migrations/versions/0036_h4_shell_approval_attempt.py)接续 0035，将 Shell 审批唯一键从 `(run_id, tool_call_id)` 改为 `(run_id, attempt_id, tool_call_id)`。旧审批的 Attempt 身份优先使用已有列，缺失时只从 `action_payload.attempt_id` 回填；无法确认身份则停止升级，不猜测或补造。

SQLite 不支持直接删除表内唯一约束，因此采用新表复制、原子替换和索引重建。历史 pending/claimed 已在 Retry 前取消，旧 consumed/cancelled 证据保留；同一 tool_call 只允许在新 Attempt 重新申请，不允许跨 Attempt 领取。

## Expand / Contract 阶段

1. 停写并按[数据库手册](database-migrations.md)备份 Host SQLite，禁止新旧 Host 并发升级。
2. 在全新隔离副本执行 Alembic 升级。表重建期间持有写锁，无分批回填接口；按目标库实测预留备份、复制和校验时间。
3. 核对 revision、审批数、历史 Attempt 身份、完整性与外键。重复升级不得重复复制或改写历史。

## 验证与可观察性

[恢复回归](../../app/backend/tests/test_h4_r1_explicit_resume.py)从 0035 副本升级到 0036，验证旧审批保持 cancelled、同 tool_call 在新 Attempt 重新申请、`PRAGMA integrity_check=ok` 且外键检查为空。跨 Attempt 重复行触发 `0036_downgrade_requires_history_review`；删除新申请后才能降级。未操作生产库。

迁移与恢复日志只使用 Host 关联 ID，不记录命令正文、授权正文或 Secret。生产 revision 与演练边界见[项目当前状态](../status.md)。

## 备份、失败处理与恢复

身份无法回填、复制冲突或 `PRAGMA foreign_key_check` 失败时停止启动并保留故障库。从升级前已验证的备份恢复到新目录后重新核查，不删除审批历史或绕过降级守卫。0036 的部分表重建失败恢复未单独演练，不把 0035 的 DDL 冲突证据当作 0036 证据。

## 历史链接

见[工作台历史](../history/agent-workbench/2026-12.md)、[ADR-0033](../adr/0033-h4-recovery-control-evidence.md)和[0035 断点迁移](0035-resume-checkpoint.md)。
