# 0033 ChangeSet Patch Artifact 迁移计划

> 迁移 ID：0033_h3_change_set_patch
> 所属模块：agent-workbench
> 目标存储：SQLite
> 状态：verified
> 最后验证：2026-12-15，隔离 SQLite 0032 → 0033、旧行 NULL、重复升级、部分 DDL 失败、备份恢复与降级守卫
> 关联变更：Issue #14、H3-S7 阶段 B1

## 结构与数据变化

- 支持旧版本：0032_h3_shell_approvals 及之前的现有迁移链。
- 仅给 artifacts 增加可空 JSON 列 change_set_metadata；保存 ChangeSet 的文件事实、摘要、baseline、limitations、patch hash/size 与逐 Attempt 摘要。
- 不修改既有 Artifact 行；旧行保持 NULL，旧普通附件与 execution_spool 行为不变。
- DDL 不修改 API 字段；本次变更已有 RunEvent/TypeScript 变化（change_set.finalize_failed 与生成物），见 [S7 证据](../work/h3/s7-changeset.md)。change_set_patch 使用独立 Artifact 授权和下载分支。
- 生产数据根仍停留在 0028_h2_snapshot_prompt；本迁移只在隔离库和后续受控升级中执行。

## Expand / Contract 阶段

- Expand：0033 只增加可空列，旧代码路径不读写它。
- 迁移：本阶段不回填历史 Artifact；只有新 ChangeSet 结算写入 change_set_patch 行。
- Contract：尚无删除旧列的版本；change_set_patch 的读取、分页、删除和授权在 B1 代码中消费该列。

## 执行与运行影响

- 普通启动在 0032 之后按现有迁移链前移到 0033；Alembic 版本记录防止重复执行。
- 新列可空，旧行无需扫描或回填；预期锁很短。
- 若 DDL 已部分应用但 alembic_version 尚未推进，重复执行会因 duplicate column 失败，不自动重放。
- 存在 change_set_patch Artifact 时，0033 降级会以 0033_downgrade_requires_review 拒绝；旧 Artifact 仍可为 NULL。

## 验证与可观察性

- [迁移测试](../../app/backend/tests/test_h2_f07_migrations.py)覆盖 0032 → 0033、列可空、旧行 NULL、重复升级、部分 DDL 失败、备份恢复和降级守卫。
- [ChangeSet 生命周期测试](../../app/backend/tests/test_h3_change_set_lifecycle.py)覆盖多 Attempt、启动恢复、授权下载、分页和持久化失败。
- [Patch 文件安全测试](../../app/backend/tests/test_h3_change_set_store.py)覆盖 dirfd/O_NOFOLLOW、目录/文件身份、hash/size、分页和幂等删除。
- 失败注入不会把缺失或损坏的 ChangeSet 伪装成完整证据；RunEvent 使用 change_set.finalize_failed 记录稳定 error_code/limitation。

## 备份、失败处理与恢复

- 迁移前按现有 Host DB 备份流程备份；备份 manifest 仍按既有表/计数与校验和检查，不声称做列级检查；恢复后另行验证 artifacts.change_set_metadata。
- DDL 失败保留原数据库；从迁移前备份恢复到新目录，再重新升级，不直接清理部分列。
- 恢复演练覆盖旧行 NULL、integrity_check、foreign_key_check 和重复升级。
- 降级仅在不存在 change_set_patch 行时可用；生产恢复优先使用迁移前备份，不默认依赖 downgrade。
- 本阶段不执行生产迁移，不改变生产 revision 0028。

## 历史链接

实现、测试和阶段边界见 [H3-S7 ChangeSet](../work/h3/s7-changeset.md)。