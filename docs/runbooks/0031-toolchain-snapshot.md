# 0031 ToolchainGrant Snapshot 迁移计划

> 迁移 ID：`0031_h3_toolchain_snapshot`
> 所属模块：`agent-workbench`
> 适用环境：local / test
> 状态：verified
> 最后验证：2026-12-15，隔离 SQLite 0030 → 0031、重复迁移、旧行空值、grant 行与降级保护；生产未执行
> 对应版本或提交：0031_h3_toolchain_snapshot

## 1. 变化

在 `execution_snapshots` 增加：

- `toolchain` JSON，可为 NULL：完整、不可变的 ToolchainGrant 审计事实。
- `toolchain_manifest_hash` VARCHAR(64)，NOT NULL DEFAULT ''：由 grant 派生的 manifest hash。

旧 Snapshot 不伪造 grant：两列分别为 NULL 与空串。新 Snapshot 由 RunAdmission 在运行身份锁内解析 grant 后写入；`config_hash` 在 runtime payload 中包含 manifest hash。

## 2. 生产者与消费者

| 角色 | 位置 | 事实 |
| --- | --- | --- |
| 生产者 | composition `ExplicitToolchainGrantResolver` / application `RunAdmission` | 读取显式 Host manifest，doctor 生成 grant |
| 写入者 | `WorkbenchStore.create_run` / AttemptRepository | 同一事务写入 Snapshot grant 与 hash |
| 消费者 | `execution_context_for_run`、retry、API Snapshot 投影 | 复核 hash；retry 复制；API 只读 hash |
| Shell | `BwrapExecutionBackend` | grant roots/PATH/env；production mode 无 grant 失败关闭 |

## 3. 升级与验证

1. 停止写入并记录活动 Run；按 [数据库迁移与恢复手册](database-migrations.md) 创建 Host DB 与 checkpoint 备份。
2. 在隔离副本上执行 `run_migrations(database_url, "0031_h3_toolchain_snapshot")`，确认旧 Snapshot 两列为 `(NULL, '')`。
3. 验证新 Run：`toolchain_manifest_hash` 非空、`config_hash` 与 grant 绑定、retry 复制同一 grant；旧 Run 仍可读取。
4. 重复执行迁移应为 no-op。

## 4. 备份与恢复

迁移前备份必须包含 Host DB 和 manifest 显式列出的 checkpoint DB；恢复使用 `restore_backup` 到新目录并验证 schema head、外键、Snapshot 数量和旧行空值。备份恢复不自动写回生产；恢复后重新执行正常启动迁移到 0031。

## 5. 降级

`downgrade` 只在所有 Snapshot 的 `toolchain` 为 NULL 且 hash 为空时允许。存在任意 grant 时返回 `0031_downgrade_requires_review`，因为旧版本无法保留冻结事实；只能前滚或恢复到迁移前备份的新目录。

## 6. 生产边界

生产数据根仍为 `0028_h2_snapshot_prompt`；未执行生产迁移。Shell 白名单仍关闭，#13/#14 未验收。