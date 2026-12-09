# H2 Expert 迁移前基线与恢复手册

> 所属模块：`agent-workbench`
> 适用环境：local
> 状态：draft
> 最后验证：2026-12-09，临时数据库自动化测试；0016 expand 已覆盖升级、幂等、失败回滚与降级重升，尚未在真实用户数据根执行
> 对应版本或提交：`feat/h2-ticket-02`

## 1. 目的与边界

本手册用于 H2 Expert 命名与身份迁移的 E0 阶段：在停写窗口内记录迁移前 schema、表计数、Workspace/Profile/Conversation/Run/Artifact 关系、runtime_id 映射和 Agent Home 文件 hash，备份 Host DB 与显式 checkpoint DB，并在全新临时目录完成恢复验证。

本步骤只建立证据和恢复基线，不执行 H2 结构迁移、不修改数据库 schema、HTTP 契约、运行行为或前端。任何门禁失败都停止迁移，不自动回滚；原 Host DB 不被本工具改写。E1 的 0016 增量结构映射见第 8 节；E2 历史运行身份重写与文件复制不属于本手册当前自动化范围。

覆盖边界：

- 备份包含 Host DB 和显式传入的 Octop checkpoint DB。
- 基线报告记录 Agent Home 的文件数、总大小和内容 hash，但备份目录**不包含** Agent Home 文件。
- Agent Home hash 排除可重建的 `.octop/_builtin_skills`，避免随包资产漂移导致基线失效；排除范围写入报告。其余持久状态仍纳入文件数和 hash。
- 不包含 Octop memory、Artifact 文件全量或完整 Agent Home。
- `providers.yaml`、`credentials.json`、`.env`、`local-api-token` 等凭据文件不进入备份。
- 备份目录仍包含 Host DB 内的敏感对话和运行时元数据，应按敏感数据处理。

## 2. 停写与活动 Run

1. 通知本机使用者停止创建 Conversation、发送消息、审批、取消和执行 Run。
2. 等待活动 Run 进入终态。需要中止时通过现有 UI/API 取消，不直接修改数据库状态。
3. 关闭所有 Web 页面和后端进程，确认没有第二个 Host 进程仍持有数据根或数据库。迁移期间不得启动开发服务、CLI 或其他写库进程。
4. 若后端因崩溃退出并留下活动 Run：仅允许正常重启一次，让启动恢复把它们标记为 `interrupted`，随后再次停止后端；不得手工执行 SQL 改状态。
5. 确认数据库文件、WAL/SHM 和显式 checkpoint DB 均不在被其他进程写入。

停写后到基线完成前发生任何 Host 写入，都必须丢弃本次基线并重新执行本手册。基线 hash、行数或映射与当前数据不一致时不能继续迁移。

## 3. 执行基线备份

在仓库根执行。`--checkpoint-db` 可重复传入；每一个需要作为迁移恢复依据的 Octop checkpoint DB 都必须显式列出，不能依赖目录扫描。

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --database ~/.syncore-ylx/workbench.db \
  --backup-root ~/.syncore-ylx/migration-baselines \
  --checkpoint-db ~/.syncore-ylx/agents/<profile-id>/.octop/checkpoints.sqlite
```

常用选项：

| 选项 | 用途 |
| --- | --- |
| `--keep-restore` | 保留临时恢复目录供人工检查；默认验证后清理 |
| `--target-name` | 受控指定备份目录名；目录已存在时失败，不覆盖 |
| `--verify-only BACKUP_DIR` | 只复核已有备份，不创建新备份 |
| `--restore-from BACKUP_DIR --restore-to NEW_DIR` | 恢复到尚不存在的新目录；不替换当前 Host DB |

成功输出 `status: verified`，并给出 `backup_dir`、`manifest`、`baseline_report`、恢复目录、`integrity_check`、外键违规数和历史记录计数。`backup_dir` 是迁移前证据，迁移完成和验收结束前不要删除或原地修改。

## 4. 必须通过的闸门

基线命令内建以下硬门禁；任一失败即返回非零状态和稳定 `code`：

| 检查 | 失败 code 示例 | 含义 |
| --- | --- | --- |
| 必需表与 schema | `missing_key_tables`、`baseline_mismatch` | 缺少 Workspace/Profile/Conversation/Run/message/A2UI/Artifact/event 表，或 manifest 与库不一致 |
| 关系完整性 | `relationship_missing`、`foreign_key_violations` | Profile、Conversation、Run、Artifact、消息或 A2UI 存在悬空引用 |
| runtime_id 映射 | `runtime_mapping_missing`、`baseline_mismatch` | Run 的有效 runtime_id 无法映射到旧 AgentProfile，或 manifest 映射被篡改 |
| Agent Home | `agent_home_missing`、`agent_home_hash_mismatch` | Agent Home 缺失、内容改变或 hash 与基线不一致 |
| 活动 Run | `active_runs_present` | 停写未完成，必须回到第 2 节 |
| 备份完整性 | `artifact_hash_mismatch`、`database_hash_mismatch`、`integrity_check_failed` | 文件 hash、SQLite integrity 或 manifest 自身校验失败 |
| 恢复验证 | `recovery_failed` | 临时副本无法读取历史消息、Run、Artifact 或计数变化 |

人工核对 `migration-baseline.json` 至少包含：

- `schema_version` 与全部表计数；必需表计数与当前 Alembic revision。
- Workspace、Profile `kind`、Conversation、Run 状态、Artifact 归属、消息和 A2UI 的计数与分组。
- 每个 Run 的 `run_id`、`conversation_id`、`profile_id`、原始 `runtime_id` 和有效 runtime_id。
- 每个 Profile 的 Agent Home 文件数、总大小、SHA-256 与 `.octop/_builtin_skills` 排除范围。
- 显式 checkpoint DB 列表和 memory/Artifact/Agent Home 文件的排除边界。

记录本次 `backup_id`、`manifest_sha256`、`baseline_report` hash、schema revision 和恢复结果，作为迁移前证据。

## 5. 失败停止与人工恢复

任一门禁失败时：

1. **停止迁移**，不得继续 E1/E2，不得通过删除校验、放宽白名单或手工改库掩盖失败。
2. 保留原 Host DB、Agent Home、checkpoint 和失败备份目录；失败备份目录不要覆盖或清理。
3. 根据输出 `code` 定位问题。关系或 hash 失败时先判断停写是否彻底、Agent Home 是否被写入、checkpoint 是否选错。
4. 修复外部条件后重新执行完整基线，不能只重签 manifest 或复用旧报告。
5. 本工具**不自动回滚**。需要恢复时按第 6 节人工执行，先恢复到新目录并由人工确认后再切换。

## 6. 人工恢复入口

先只读复核备份：

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --verify-only ~/.syncore-ylx/migration-baselines/<backup-id>
```

