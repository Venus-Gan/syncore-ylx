# 0031 ToolchainGrant Snapshot 迁移计划

> 迁移 ID：`0031_h3_toolchain_snapshot`
> 所属模块：`agent-workbench`
> 目标存储：Host SQLite
> 适用环境：local / test；生产按本文第 4 节受控执行
> 状态：verified
> 最后验证：2026-12-15，隔离 SQLite 0030 → 0031、重复升级 no-op、部分 DDL 失败后的备份恢复、旧行空值与 grant 降级保护；生产未执行
> 对应版本或提交：0031_h3_toolchain_snapshot
> 关联变更：[Issue #10](https://github.com/Venus-Gan/syncore-ylx/issues/10)、[H3 Spec](../specs/local-harness/h3-execution-sandbox.md)、[迁移脚本](../../app/backend/migrations/versions/0031_h3_toolchain_snapshot.py)

## 1. 结构与数据变化

直接前置版本为 `0030_h3_execution_spool`。生产数据根当前停留在 `0028_h2_snapshot_prompt`；0031 不能跳过 0029、0030，生产必须先按各自迁移计划完成前置步骤，再以受控目标 `0031_h3_toolchain_snapshot` 执行本计划。

在 `execution_snapshots` 增加：

- `toolchain` JSON，可为 NULL：完整、不可变的 ToolchainGrant 审计事实，只保存在 Host SQLite。
- `toolchain_manifest_hash` VARCHAR(64)，NOT NULL DEFAULT ''：由 grant 派生的 manifest hash。

旧 Snapshot 不伪造 grant：两列分别为 NULL 与空串，API 将空串统一投影为 `null`。新 Snapshot 由 RunAdmission 在运行身份锁内解析 grant 后写入；Host 同时把 grant roots 纳入冻结 policy 与 `policy_hash`，保证持久化事实可原样恢复并交给 bwrap。`config_hash` 在 runtime payload 中包含 manifest hash。迁移不更新已有行，也不改变旧 Snapshot 的 `config_hash`。

## 2. Expand / Contract 阶段

0031 只做 additive Expand，不弃用、不删列、不回填，无后续 Contract 或数据批次。旧 Host 可以忽略新增列，但不能解释冻结 grant；存在 grant 后不得降级旧版本。代码先具备 grant 持久化与失败关闭语义，普通启动再把已处于 0018 之后的库推进到 0031。回滚代码不会撤销已应用的两列，优先保留新库前滚。

## 3. 生产者与消费者

| 角色 | 位置 | 事实 |
| --- | --- | --- |
| 生产者 | composition `ExplicitToolchainGrantResolver` / application `RunAdmission` | 读取显式 Host manifest，传入当前 workspace/writable roots，由 doctor 生成 grant |
| 写入者 | `WorkbenchStore.create_run` / AttemptRepository | 同一事务写入 Snapshot grant、hash、policy 与 policy_hash |
| 消费者 | `execution_context_for_run`、retry、API Snapshot 投影 | 复核 grant 完整性；retry 复制；API 只读 hash |
| Shell | `BwrapExecutionBackend` | grant roots/PATH/env；production mode 无 grant 失败关闭 |

## 4. 生产执行与运行影响

1. 进入独占维护窗口，关闭执行准入并等待活动 Run 结算，停止其余 Host、写入者和长读事务。记录源 revision、目标 revision、行数与磁盘空间；未知副作用的活动 Run 不得自动重放。
2. 在首条 DDL 前按 [数据库迁移与恢复手册 §8](database-migrations.md) 使用 `backup_host_database` 备份 Host DB，以及 manifest 显式列出的 checkpoint DB；保存备份目录、manifest、校验摘要和 Toolchain manifest 文件到数据根外的受限位置。先 `verify_backup`，再 `restore_backup` 到全新临时目录核对基线；恢复演练不通过则停止。
3. 对确认的前置副本调用迁移执行器的 `run_migrations(database_url, "0031_h3_toolchain_snapshot")`，用 `current_migration_revision(database_url)` 核对目标。普通 Host 启动会推进功能迁移，不用启动旧 Host 试探；不要手工改写 `alembic_version`。下列命令只操作 pytest 临时库：

~~~bash
mise exec -- uv run --directory app/backend --no-sync pytest -o addopts= -q tests/test_h2_f07_migrations.py
~~~

4. SQLite 执行两次无默认值的可空/常量默认 ADD COLUMN，无行级回填和文件复制；预期 DDL 时间短，实际停机受锁等待、备份和完整性扫描影响，按生产副本实测预留窗口，本计划不估算生产耗时。SQLite DDL 非事务化，必须接受“第一列已生效、版本尚未推进”的部分迁移状态，禁止并发迁移或手工重放。

## 5. 验证与可观察性

- 升级后确认单 head、两列存在、旧 Snapshot 行为 `(NULL, '')`，并核对迁移前后 Snapshot 行数、旧 Snapshot 的 `config_hash`、`PRAGMA integrity_check` 与 `PRAGMA foreign_key_check`。
- 在隔离库验证新 Run 的 `toolchain_manifest_hash` 非空、`config_hash` 与 grant 绑定、policy 包含 grant roots、retry 复制同一 grant；从持久化 Snapshot 恢复 policy/grant 后驱动真实 bwrap jail，确认工具版本可执行且 roots 只读。
- 重复执行 0031 必须为 no-op，并保持相同行数与旧值。记录验证批次、源/目标版本、迁移 ID、耗时、行数、备份 ID、执行结果及已有 `operation_id` / `trace_id`，不记录命令原文、输出、凭据或本机路径。

## 6. 失败处理与恢复边界

- 发现锁冲突、重复列、版本漂移或校验不一致时停止发布并保留失败库。先查询 `alembic_version` 与 `PRAGMA table_info(execution_snapshots)` 判断是否部分迁移；不得直接重放 ALTER、删除列或手改版本。
- 若 DDL 尚未生效，可在确认无并发写入并重新验证备份后重试；若任一列已生效，只能前滚修复，或在新目录恢复迁移前备份后重新升级。恢复后复核 schema head、外键、Snapshot 行数、旧行空值与新 Run 的 grant/hash 绑定。
- 生产恢复不得覆盖原库，也不自动写回；备份后的新增写入需要单独评估和人工确认。数据库备份不复制 Toolchain manifest 文件或 Agent Home，manifest 与权限边界必须另行保全；需要完整恢复执行能力时同时校验 manifest 内容和 grant hash。
- 恢复演练采用 [0031 迁移与恢复回归](../../app/backend/tests/test_h2_f07_migrations.py)：在隔离 0030 副本注入部分 DDL 使升级失败，验证备份恢复、新目录完整性/外键、旧行空值，并连续升级两次确认为 no-op。未演练生产副本、真实文件恢复或生产停机。

## 7. 降级

`downgrade` 只在所有 Snapshot 的 `toolchain` 为 NULL 且 hash 为空时允许。存在任意 grant 时返回 `0031_downgrade_requires_review`，因为旧版本无法保留冻结事实；只能前滚或恢复到迁移前备份的新目录。已有执行产物时还会先触发 0030 的降级保护。

## 8. 生产边界

生产数据根仍为 `0028_h2_snapshot_prompt`；0031 未在生产执行。Shell 白名单仍关闭，#13/#14 未验收；本迁移计划不构成生产 Shell 开放或 S3/S5 整票验收。
