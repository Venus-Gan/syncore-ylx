# 0035 审批断点迁移计划

> 迁移 ID：0035_h4_resume_checkpoint
> 所属模块：`agent-workbench`
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-16，隔离库升级、重复升级、冲突恢复与降级保护
> 关联变更：[H4-R1-S3 #22](https://github.com/Venus-Gan/syncore-ylx/issues/22)

## 结构与数据变化

[0035 迁移](../../app/backend/migrations/versions/0035_h4_resume_checkpoint.py)接续 0034，在 `approvals` 增加可空 JSON 列 `checkpoint`。Host 记录最新根图暂停的精确位置、版本和中断摘要。`approval.required` 事务绑定实际事件序号。重签时还保存父审批 ID。运行时只提供证据，审批状态、Attempt 与副作用仍由 Host 控制。

## Expand / Contract 阶段

仅增加可空列，原记录留空。新 [Resume 接口](../contracts/README.md#工作台显式恢复)不向客户端公开图状态或断点位置。旧 Retry 与 SSE 兼容，不回填旧授权。

## 执行与运行影响

1. 停写并按[数据库手册](database-migrations.md)备份和验证 Host SQLite，单独保留运行时目录。禁止新旧 Host 并发升级。
2. 在全新隔离副本使用 Host 现有 Alembic 入口升级。SQLite 添加单列期间持有写锁，无数据回填或批处理。按目标库实测预留备份与校验时间。
3. 核对 revision、审批数和存量行空值。再次升级应无变化。恢复前查看[操作流程](agent-workbench.md#显式恢复与重试)。

## 验证与可观察性

`PRAGMA integrity_check` 应返回 `ok`，`PRAGMA foreign_key_check` 应为空。历史审批没有证据时返回 409。记录迁移 ID 和验证结论。恢复请求沿用 Host 的操作、请求和追踪 ID，不记录图内容或答案。

## 备份、失败处理与恢复

存在非空证据时，`0035_downgrade_requires_review` 阻止降级。DDL 冲突或完整性校验失败时停止启动，保留故障库，从升级前已验证的备份恢复到新目录并重新核查。禁止删列绕过守卫。

[隔离演练](../../app/backend/tests/test_h4_r1_explicit_resume.py)在保留一条历史审批的 0034 副本上备份后制造重名列。升级失败时 revision 保持 0034。在新目录恢复后连续升级两次，完整性与外键检查通过，历史审批仍为 cancelled 且断点为空。未操作生产库。

## 历史链接

见[工作台历史](../history/agent-workbench/2026-12.md)、[ADR-0033](../adr/0033-h4-recovery-control-evidence.md)和[项目当前状态](../status.md)。
