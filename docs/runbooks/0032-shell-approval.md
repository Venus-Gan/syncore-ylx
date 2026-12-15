# 0032 Shell 一次性审批迁移计划

> 迁移 ID：0032_h3_shell_approvals
> 所属模块：agent-workbench
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-15，隔离 SQLite 0031 → 0032、空表降级与有行降级守卫
> 关联变更：Issue #13、H3-S6 阶段 A

## 结构与数据变化

- 支持旧版本：0031_h3_toolchain_snapshot 及之前的现有迁移链。
- 新增 shell_approvals，保存 run/attempt/conversation/tool_call、pending/claimed/consumed 状态、action_hash、脱敏 payload、有效期和领取/消费时间。
- 不修改 approvals、runs、run_attempts 或 execution_snapshots；已有库不会生成任何 pending Shell 授权。
- 不新增 API、事件 Schema 或客户端字段。

## Expand / Contract 阶段

- Expand：0032 只新增表和索引，旧代码路径不读取它。
- 迁移：本阶段无回填；旧 Run 没有 Shell 审批事实。
- Contract：未来 B 阶段接入 Shell adapter 后才成为运行时消费者；阶段 A 不删除旧结构。

## 执行与运行影响

- 普通启动按现有迁移链从 0031 前移到 0032；隔离测试覆盖空库和已有 Run 的升级。
- 新表只写入显式升级审批；standing sandbox 命令不写行。
- 迁移为 SQLite DDL，数据量预期为零到少量审批；重复执行由 Alembic 版本记录防护。

## 验证与可观察性

- 测试覆盖 0031 → 0032、表/索引存在、旧库无 pending 行、存在 pending/claimed 行时拒绝降级、cancelled 行不阻塞降级。
- 审批消费者测试覆盖重复 claim、重复 spawn、篡改、过期、终态 Run、上下文变化和 Conversation 删除清理。
- 迁移 ID 记录在 alembic_version；审批记录保留 action_hash、状态和完整脱敏 command_display 供用户审阅，敏感调用整段 [redacted]，不保存原始秘密。

## 备份、失败处理与恢复

- 迁移前按现有 Host DB 备份流程备份；备份 manifest 在 0032 后要求 shell_approvals。
- DDL 失败保留原数据库；按既有迁移恢复手册从备份恢复到新目录，不直接重放部分 DDL。
- 降级在存在 pending/claimed shell_approvals 行时以 0032_downgrade_requires_review 拒绝；cancelled/expired 审计行允许随表降级，不保留可消费授权。
- 恢复活动 Run 时，临时副本把 pending/claimed Shell 审批置为 cancelled；不自动重放。

## 历史链接

实现、测试和阶段边界见 [H3-S6 阶段 A](../work/h3/s6-shell-approval.md)。
