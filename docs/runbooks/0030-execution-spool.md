# Agent 工作台迁移计划：执行输出 Artifact 关联

> 迁移 ID：`0030_h3_execution_spool`
> 所属模块：`agent-workbench`
> 目标存储：Host SQLite
> 适用环境：local / test（隔离 SQLite）
> 状态：verified
> 最后验证：2026-12-15，隔离库 0029 → 0030、重复升级、部分 DDL 失败和新目录恢复；生产版本与上线边界以[项目状态](../status.md)为准
> 对应版本或提交：0030_h3_execution_spool
> 关联变更：[Issue #12](https://github.com/Venus-Gan/syncore-ylx/issues/12)、[ADR-0032](../adr/0032-h3-sandboxed-coding-evidence.md)、[迁移脚本](../../app/backend/migrations/versions/0030_h3_execution_spool.py)

## 结构与数据变化

直接前置版本为 `0029_h2_workspace_expert_config`。已应用 0018 契约的受支持库必须沿既有 Alembic 链先到 0029，再到 0030；0017 及更早版本仍受 [0018 显式闸门](h2-expert-migration.md)约束，不可跳版或改写版本号。

`artifacts` 原有 Conversation 归属、Run、Attempt、大小和内容哈希保持不变。新增可空的 `execution_id`、`tool_call_id`、`stream`、`observed_bytes`、`artifact_truncated`。历史行全部为 NULL，不回填、不重分类。新文件由 Host 管理，库只保存元数据；已存字节和 SHA-256 沿用 size、content_hash。文件是否完整由存储截断标记派生，预览截断不能代替它。

## Expand / Contract 阶段

0030 只扩展，不弃用、不删列，无后续 Contract 或数据批次。先更新严格枚举 [RunEvent v1](../contracts/README.md) 的客户端，再升级库和 Host；切换前禁止新执行入口写入。历史事件不改写，新执行以持久 tool.started 防重放。旧客户端可能不能识别四种新事件，旧 Host 也不能解释受管文件，不能混跑。没有 HTTP、其他服务存储或生产 Shell 开放变更。

## 执行与运行影响

1. 进入独占维护窗口，关闭执行准入、等待活动 Run 结算，停止其余 Host、写入者及长读事务，确认版本和磁盘空间。先按下节备份并恢复演练，不通过则停止。
2. 仅对已确认的 0029 副本，调用[迁移执行器](../../app/backend/src/migrations_runner.py)的 `run_migrations(database_url, "0030_h3_execution_spool")`；用 `current_migration_revision(database_url)` 核对目标。普通 Host 启动会推进功能迁移，不用启动旧 Host 试探。下列命令只操作 pytest 的临时库：

~~~bash
mise exec -- uv run --directory app/backend --no-sync pytest -o addopts= -q tests/test_h3_spool_persistence.py tests/test_h2_f07_migrations.py
~~~

3. SQLite 执行五次无默认值的可空 ADD COLUMN，无行级回填，不复制文件；预期 DDL 时间短，实际停机受锁等待、备份和完整性扫描影响，按副本实测预留窗口，未估算生产耗时。禁止并发迁移。Alembic 依据版本跳过已提交步骤，不手工重放 DDL；不要假设 SQLite 部分 DDL 必然随版本事务一起回滚。

## 验证与可观察性

- 对比迁移前后表行数、旧 Artifact 的 ID、归属、路径、大小和哈希，核验五列可空且历史值为空；确认单一目标版本、`PRAGMA integrity_check` 返回 ok、`PRAGMA foreign_key_check` 无记录。重复升级须保持相同结果。
- 在隔离库验证普通文件写入、两种 Conversation owner、双流登记事务、重启读取及重复执行拒绝。记录验证批次、源/目标版本、迁移 ID、耗时、行数、备份 ID、执行结果及已有 operation_id / trace_id，不记录命令原文、输出、凭据或本机路径。

## 备份、失败处理与恢复

- 维护窗口开始、首条 DDL 前，按[手册 §8](database-migrations.md)用 `backup_host_database` 做在线备份，明确包含 checkpoint DB。将独立备份目录、manifest 与校验摘要保存在数据根外的受限位置；保留到验收及回退窗口结束后按保留策略处置。先 `verify_backup`，再 `restore_backup` 到全新临时目录核对基线。数据库备份不复制 Home 或原始输出；需要另行保全文件及关联一致性，不能承诺仅靠数据库恢复它们。
- 发现锁冲突、重复列、版本漂移或校验不一致时停止发布并保留失败库。确认没有 DDL 生效才可解除锁后重试；部分生效不得手改版本或直接重放。先在新目录恢复迁移前备份，复核完整性、外键、归属和历史，再验证升级。生产切换须单独审批并处理备份后写入，不覆盖原库。
- 无执行产物且确认无不兼容写入的隔离副本，才可测试降级到 0029，降级会删除五列。有受管产物或非空 execution_id 时脚本以 `0030_downgrade_requires_review` 拒绝；不删产物绕过。降级不会撤销已持久化的新 SSE 类型。优先保留新库前滚修复，不能只回退代码。
- [恢复演练](../../app/backend/tests/test_h3_spool_persistence.py)：在隔离 0029 副本注入部分 DDL，确认升级失败；验证备份、恢复到新目录，连续升级两次并核对会话、完整性和外键，原库版本不变。未演练生产副本或真实文件恢复。

## 历史链接

[工作台历史](../history/agent-workbench/2026-12.md) · [契约历史](../history/contracts/2026-12.md) · [阶段证据](../work/h3/s5-spool-artifact.md)。真实上线后另记执行结果，跨模块发布同步[项目变更记录](../changelog.md)。