需要从备份取回数据时，恢复到全新目录：

```bash
mkdir -p ~/.syncore-ylx/manual-restores
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --restore-from ~/.syncore-ylx/migration-baselines/<backup-id> \
  --restore-to ~/.syncore-ylx/manual-restores/<restore-id>
```

恢复命令只创建新目录，目标已存在时失败，不会替换当前 Host DB。活动 Run 只在恢复副本中标为 `interrupted`，源库和备份不变。核对恢复结果后再由人工决定是否停掉 Host、保留原库并手工切换；本手册不提供自动回滚、自动替换或自动启动。

Agent Home、memory 和 Artifact 文件不在此备份恢复范围内。它们需要按迁移 Runbook 的冻结/复制步骤单独保留和校验，不能声称已由本备份完整恢复。


## 7. 关联资料

- [数据库迁移与恢复手册](database-migrations.md)
- [Agent 工作台使用手册](agent-workbench.md)
- [ADR-0030：H2 Expert 命名与身份迁移](../adr/0030-h2-expert-naming-and-identity-migration.md)

## 8. E1 结构 Expand（0016）

0016 `h2_expert_runtime_expand` 是本阶段唯一的 schema 扩展步骤。它在同一次 Alembic 迁移中完成以下动作：

- 新增 `experts`、`workspace_runtime_configs` 和 `legacy_profile_expert_map`。
- 每个 default Profile 生成一条 WorkspaceRuntimeConfig，保留原 `runtime_id`、`runtime_revision`、模型/提示词和旧 Home；default 不进入 `experts`。
- 每个 `kind=expert` Profile 生成新的不透明 Expert ID，写入 `experts` 和一一映射；`experts.agent_home` 只记录 `experts/<expert-id>` 目标路径，不创建目录、不复制文件。
- 为 Conversation 和 Artifact 增加 `workspace_id`、`expert_owner_id` 影子列并回填历史行；旧 `profile_id`、旧表、旧列和旧 Home 继续保留。
- 影子列只通过 `ownership_*` 属性暴露；`ConversationRecord.workspace_id` 仍从 `profile.workspace_id` 派生，旧 Bootstrap、Conversation DTO、`store.create_run` 和 API 不读取影子列。
- 迁移内显式开启 SQLite 事务；未知 Profile kind、缺失映射或所有权不一致时整批回滚，Alembic 版本不前进。

执行边界：

- 0016 不修改 `/profiles`、Bootstrap、Conversation 读写和 Run `runtime_id`；这些切换属于后续票。
- 迁移后启动仍可能通过旧 default Profile 写路径创建记录；本票不实现长期双写，也不提前切换 03/05 的运行事实源。
- 旧 `agents/<profile-id>`、checkpoint 和 memory 不移动；E2 的复制与校验尚未执行。
- 迁移失败时不要手工删除新表或重签版本；保留库和日志，按第 5 节停止，并在确认原库未被改写后重新执行完整迁移。

本步骤的自动化验证包括：旧库 0015 升级、default 多 Workspace、单/多用户 Expert、重复运行、缺失映射整批回滚、expert Conversation 经旧 Bootstrap 过滤/Conversation DTO/`create_run` 默认快照仍归属原 Workspace、旧 API/Conversation 兼容、旧写路径影子列、降级到 0015 后重新升级。真实 Host DB 仍需在 E0 备份完成后按发布流程执行，不能仅凭临时数据库测试宣称完成。
