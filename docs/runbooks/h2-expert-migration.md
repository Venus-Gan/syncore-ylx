# H2 Expert 迁移与恢复手册

> 所属模块：`agent-workbench`
> 适用环境：local
> 状态：verified
> 最后验证：2026-12-14，Linux 空库与合成副本的升级、备份和恢复见 [§21](#21-0029-固定-workspaceexpert-执行配置)。2026-12-10 的冷迁移、生产 Host/API、Playwright 与真实 Provider 结果仅覆盖当时的迁移链，见 [H2 证据索引](../work/h2/evidence/README.md)。当前阶段、生产 revision 和验证边界见[项目当前状态](../status.md)。
> 对应版本或提交：见 Git 历史
> 已有 WorkspaceExpert 的库在新版 Host 首次启动前先按 §21.1 盘点。

## 1. 目的与边界

本手册用于 H2 Expert 命名与身份迁移：E0 在停写窗口内记录迁移前 schema、表计数、Workspace/Profile/Conversation/Run/Artifact 关系、runtime_id 映射和 Agent Home 文件 hash，备份 Host DB 与显式 checkpoint DB，并在全新临时目录完成恢复验证；E1 的 0016 结构映射见第 8 节，E2 的 0017 历史运行身份重写见第 9 节，E3 的 04 运行数据复制见第 10 节，E4 的 06 迁移后备份白名单与恢复见第 11 节，09 的契约删除与旧 Home 清理见第 12 节。

本步骤只建立证据、恢复基线并执行受控数据身份切换。E0–E3 不改写旧 Agent Home；09 完成验收后删除登记旧 Home。任何门禁失败都停止迁移，不自动回滚；原 Host DB 不被本工具改写。

这里必须区分两份备份：

- **原始 E0 v2**：部署 06 之前、使用 01/04 旧版本代码创建，按旧 schema 与旧 Home 解释，是回到 H2 前身份的唯一恢复点。当前 06 代码不接受它作为 0018 闸门证据。
- **0017 pre-contract 快照（v3）**：在停写、`--prepare` 复制运行数据之后，用当前代码在 0017 旧结构上创建；包含旧 Profile/旧映射和新 Home hash，是 0018 contract 的 E0 证据。它不是原始 E0，不能把它的 0017 结构称为“迁移前原始状态”。

0018 闸门要求 E4 在从该快照恢复出来的 0017 副本上执行；闸门另用六张稳定旧表的 schema/行数/内容摘要证明当前生产库在 E0 之后未被 E4 写入。`_builtin_skills` 只排除 hash，不属于业务数据。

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

## 3. 执行迁移前基线备份（E0，升级到 06 前）

> 本节描述 06 之前的历史 E0 v2 基线，是原始迁移前恢复点。09 的 contract 闸门使用第 12 节的 **0017 pre-contract 快照**（v3）：先执行 `--prepare` 复制运行数据，再在当前代码创建并验证。两者必须同时保留，不能把 06 前 v2 备份直接当作 09 闸门证据，也不能把 0017 快照称为原始 E0。

> 06 起当前代码只创建/校验 v3 备份，并明确拒绝 v2。因此本节 E0 命令必须在部署 06 之前、使用 01/04 版本的代码执行；升级后仍可作为迁移后备份验证入口，但不能再对迁移前旧 schema 建基线。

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
| 必需表与 schema | `missing_key_tables`、`baseline_mismatch` | 缺少 Workspace/WRC/Expert/映射/Conversation/Run/message/A2UI/Artifact/event 等新表，或 manifest 与库不一致 |
| 关系完整性 | `relationship_missing`、`foreign_key_violations` | WRC/Expert/Conversation/Run/Artifact/消息/A2UI 存在悬空或所有权不一致 |
| runtime_id 映射 | `runtime_mapping_missing`、`baseline_mismatch` | Run 与 WRC、Expert 或 WorkspaceExpert 的身份不一致（§11），或 manifest 映射被篡改 |
| Agent Home | `agent_home_missing`、`agent_home_hash_mismatch` | Agent Home 缺失、内容改变或 hash 与基线不一致 |
| 活动 Run | `active_runs_present` | 停写未完成，必须回到第 2 节 |
| 备份完整性 | `artifact_hash_mismatch`、`database_hash_mismatch`、`integrity_check_failed` | 文件 hash、SQLite integrity 或 manifest 自身校验失败 |
| 恢复验证 | `recovery_failed` | 临时副本无法读取历史消息、Run、Artifact 或计数变化 |

人工核对 `migration-baseline.json` 至少包含：

- `schema_version` 与全部表计数；必需表计数与当前 Alembic revision。
- Workspace、WorkspaceRuntimeConfig、Expert、迁移映射、Conversation、Run 状态、Artifact 归属、消息和 A2UI 的计数与分组。
- 每个 Run 的 `run_id`、`conversation_id`、`runtime_id`、运行身份类型/所有者与会话所有权类型/所有者。
- 每个 WRC/Expert 运行 Home 的文件数、总大小、SHA-256 与 `.octop/_builtin_skills` 排除范围。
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

06 起 `verify_backup` / `restore_backup` 只接受 manifest v3 迁移后备份；v2 以 `legacy_backup_incompatible` 明确拒绝，不静默跳过新表校验。需要恢复迁移前 v2 备份时，使用创建该备份的 01/04 版本代码，并按本节只恢复到新目录。


## 7. 关联资料

- [数据库迁移与恢复手册](database-migrations.md)
- [Agent 工作台使用手册](agent-workbench.md)
- [ADR-0030：H2 Expert 命名与身份迁移](../adr/0030-h2-expert-naming-and-identity-migration.md)

## 8. E1 结构 Expand（0016）

0016 `h2_expert_runtime_expand` 是本阶段唯一的 schema 扩展步骤。它在同一次 Alembic 迁移中完成以下动作：

- 新增 `experts`、`workspace_runtime_configs` 和 `legacy_profile_expert_map`。
- 每个 default Profile 生成一条 WorkspaceRuntimeConfig，保留原 `runtime_id`、`runtime_revision`、模型/提示词和旧 Home；default 不进入 `experts`。
- 每个 `kind=expert` Profile 生成新的不透明 Expert ID，写入 `experts` 和一一映射；`experts.agent_home` 只记录 `experts/<expert-id>` 目标路径，不创建目录、不复制文件。
- 为 Conversation 和 Artifact 增加 `workspace_id`、`expert_owner_id` 列并回填历史行；旧 `profile_id`、旧表、旧列和旧 Home 继续保留。
- 0016 当时只通过 `ownership_*` 影子属性暴露新列，旧 `ConversationRecord.workspace_id` 仍从 Profile 派生；0017 已把两列改为真实所有权事实源，并保留 `ownership_*` 只读兼容属性。
- 迁移内显式开启 SQLite 事务；未知 Profile kind、缺失映射或所有权不一致时整批回滚，Alembic 版本不前进。

执行边界：

- 0016 不修改 `/profiles`、Bootstrap、Conversation 读写和 Run `runtime_id`；这些切换属于后续票。
- 迁移后启动仍可能通过旧 default Profile 写路径创建记录；本票不实现长期双写，也不提前切换 03/05 的运行事实源。
- 旧 `agents/<profile-id>`、checkpoint 和 memory 不在 0017 移动；0017 只切换运行身份，文件复制与校验由第 10 节接续。
- 迁移失败时不要手工删除新表或重签版本；保留库和日志，按第 5 节停止，并在确认原库未被改写后重新执行完整迁移。

本步骤的自动化验证包括：旧库 0015 升级、default 多 Workspace、单/多用户 Expert、重复运行、缺失映射整批回滚、expert Conversation 经旧 Bootstrap 过滤/Conversation DTO/`create_run` 默认快照仍归属原 Workspace、旧 API/Conversation 兼容、旧写路径影子列、降级到 0015 后重新升级。真实 Host DB 仍需在 E0 备份完成后按发布流程执行，不能仅凭临时数据库测试宣称完成。

## 9. E2 历史所有权与 Run 运行身份（0017）

0017 `h2_rewrite_history_ownership` 在 0016 的 expand 结果上完成历史身份切换，并重建 `artifacts` 表以让迁移期旧 `profile_id` 可空；不移动或复制任何文件。

前置门禁：

- 停写窗口已成立，所有 Run 均进入终态；0017 发现 `pending/running/waiting_for_approval/cancelling` 时整批失败。
- Conversation 的 `workspace_id`、`expert_owner_id` 恰好一个有效；Artifact 继承所属 Run 的 Conversation 所有者；Expert 映射、WRC、默认 runtime_id 与外键全部一致。
- 任一计数、映射、外键或门禁失败时 Alembic 版本停留在 0016，Run 的 runtime_id 不被部分改写。

迁移动作与解析规则：

- default Run 的非空 `runtime_id` 保持不变；后续由 `workspace_runtime_configs.runtime_id` 解析配置和 `runtime_home`。仅对缺失运行快照的历史合成行，按所属 WRC 回填空值，不改已有 ID。
- 用户 Expert Run 的 `runtime_id` 统一改写为 `experts.id`；后续由 `experts.agent_home` 解析运行 Home。
- Store/Repository 的 Run 恢复、Context usage、取消和 Artifact 下载统一使用 `RuntimeIdentity` 解析器，不再以 `run.runtime_id` 查旧 `agent_profiles`。
- `artifacts` 以表重建保留全部历史列和旧 `profile_id` 值，保留 `profile_id`/`run_id`/`workspace_id`/`expert_owner_id` 索引及四个外键，仅把 `profile_id` 改为可空；0017 pre-contract 阶段 `write_file` 产生的新 Artifact 只写 `workspace_id` 或 `expert_owner_id`，旧 `profile_id` 为 `NULL`。
- 0017 当时保留旧 `agent_profiles`、旧 `agents/<profile-id>` 与旧 `legacy_profile_expert_map`，且不复制 checkpoint/memory/Artifact 文件；09 完成复制与验收后已删除。

过渡期兼容与后续票：

- 05 已把普通 Workspace 的写路径切到 WRC runtime-config；default Profile 只作为旧库冻结快照，不再服务可编辑配置。
- 07 已上线 `/api/workbench/experts` 的列表/读取/更新，并删除 `/api/workbench/profiles`；Bootstrap 的 `experts`、Snapshot 的 `owner`、Conversation/Artifact 的 `workspace_id|expert_owner_id` 是唯一 HTTP 所有权契约，不再由旧 `profile_id` 推导 Workspace。旧表、旧 Home、旧映射已在 09 删除。
- 08 已把 application 用例、运行端口、Store/Repository、测试和前端夹具中仍表达专家定义的 Profile 命名收敛为 Expert/Runtime；09 删除了旧 ORM 类型、旧表、旧列、旧 Home 与旧映射。`scripts/migrate_legacy_workbench.py` 现在只做只读检查与备份恢复指引。
- 04 负责把旧 checkpoint、memory 和 Artifact 文件复制到新 Expert Home，并在复制后验证历史 Run/Artifact 的真实文件可读性；见第 10 节。
- 06 将 0017 的运行身份映射切到 WRC/Expert，拒绝迁移前 v2 备份。09 后必需表不再含旧映射。0026 起另有 WorkspaceExpert 主执行者，见 §11。

降级与重升级：

- Alembic 将 0017 降级到 0016 时，Expert Run 的 runtime_id 会改回 Conversation 的旧 `profile_id`，default 不变；存在活动 Run 时降级失败关闭。
- 0017 新写入且 `profile_id` 为 `NULL` 的 Artifact 在降级前先从 Run 所属 Conversation 回填旧 `profile_id`；无法回填时降级失败关闭。随后重建 `artifacts` 恢复 `profile_id NOT NULL`，并保留索引与外键。
- 可重复执行升级到 0017；已有活动 Run、映射缺失或 Artifact 所有权不一致时不得通过手工改库绕过，按第 5 节停止并从 E0 备份恢复。

验证入口：

- `app/backend/tests/test_h2_ticket03_history_ownership.py` 覆盖 default/Expert/Multi-Workspace、Host Artifact/消息/Run 读取、缺失映射/所有权/活动 Run 回滚、0017 降级重升、0017 Artifact 表可空重建（旧 `profile_id`/索引/外键保留）、当前 `ArtifactRepository` 写入 Workspace/Expert 新 Artifact 成功且 `profile_id=NULL`，以及降级前回填新 Artifact 旧 Profile。
- 后端全量、Ruff、交付边界与内部架构检查必须通过；真实用户数据根的文件复制与恢复演练见第 10 节边界。

## 10. E3 运行数据复制与 namespace 映射（04 受控步骤）

04 不新增 Alembic revision。文件复制不能用 SQLite 事务回滚，因此现在是**显式受控步骤**，不再由 `create_app` 自动执行：普通启动只停留 0017；操作者必须运行第 12 节的 `h2_contract_apply.py --prepare`，该命令在 0017 上调用 `migrate_runtime_data`。失败时命令非零退出，旧 Home 和旧 WRC 指针保持原样。历史 04 时期曾在启动期自动复制；09 之后不要按旧行为假设启动会复制。

目标目录与权限：

- Expert：`<data_dir>/experts/<expert-id>/`，`0700`。
- Workspace：`<data_dir>/workspaces/<workspace-id>/runtime/`，`0700`。
- 迁移 journal 与 staging：`<data_dir>/.h2-runtime-migration/`，`0700`；journal 文件 `0600`。
- 目标路径由 ID 重新派生，不信任数据库中的任意 `agent_home` 字符串；旧 Home 必须在应用数据根内。目标、staging、journal 的整条祖先路径逐级基于数据根校验并再次 resolve，任何 symlink、父级跳转或逃逸都失败。

复制白名单：

- 顶部 `AGENTS.md`、`BOOTSTRAP.md`、`MEMORY.md`、`USER.md`、`PROACTIVE.md`。
- `.octop/*.sqlite`（包含 `memory.sqlite` 与存在的 `checkpoints.sqlite`）。
- `.octop/agents/**` 与 `.octop/sessions/**`。
- Host Artifact 行中 `root_kind=agent_home` 且属于该 Workspace/Expert 的 relative path 文件。
- 不复制 `.octop/_builtin_skills`、SQLite WAL/SHM、未登记目录或未归属的 Artifact；后者继续按旧边界处理，不扩大备份范围。

namespace 与恢复规则：

- default 的 runtime_id 不变，因此 namespace 不变；WRC 只把 `runtime_home` 从旧 `agents/<profile-id>` 切到 `workspaces/<workspace-id>/runtime`。
- 用户 Expert 的新 runtime_id 是 `experts.id`。`memory.sqlite` 先通过 SQLite backup 复制，再把旧 `syncore_<sha24(old_profile_id)>` 前缀下的普通表、FTS 虚拟表、FTS 影子表、显式索引和 trigger 映射到新前缀；FTS 影子表按索引字节复制而不是重建，避免改变分词结果。
- `checkpoints` 的 `thread_id` 必须能关联到该运行作用域的 Conversation；若 thread 已属于其他 Workspace/Expert 则失败。`metadata.agent_id` 与 `lc_agent_name` 回填为新 Expert ID，其他 checkpoint 字段与 writes 不做改写。
- 每个 SQLite 校验 `integrity_check`、`foreign_key_check`、FTS `integrity-check`、namespace 表集合与行摘要；只有实际存在 `checkpoints` 表的数据库才校验 checkpoint thread 集合与 checkpoint_ns，memory 无 checkpoint 而 checkpoint 位于独立库时只校验 memory 自身 namespace/integrity。

journal、幂等与失败边界：

- 每个目标先复制到 `.h2-runtime-migration/staging/`，完成文件 SHA-256、数据库行摘要和 checkpoint 证据后才 `rename` 到最终路径。
- `.h2-runtime-migration/journal.json` 记录每个目标的路径、源/目标文件大小与 SHA-256、数据库 hash/行摘要、namespace 与 checkpoint thread；首次复制完成后重新读取 staging 核对目标 size/hash。重复启动校验不可变文件的 size/hash，数据库校验 integrity/namespace/checkpoint 证据；`.octop/agents/**` 与 `.octop/sessions/**` 作为运行期可变状态只查存在。
- 所有目标都完成并通过校验后才更新 `workspace_runtime_configs.runtime_home` 和 `experts.agent_home`。任一复制/校验失败时不更新 WRC 指针，不覆盖旧 Home。目标目录已存在但无 journal 时必须先按同一白名单复制到 staging 并与目标逐文件一致，才允许接管；空目标、部分目标、不一致目标或目标内任意 symlink 一律失败。有历史 Run 的作用域缺少旧 Home、`memory.sqlite` 或可解析 checkpoint 时失败，不生成空目标后切换指针。
- 启动后新建 Workspace 的 journal 注册使用进程锁、跨进程文件锁和原子 journal 写；注册失败会删除刚创建的目标并补偿已提交的 Workspace/Profile/WRC 记录，避免 DB 已提交但 journal 缺失的半套状态。
- 旧 `agents/<profile-id>`、旧 memory/checkpoint、旧映射和旧 API 在 04 阶段仍保留；09 完成 Host 验收后才删除登记旧 Home、旧表与旧映射。本步骤不删除、不改写旧 Home。手工恢复仍按第 5/6 节执行，不自动回滚。

验证入口：

- `app/backend/tests/test_h2_ticket04_runtime_data.py` 覆盖 default、单/多 Expert、多 Workspace、Artifact 下载、旧 Home 原样保留、namespace/FTS/trigger 映射、checkpoint metadata 回填与 LangGraph `SqliteSaver` 真实解析、跨 scope 隔离、空/部分目标无 journal、复制中/复制后目标损坏、旧 Home 缺失、必要 memory/checkpoint 缺失、checkpoint_ns 旧值、memory 无 checkpoint 加独立 checkpoint 库、workspaces/journal 父级 symlink、目标内 symlink、journal 并发注册与新建 Workspace 失败补偿、重复启动与 fresh Workspace 真实 checkpoint。
- 后端全量、Ruff、交付边界和内部架构检查必须通过；真实用户数据根停写复制与真实 Octop 继续会话仍需按 E0 备份后人工执行。

## 11. E4 迁移后备份白名单与恢复（06）

06 把备份必需的 schema 与 manifest 从 H2 前结构切到迁移后新结构。它不移动文件，也不扩大备份边界；备份仍只包含 Host DB 和显式 checkpoint DB。

必需表：

- `workspaces`、`workspace_runtime_configs`、`experts`。
- `conversations`、`runs`、`messages`、`a2ui_messages`、`artifacts`、`approvals`、`run_events`。
- 09 后 `agent_profiles` 与 `legacy_profile_expert_map` 不再是必需表，也不参与 runtime_id 映射或运行 Home 统计；二者不应再出现在备份数据库中。
- `required_table_counts` 按迁移链追加必需表。0021 引入 Attempt、ExecutionSnapshot 和 AgentInvocation，0022 引入参与者，0024 引入 MemoryCommit，0025 合并两个分支。0026 起还单独检查 `workspace_experts` 表是否存在。

manifest v3 与基线：

- 顶层 `format_version=3`、`schema_phase=h2-post-migration`；基线格式版本同步升到 2。09 的 0017 E0 备份同样是 v3，但数据库中仍保留旧 Profile 表与映射；这是 contract 闸门要求的证据，不是 post-09 备份。
- `ownership` 记录 WRC、Expert（含来源 Workspace 分组）、Conversation、Run 和 Artifact 的计数与分组。按 `runs.by_runtime_kind` 核对各类 Run。
- `runtime_id_mapping` 分开记录执行身份和会话所有者，恢复前后必须一致。只有早期 0017 同时缺少 `scope_kind` 和 `scope_id` 时才按会话所有者推断作用域，仍需核对 WRC 或 Expert。
- `agent_homes` 改为按 WRC（`runtime_home`）与 Expert（`agent_home`）统计文件数、总大小和 SHA-256；仍排除 `.octop/_builtin_skills`。这只是 hash 证据，不代表备份包含 Home 文件。
- `coverage.octop_memory`、`coverage.artifact_files`、`coverage.agent_home_files` 必须为 false；manifest 不得声称 memory、Artifact 文件或完整 Agent Home 已备份。

| `runtime_kind` | `runtime_id` | `runtime_owner_id` | Conversation 所有者 |
| --- | --- | --- | --- |
| `workspace` | WRC 的运行 ID | Workspace ID | Workspace |
| `expert` | Expert ID | Expert ID | Expert |
| `workspace_expert`（0026 起） | 实例 ID | 实例 ID | 实例所在的 Workspace |

[备份工具](../../app/backend/src/backup.py)对 WorkspaceExpert 主执行的 Run 逐次核对 Attempt 关联的 ExecutionSnapshot，要求 Run、作用域、实例 ID 和 Workspace 一致。若实例已永久删除，只接受有上述快照佐证的终态 Run。恢复这类历史不会重建实例或已删除的运行目录。

v2 兼容语义：

- v2 是 01 引入的 H2 迁移前备份，按旧 `agent_profiles` 与旧 Home 解释数据；06 起 `verify_backup` 和 `restore_backup` 以 `legacy_backup_incompatible` 明确拒绝 v2，不静默降级读取，也不按缺新表继续恢复。
- 需要恢复 E0 v2 备份时，使用创建该备份的 01/04 版本代码并只恢复到全新目录；升级到 06 前必须已完成 E0 基线。
- 06 起新建的备份均为 v3；旧备份目录不要原地改为 v3 或手工重签 manifest。

迁移后备份时，按实际存在的文件重复传入 `--checkpoint-db`。WorkspaceExpert 主执行的 checkpoint 位于实例目录，需单独列出。记录各文件对应的作用域和传参顺序，恢复后按线程与运行身份核对。

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --database ~/.syncore-ylx/workbench.db \
  --backup-root ~/.syncore-ylx/migration-baselines \
  --checkpoint-db ~/.syncore-ylx/workspaces/<workspace-id>/runtime/.octop/checkpoints.sqlite \
  --checkpoint-db ~/.syncore-ylx/workspaces/<workspace-id>/runtime/participants/<instance-id>/.octop/checkpoints.sqlite \
  --checkpoint-db ~/.syncore-ylx/experts/<expert-id>/.octop/checkpoints.sqlite
```

停写期间先按 §6 执行 `--verify-only`，它会重新核对基线记录的 Home。恢复命令把 Host DB 和显式 checkpoint 分别写为新目录下的 `host.sqlite3` 和 `octop-001.sqlite3` 等文件，不会重定位库中的绝对路径或自动放回运行目录。

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --restore-from ~/.syncore-ylx/migration-baselines/<backup-id> \
  --restore-to ~/.syncore-ylx/manual-restores/<restore-id>
```

门禁与验证：

- 缺任一必需新表、manifest/hash 不一致、SQLite integrity/外键违规、Run 身份与上表或实例执行快照不符、Artifact 与所属会话所有权不一致时失败关闭。
- 恢复副本必须能读取历史消息、Run、Artifact 和 A2UI，重算的所有者与 runtime_id 映射保持一致；活动 Run 只在副本中改为 `interrupted`。
- 备份不复制 memory、Artifact 文件或运行 Home 文件；需要它们继续可解析时，依赖 04 的受控复制与校验，不能把本备份当作全量运行数据备份。
- `app/backend/tests/test_backup.py` 覆盖迁移后 Workspace/Expert 双所有权、新表白名单、WRC/Expert 运行 Home、v2 拒绝、缺表、外键和 hash 篡改。
- [运行身份备份测试](../../app/backend/tests/test_h2_backup_identity.py)覆盖早期 0017 缺少作用域列、0026 起实例存在和已删除的历史、跨 Workspace 与错误快照拒绝。

## 12. E4 契约删除、旧 Home 清理与关闭 H2（09）

09 是不可逆出口，但普通 Host 启动不再自动越过闸门：

- 当前库为 0017 或更早时，默认启动只升级到 `0017_h2_rewrite_history_ownership`。无论是否存在旧 Profile/映射/WRC legacy 数据（包括全新空库），普通启动都停在 0017 并输出人工 contract 指引；不应用 0018，不复制运行数据，不删除旧 Home。空库没有特殊自动豁免，测试夹具若直接准备 0018 必须在测试代码中显式调用受控入口。
- 0018 只能由显式 `scripts/h2_contract_apply.py` 命令应用。0018 成功但旧 Home 清理未完成时，普通启动同样失败；再次执行同一命令才会重试清理，不自动重跑 DDL。
- 反向验证：删除 `--prepare` 后的运行数据复制不再依赖启动自动执行；直接执行 `alembic upgrade head` 仍会被 env.py 拒绝。0018 只能经 contract 命令应用；一旦数据库已在 0018，普通启动可继续应用 0019+ 功能迁移，但这条路径不能反向跳过 0018。

### 12.1 全新空库的显式初始化

普通启动对空库也与旧库一样停在 0017。空库没有 E0/E4 证据，不能用上述 `--apply` 闸门，也不能依赖测试夹具的 `require_evidence=False` 捷径（该捷径已收敛为 test-only helper，仅用于测试自建 schema）；普通用户只能使用显式初始化命令：

```bash
PYTHONPATH=app/backend/src mise exec -- uv run --directory app/backend --no-sync \
  python ../../scripts/h2_contract_apply.py \
  --data-dir ~/.syncore-ylx \
  --initialize-empty
```

该命令会先确保 schema 到 0017，再扫描除 `alembic_version`/SQLite 内部表外的所有业务表（包括 retention、A2UI、approval、run_events、Provider 配置表），任一表有行就失败关闭，不会静默跨过 0018，也不删除旧 Home。成功后才把空库初始化到 0018，随后可正常启动。

重复执行时：若已是 0018，仍会先验证所有业务表为空；空库返回 `mode=initialize_empty_noop`、`ddl_applied=false`，非空库失败关闭，不会因为 revision 已是 0018 就直接成功。

### 12.2 操作顺序

1. 停写并确认无活动 Run。启动一次当前 Host，让旧库升到 0017 后按指引停止；或确认现有 revision 已是 0017。
2. 显式复制运行数据到新 Home（不应用 0018、不删除旧 Home）：

```bash
PYTHONPATH=app/backend/src mise exec -- uv run --directory app/backend --no-sync \
  python ../../scripts/h2_contract_apply.py \
  --data-dir ~/.syncore-ylx \
  --prepare
```

3. 在 0017 旧结构上创建并验证 **pre-contract 快照**（v3）。备份必须包含旧 Profile 表、旧映射和已复制的新 Home hash，且在停止写入后生成；它不是原始 E0 v2：

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py \
  --database ~/.syncore-ylx/workbench.db \
  --backup-root ~/.syncore-ylx/migration-baselines \
  --checkpoint-db ~/.syncore-ylx/workspaces/<workspace-id>/runtime/.octop/checkpoints.sqlite \
  --checkpoint-db ~/.syncore-ylx/experts/<expert-id>/.octop/checkpoints.sqlite
```

4. 把上一步快照恢复到全新目录，在副本上启动 0017 pre-contract 验收模式。该模式只允许在恢复副本运行，不应用 0018，也不删除旧 Home：

```bash
SYNCore_DATA_DIR=<restore-dir> SYNCore_H2_PRECONTRACT_ACCEPTANCE=1 \
  mise exec -- uv run --directory app/backend --no-sync \
  uvicorn main:app --app-dir src --host 127.0.0.1 --port 8000
```

   完成 API/浏览器/历史恢复验收与恢复演练，把结果写成两份 JSON 报告（bodies 见 12.3）。报告必须引用上一步的 `backup_id`，P0/P1 都为 0；验收写入只发生在恢复副本，生产库保持停写。
5. 显式应用 0018，并在同一命令内清理登记旧 Home：

```bash
PYTHONPATH=app/backend/src mise exec -- uv run --directory app/backend --no-sync \
  python ../../scripts/h2_contract_apply.py \
  --data-dir ~/.syncore-ylx \
  --backup-dir ~/.syncore-ylx/migration-baselines/<backup-id> \
  --acceptance-report ~/.syncore-ylx/evidence/acceptance.json \
  --recovery-report ~/.syncore-ylx/evidence/recovery.json \
  --apply
```

6. 重新启动 Host。若数据库在 0018，普通启动会继续应用 0019+ 功能迁移（该切片完成时结束于 0028）后再 bootstrap；0017 及更早的库仍不会跨过 contract 闸门。正常 bootstrap 只创建/读取 WRC 与 Expert；新 Workspace 不再写旧 Profile 镜像。

### 12.3 证据格式

E4 验收报告：

```json
{
  "format": "syncore-h2-acceptance-report",
  "version": 1,
  "status": "passed",
  "p0": 0,
  "p1": 0,
  "e0_backup_id": "<backup-id>",
  "checks": [
    {"id": "workspace_history", "status": "passed"},
    {"id": "expert_history", "status": "passed"},
    {"id": "checkpoint_memory", "status": "passed"},
    {"id": "backup_restore", "status": "passed"},
    {"id": "browser_no_profiles", "status": "passed"},
    {"id": "legacy_cleanup_safety", "status": "passed"}
  ]
}
```

恢复演练报告：

```json
{
  "format": "syncore-h2-recovery-drill",
  "version": 1,
  "status": "passed",
  "backup_id": "<backup-id>",
  "restored_schema_version": "0017_h2_rewrite_history_ownership",
  "integrity_check": "ok",
  "foreign_key_violations": 0,
  "history_verified": true,
  "checkpoint_memory_verified": true
}
```

### 12.4 闸门检查

`--apply` 在 0018 DDL、文件复制和旧 Home 删除之前依次校验：

- pre-contract 快照目录存在，`manifest.json` 自摘要、文件 hash、SQLite integrity/外键和迁移基线全部通过；
- 基线 `schema_version` 为 0017，备份数据库仍含 `agent_profiles` 与 `legacy_profile_expert_map`；这是 0017 快照而非原始 E0 v2；
- 基线 Agent Home 已位于 `experts/<id>` 与 `workspaces/<id>/runtime`，且与当前文件 hash 一致（快照后不得继续写入生产库或 Home）；
- 当前生产库 `workbench.db` 与该快照中六张稳定旧表（`agent_profiles`、`conversations`、`runs`、`messages`、`artifacts`、`legacy_profile_expert_map`）的列结构、行数和内容摘要一致；E4 只在恢复副本执行，若当前库在此之后新增/删除/修改任一稳定旧表即失败，提示重新停写并重做快照。04 只改 WRC/Expert 运行数据，不参与该比较，因此新 Home 复制不会误报；
- E4 报告格式/版本正确，`status=passed`，`p0=0`、`p1=0`，`e0_backup_id` 与 manifest 的 `backup_id` 一致，六个验收项全部 passed；
- 恢复报告引用同一 `backup_id`，恢复 schema 为 0017，`integrity_check=ok`、外键违规 0，历史与 checkpoint/memory 均已验证。

任一项失败时命令返回非零且不修改 schema。0018 DDL 中途失败由迁移事务整批回滚到 0017；旧 Home 保持不动。清理阶段失败时 0018 保持已应用、manifest 保留，修复路径后再次执行同一 `--apply` 只重试清理。

兼容旧 0017 开发库：若数据库已应用 review 前的 0017、缺少 `runs.scope_kind/scope_id` 或 `experts.source_workspace_id/working_root`，0018 预检会先补列、回填 scope/来源 Workspace 与工作根，再执行 contract；无法回填（缺少映射/所有权不一致）时仍失败关闭。该兼容只处理字段补齐，不替代 pre-contract 快照和 E4 证据。

限制：这种旧 0017 开发库不能直接运行 pre-contract E4。pre-contract 启动会检查 review 后的 0017 字段，缺失时以 `h2_precontract_schema_legacy` 失败关闭；必须先走显式 contract 补列，或从迁移前备份恢复并重新构建 0017 副本。不要用旧 0017 启动验收再据此生成 E4 报告。

新 Home 与 schema：

- Expert 直属 Home 为 `experts/<expert-id>`，来源 Workspace 与受管工作根保存在 `experts.source_workspace_id` / `experts.working_root`；RuntimeIdentity、Run Snapshot 与 Artifact 下载不再查旧映射。
- Workspace 默认运行 Home 为 `workspaces/<workspace-id>/runtime`；WRC 只保留 `runtime_id/runtime_home` 等新字段。
- `conversations` 与 `artifacts` 由“恰好一个所有者”检查约束保护；旧 `profile_id` 不存在。

失败与恢复：

- 0018 是 contract 迁移，`downgrade` 明确失败；不要尝试降级或手工重建旧表。
- 证据失败、DDL 失败或清理失败都保留当前数据库与旧 Home。恢复到 H2 前身份只能使用原始 E0 v2；恢复到 0017 contract 前结构使用 pre-contract 快照，两者按第 5/6 节恢复到全新目录，再启动当前 Host。
- 该切片完成时的迁移记录：受控 0015 数据集 + 真实 Provider 的 Host/浏览器 E4 已通过，旧表/旧列/旧映射/旧 Home 已删除，post-09 备份恢复通过；详细证据摘要见[H2 证据索引](../work/h2/evidence/README.md)。
- 删除成功后才可在验收记录中标记 H2 出口完成；旧备份仍需按保留策略保存。

验证入口：

- `test_h2_ticket09_contract.py`：旧库升级到 post-09、旧表/旧列/映射消失、历史消息/Run/Artifact 与所有者保留、外键检查通过；WorkspaceRetention 的旧 Expert profile_id 值映射到新 expert_id；Run 的 scope_kind/scope_id 与所有权一致；缺映射/活动 Run 时 0018 不留下半删结构；真实 `python -m alembic -c <临时 ini> upgrade head` 在 env.py 被拒绝、revision 保持 0017；旧 0017 开发库缺 review 列时补列回填后再 contract；空库 `--initialize-empty` 成功而带旧数据时失败；在多次表重建后注入 DDL 失败，断言 revision 仍为 0017、旧表/旧列/旧 Home 完整且临时表不残留。
- `test_h2_ticket09_acceptance.py`：直接调用 `h2_contract_apply.py --prepare` 成功；普通空库和旧库启动都停在 0017 且不删旧 Home；`SYNCore_H2_PRECONTRACT_ACCEPTANCE=1` 只在 0017 恢复副本上开放 API 读取，不应用 0018；缺证据/无效 manifest/P0 报告在 DDL 前失败；快照后新增 Message 或删除映射行触发 `h2_contract_current_db_changed`，恢复稳定旧表后才通过；有效证据才升级并清理；cleanup pending 无闸门不重试、清理失败可重试且不重跑 DDL；Workspace 与 Expert 历史数据可读、`/profiles` 404、post-09 备份/临时恢复与旧 Home 失败门禁。
- `tests/e2e/precontract.spec.ts`：先生成 0017 pre-contract 快照，再用 `restore_backup` 恢复到独立目录，复制并重定位 Agent Home/Workspace，把副本 DB 的 WRC/Expert Home 指到副本内；在副本上启动真实 uvicorn 与生产构建，浏览器读取 Workspace/Expert 历史并实际请求 `/experts`；测试前后断言生产数据根、生产 Host DB、生产 Workspace 与 Agent Home 内容 hash 完全不变，生产 revision 仍为 0017。
- `test_backup.py`：0017 E0 备份与 post-09 必需表、manifest 所有权摘要、缺表、外键与恢复一致性。


## 13. 0019 功能迁移、Expert CRUD 与直属 Conversation

> 适用版本：0018 已应用之后的普通功能演进。0019 不修改 0018 的不可逆 contract 语义，也不改变 0017 旧库的闸门。

### 13.1 启动策略

- 当前库 revision 为 0017 或更早：普通启动只升到 0017 并停止，仍要求显式 contract。空库同样停在闸门，不能通过普通启动直接初始化 0018。
- 当前库 revision 为 0018 或更新：普通启动继续应用后续功能迁移。本切片完成时为 `0021_h2_run_attempts`；后续切片见下文，再执行 bootstrap；0018 已删除的旧表不会被重新创建。
- 直接 `alembic upgrade head` 仍会被 env.py 的 0018 contract 检查拦截；只有受控 contract 命令或“当前 revision 已 >=0018”的启动路径可以越过 0018。
- 0019 是普通功能迁移，失败时整批回滚且 revision 不前进；升级前仍建议保留 0018 备份，尤其是大量 Expert/Conversation 数据。

### 13.2 0019 结构变化

- `experts` 以表重建增加 `kind IN ('builtin','custom')` 检查，以及 `source_workspace_id` / `working_root` 必须同时存在或同时为空的检查。
- Expert 名称选择不唯一，调用方以 ID 标识；新增名称、归档和来源 Workspace 索引。
- `conversations` 新增 `(expert_owner_id, updated_at DESC)` 部分索引，只覆盖未归档的 Expert 直属会话，用于专家历史列表。
- 0019 不删除 Expert Home、Conversation 或历史 Run；归档只是状态变化。

### 13.3 API 行为

- `POST /api/workbench/experts` 只创建 `kind=custom` 用户 Expert。来源 Workspace 可取显式 `source_workspace_id`，缺省为当前活跃 Workspace；`working_root` 由来源 Workspace 的 `root_path` 派生，客户端不能直接写入。创建成功后建立 `<data_dir>/experts/<expert-id>`（0700）并登记迁移 journal；Home 创建失败会补偿删除数据库行。
- `GET/POST /api/workbench/experts` 与 `GET/PATCH /experts/{id}` 读取/更新用户 Expert；default Workspace runtime config 不出现在 Expert API。
- `PATCH` 中 name/description 不改变 `runtime_revision`；prompt/provider/model/thinking/reasoning 的实际变化才递增。活动 Run 只阻止执行配置 material change；名称/描述可更新。
- `POST /experts/{id}/archive` 在存在活动 Run 时返回 `expert_busy`；归档后不能创建新直属会话或发起新 Run，但历史 Conversation 与 Snapshot 仍可读。`unarchive` 恢复后重新允许新建/执行。
- `POST /experts/{id}/conversations` 创建 `workspace_id=NULL`、`expert_owner_id=expert_id` 的直属 Conversation；`GET /conversations?expert_owner_id=...` 只按 Expert 过滤，Workspace 与 Expert 过滤参数不能同时提供。
- 专家直属 Conversation 复用现有 Run 路径：发送消息、取消、HITL、Artifact 与恢复均由 Run 的 Expert RuntimeIdentity 与 `experts/<id>` Home 解析；不同 Expert 的 Home 与 memory namespace 隔离。

### 13.4 验证入口

- `app/backend/tests/test_h2_f01_migrations.py`：0018 库正常升级到 0019、0017 闸门保持、0018 后 `run_migrations(..., "head")` 可继续、0019 约束与直属会话索引。
- `app/backend/tests/test_h2_f01_expert_crud.py`：创建/Home/来源工作根、名称重复、Provider 绑定、展示字段与 revision、活动 Run、归档历史、直属多会话过滤、Run/HITL/Artifact/取消与隔离。
- `app/frontend/src/app/ExpertSettings.test.tsx`、`app/frontend/src/app/App.test.tsx`、`app/frontend/tests/e2e/expert-crud.spec.ts`：设置页 Expert 管理、直属会话入口与浏览器清理。
- `test_h2_ticket09_acceptance.py` 与全量后端测试：验证普通启动在 0018 后继续到功能 head，同时 0017 仍停闸门。

### 13.5 边界

本票（F01）只完成 Expert CRUD 与专家直属多 Conversation；F02 已在 13.6 补齐 WorkspaceExpert 生命周期，F04 已在第 14 节补齐 RunAttempt/ExecutionSnapshot/AgentInvocation 基础，F07 已在第 15 节补齐 MemoryCommit，F05 已在第 16 节补齐受控 ask_expert 子调用，F03 已在第 17 节补齐 ConversationParticipant 与 next_composition 草稿。WorkspaceExpert 主执行者和 RunComposition 分别见 §18 和 §19。不能据这些切片推断已支持记忆自动注入、专家互调与多级调用树。

### 13.6 F02 WorkspaceExpert 生命周期

- `POST /api/workbench/workspace-experts` 以 `workspace_id`、`expert_id` 和可选 `config_overrides` 加入实例；Workspace 必须活跃，Expert 必须存在且未归档，活跃 `(workspace_id, expert_id)` 唯一。
- `GET /api/workbench/workspace-experts?workspace_id=...` 默认返回活跃实例，`archived=true` 返回已归档历史；详情、配置更新、`sync`、`archive`、`DELETE` 均使用实例 ID。
- 创建实例固定当前 `expert_revision`，建立 0700 `workspaces/<workspace-id>/runtime/participants/<instance-id>`；0029 起同时保存执行配置。Expert 更新不会自动同步，只有 `POST .../sync` 才提升 revision；存量实例处理见 §21。
- 实例所属 Workspace 存在活动 Run 时，配置更新、同步、归档与删除返回 `workspace_expert_busy`；归档实例仍有详情可读，但退出活跃列表。
- 删除要求先归档，前端必须二次确认并提示 runtime/checkpoint 不可恢复；后端先把 runtime 重命名到隔离目录，DB 删除提交后才清理，事务失败会恢复原目录。只移除该实例 runtime 和 `conversation_participants` seam，保留 Expert、其他实例、Workspace runtime/共享记忆与用户文件。
- `config_overrides` 是 typed `WorkspaceExpertConfigOverrides`，当前只允许 `prompt/model/provider_id/thinking/reasoning_level`；schema 未知字段和运行时白名单共用 `workspace_expert_config_invalid`。
- 归档实例只设置 `archived_at` seam 并退出活跃列表；F02 不实现参与关系，归档后禁止加入新 Conversation 由 F03/0022 承接并已实现。
- 验证入口：`app/backend/tests/test_h2_f02_workspace_expert_lifecycle.py`、`app/frontend/src/app/ExpertSettings.test.tsx`、`app/frontend/tests/e2e/expert-crud.spec.ts`（WorkspaceExpert 用例）。

## 14. 0021 RunAttempt、ExecutionSnapshot 与 AgentInvocation

> 适用版本：0020 已应用之后的普通功能演进。0021 不修改 0018 的不可逆 contract 语义，也不改变 0017 旧库的闸门。

### 14.1 启动与迁移

- 0021 引入时该切片普通启动应用到 `FUNCTIONAL_HEAD=0021_h2_run_attempts`；随后 0024 接续、0025 合并、0026/0027/0028 继续推进。该切片完成时的功能 head 为 `0028_h2_snapshot_prompt`（§20）。0017 及更早仍停在 contract 闸门。
- 0021 创建 `execution_snapshots`、`run_attempts`、`agent_invocations`，并为 `run_events`、`approvals`、`artifacts` 增加可空 `attempt_id` 与索引。
- 历史 Run 回填第 1 个 Attempt 和唯一 Snapshot；历史审批、产物与事件回填到该 Attempt。旧 Run 列保留为兼容投影，不在迁移中删除。
- 失败整批回滚且 revision 不前进；升级前建议保留 0020/0018 备份。0021 是普通功能迁移，回滚需整体回退代码、生成物与 0021。

### 14.2 运行语义

- 每次实际执行先创建 RunAttempt 与唯一 ExecutionSnapshot；Snapshot 保存 scope、模型、policy/policy_hash、capabilities、runtime_revision、config_hash、working_root/runtime_home 与 memory namespace。
- 普通 HITL 在原 Attempt 内运行 ⇄ 等待审批；取消结算当前 Attempt；重启恢复、终态重试或替换执行配置创建新 Attempt 与新 Snapshot。
- 每个 Run 最多一个活动 Attempt（部分唯一索引）。Run 展示状态由全部 Attempt 汇总（`cancelling` 为资源结算宽限期），旧路由不得直接改写。
- 重启恢复扫描当前 Attempt 的持久事件：存在未结算 `tool.started`（无 completed/failed/cancelled）或运行时 unknown 标记时，Run/Attempt 置 `unknown_side_effects=True`，原因为 `backend_restart: unsettled_tool_calls: <ids>`。
- `POST /api/workbench/runs/{run_id}/retry` 只接受已结算且无未知副作用的 Run；unknown 时返回 `run_unknown_side_effects`。
- `POST /api/workbench/runs/{run_id}/settle-unknown` 接收 `actor/result/note`，`result ∈ no_effect|handled|abandoned`；写入 `run.unknown_side_effects_settled` 事件后才清除 Attempt unknown 标记，并在 RunAttemptDTO 暴露 `unknown_settled_at/by/result`；新 Attempt 不重放旧工具。
- RunEvent seq 跨 Attempt 单调；事件、Approval、Artifact 与 AgentInvocation 都带真实 attempt_id。

### 14.3 兼容性

- 0017 pre-contract 只读验收仍可在旧 schema 读取历史 Run/消息/Artifact；Attempt 表缺失时快照不附加 Attempt 层，不创建 0021 表。
- 备份必需表按 revision 条件扩展：0017/0018 基线与旧备份不要求三张新表；revision≥0021 时必须包含。
- 旧 RunDTO 字段保留；新增 `active_attempt_id`、`attempts`、Attempt/Snapshot DTO 与 `attempt_id` 均为可空/默认字段。
- 0017 历史仓储用例只在测试库补可空 `attempt_id` 列以兼容新 ORM；它不改变 0017 所有权、profile 回填或降级断言，也不是生产迁移路径。

### 14.4 验证入口

- `app/backend/tests/test_h2_f04_run_attempts.py`：状态机、准入、HITL、取消、持久 tool.started 重启检测、retry 拒绝、人工结算、新 Attempt 不重放、Invocation 与 0020→0021 回填/降级。
- `app/backend/tests/test_h2_f04_run_api.py`：Run/Attempt 两层 API、事件 attempt_id、跨 Attempt seq、settle-unknown 与 retry。
- 全量后端、Ruff、前端 tsc/Vitest/build、Playwright、OpenAPI/TS、契约、备份恢复与 H2 验收矩阵。

## 15. 0024 MemoryCommit 与长期记忆写入

> 适用版本：0021 已应用之后的普通功能演进。0022 与 0024 均从 0021 分叉；0025_h2_participants_merge 以双父合并，该切片完成时唯一 head 为 0025；F06 后为 0026（§18），F09 后为 0027（§19），F10 后为 0028（§20）。旧 0024 库升级到 0025 时由 Alembic 补跑 0022，不存在 0023 迁移。

### 15.1 启动与迁移

- revision 为 0018 或更新时，普通启动继续应用后续功能迁移；0017 及更早仍停在 contract 闸门。
- 0024 创建 `memory_commits`，owner_kind 仅 `expert`/`workspace`；约束拒绝 `workspace_expert`、非法 actor/review 状态与非正 revision。0024 的 down_revision 保持 0021，0025 再与 0022 合并。
- 表保存来源 Conversation/Run/Attempt、actor、内容 SHA-256、owner 内唯一 revision、review_status、supersedes/copied_from、幂等键、审查/撤销/软删除 actor 与时间。来源 ID 为审计链，不对 Conversation 建级联外键，避免删除对话时丢失来源 ID。
- 失败整批回滚且 revision 不前进；升级前保留 0021/0018 备份。降级 0021 会删除该表，只用于受控验证/回退，不恢复已删除内容。

### 15.2 写入、审查与隔离

- 只有 `POST /api/workbench/memory-commits`（application MemoryCommit 用例）写入；runtime/execution/checkpoint 没有写表路径，普通 Run/checkpoint 不自动产生提交。
- 来源 Conversation 必须与 owner 同作用域；只提供 Run/Attempt 时由应用补齐 Conversation/Run；runtime actor 至少提供一个来源 ID。
- revision 由 owner 内当前最大值递增；`supersedes_id` 必须指向同一 owner 且未撤销/删除。相同幂等键与相同内容/actor/来源重放返回原提交，不同内容返回 `memory_commit_idempotency_conflict`。
- 列表/读取/审查/撤销/删除都必须带 `owner_kind`+`owner_id`；跨作用域读取返回 `memory_commit_not_found`。审查、撤销、删除仅允许 `actor_kind=user`。
- 跨作用域复制使用 `POST /api/workbench/memory-commits/{id}/copy`：源必须已审查通过且未撤销/删除，目标必须不同；副本保留来源链与 `copied_from_id`，重新进入 `pending`，不做后台同步。
- 删除是软删除；撤销/删除保留内容 hash 与来源链，默认列表隐藏，`include_revoked/include_deleted` 可审计读取。
- Workspace 永久删除在同一事务硬删除该 owner 的 memory_commits，保留其他 owner 与跨作用域副本；备份必需表按分支判定：0022 要求 `conversation_participants`，0024 要求 `memory_commits`，0025 两者都要求，旧 0024 不会被误判为已含参与者表。

### 15.3 前端与契约

- 设置页“长期记忆”按当前 Workspace 或 Expert 选择 owner，列出 revision/审查/来源链，提供显式提交、通过/拒绝、撤销与删除；不提供 checkpoint 提升按钮。
- OpenAPI 快照与 TypeScript 由 `pnpm generate:contracts` 生成；新增 DTO 为 MemoryCommitDTO/Create/Review/Actor/Copy。

### 15.4 验证入口

- `app/backend/tests/test_h2_f07_memory_commits.py`：来源链、hash/revision、并发幂等回读、owner 隔离、WorkspaceExpert 拒绝、runtime 来源、审查/复制/撤销/软删除、Workspace 永久删除清理 owner 记忆后的备份/恢复、runtime/checkpoint 排除。
- `app/backend/tests/test_h2_f07_migrations.py`：0018→0025 merge、继续推进到该切片完成时的 head 0028、0021→0022→0025 与 0021→0024→0025、旧 0024 补 participants/next_composition、ORM/迁移索引一致、约束、软删除复制目标与 merge 降级再升级。
- `app/backend/tests/test_backup.py`：0022/0024/0025 分支感知必需表、缺表拒绝、owner 统计与恢复后来源链。
- `app/frontend/src/app/MemorySettings.test.tsx`：owner 列表、提交、审查与撤销请求。

## 16. 0021 上的受控 ask_expert 子调用

> 适用版本：0021 已应用；该切片基于 0025 集成链。该切片完成时的功能 head 为 `0028_h2_snapshot_prompt`（§20）。本步骤不新增 Alembic revision，不改变 0018 contract 或 0017 闸门。

### 16.1 前置条件

- 父 Run 必须是普通 Workspace Conversation 的主 Agent，且处于活动状态；专家直属 Run 不挂载 `ask_expert`。
- 目标 WorkspaceExpert 必须未归档、属于父 Run 的 Workspace，其 Expert 与 Workspace 也必须未归档；实例 runtime Home 必须存在。
- 父 Run 的 Workspace 不应在调用期间更新、同步、归档或删除该实例；Workspace 活动 Run 会被既有 F02 约束阻止这些变更。

### 16.2 运行语义

- 主 Agent 只能传入 `workspace_expert_id` 与 `task`；run/attempt/conversation/workspace/memory 上下文由 Host 注入，模型不能指定或覆盖。
- 子调用创建一条 `agent_invocations`，使用实例 runtime Home、实例 ID 作为独立 runtime identity、独立 `invocation_thread_id`，并继承父 Run 的 Workspace memory namespace。
- 不创建 Conversation、不写私有长期 memory，不把子文本当作父 Run 的消息 delta；最终文本只作为 `ask_expert` tool result 返回主 Agent。
- 事件写入父 Run：`invocation.started/completed/failed/cancelled/timed_out` 与子工具事件；顶层是父 Run 的 `run_id/attempt_id`，payload 带 `invocation_id/parent_invocation_id/workspace_expert_id`。
- 父 Run 取消会取消子流并结算 Invocation；子工具已接受但结果丢失时 Invocation 落 `interrupted`，父 Run 同步 `interrupted` 且 `unknown_side_effects=True`，retry 被阻止。

### 16.3 失败与回滚

- 未登记 ID、跨 Workspace、归档实例/Expert/Workspace、非主 Agent 或子调用继续派生均失败关闭，不创建 Invocation 或子 Conversation。
- 子调用超时落 `timed_out`，父 Run 可继续；若超时前已有未完成子工具，则按未知副作用处理。
- 子流正常结束但仍有已接受子工具没有 `tool.completed/tool.failed` 时，先取消子 runtime，再按未知副作用结算 Invocation 与父 Run；不得把缺失结果当成成功。
- 无需数据回滚；代码回滚时保留 `agent_invocations` 历史行仍可读，不能自动重放未知副作用。

### 16.4 验证入口

- `app/backend/tests/test_h2_f05_ask_expert.py`：成功回传、Invocation 关联/独立 thread/共享 memory、无侧栏会话、权限与归档拒绝、工具上下文、父 Run 取消、超时、异常与子流正常结束但工具未结算的未知副作用、trace/日志关联。
- `app/frontend/src/features/conversation/RunTrace.test.tsx`：调用树状态与错误展示。
- OpenAPI/TS 生成、contracts、全量后端、Ruff、前端 tsc/Vitest/build 与文档/架构检查。

## 17. 0022 ConversationParticipant 与 next_composition

> 适用版本：0021 已应用之后的普通功能演进。0022 从 0021 升级；该切片基于 0024 接续并经 0025 合并的链路，该切片完成时功能 head 已到 `0028_h2_snapshot_prompt`（§20）。0022 不修改 0018 的不可逆 contract 语义，也不改变 0017 旧库的闸门。

### 17.1 启动与迁移

- revision 为 0018 或更新时，普通启动继续应用后续功能迁移；0022 与 0024 均从 0021 分叉，0025 合并两条分支，0026 再放宽 Run scope。0017 及更早仍停在 contract 闸门。
- 0022 为 `conversations` 增加可空 `next_composition JSON`，创建 `conversation_participants` 表、`(conversation_id, workspace_expert_id)` 唯一索引与两个外键级联索引。迁移不回填历史参与者或草稿。
- 失败整批回滚且 revision 不前进；升级前建议保留 0021 备份。降级只移除 0022 结构并保留历史 Conversation/Run 数据。

### 17.2 API 与语义

- `GET/POST /api/workbench/conversations/{id}/participants` 与 `DELETE .../participants/{workspace_expert_id}` 查询、加入、移除参与者；重复加入/移除幂等。
- 参与者只允许 Workspace Conversation 的活跃实例：Conversation 与实例必须在同一 Workspace、实例与 Conversation 未归档；否则返回 `conversation_not_workspace`、`workspace_expert_workspace_mismatch`、`workspace_expert_archived` 或 `conversation_archived`。
- 活动 Run（pending/running/waiting_for_approval/cancelling）阻止新增参与关系、移除和 next-composition 修改，返回 `conversation_busy`；已存在的重复 attach 是无操作。
- `PATCH /api/workbench/conversations/{id}/next-composition` 接收 `primary_workspace_expert_id` 与 `participant_workspace_expert_ids`；只允许已加入且未归档的参与者，主执行者必须在列表中；空主执行者与空列表表示回到 Workspace 主 Agent。规范化后写入 JSON，不改变 Conversation 所有权。
- ConversationDTO 与 Snapshot 返回 `participants` 摘要与 `next_composition`；检查器「计划」页显示组合摘要、主执行者选择与参与者勾选器。参与者变化只影响后续 Run，历史 Run/Attempt 快照不变。

### 17.3 归档与删除

- 实例归档保留参与关系供历史读取，但会从所有 Conversation 的 next_composition 中移除该实例并清理失效主执行者；归档实例不能再次加入。
- 实例删除移除其参与关系；Conversation 删除与 Workspace 删除清理对应参与者。Expert、Workspace 共享记忆、用户文件和其他实例不受影响。
- Conversation 归档保留参与者历史摘要但禁止修改；恢复后重新按活动 Run 规则允许编辑。

### 17.4 验证入口

- `app/backend/tests/test_h2_f03_participants_composition.py`：0021→0022 升级/降级、唯一约束/外键、参与者 API 幂等、活动 Run 冲突、Workspace/归档边界、next_composition 规范化与快照摘要、实例归档/删除和 Conversation/Workspace 清理。
- `app/frontend/src/features/conversation/ConversationComposition.test.tsx`：组合摘要、主执行者选择、按需读取实例与活动 Run 禁用。
- 全量后端、Ruff、前端 tsc/Vitest/build、OpenAPI/TS、契约、备份/迁移、边界、内部架构与文档检查。

### 17.5 边界

本票只完成 ConversationParticipant 与 next_composition 草稿，不实现 ask_expert 子调用、直接切换主执行者、RunComposition 固化、ExecutionSnapshot 参与者投影或 MemoryCommit。参与者关系和草稿不能作为 Run 已切换执行的证据。

## 18. 0026 WorkspaceExpert 主执行者切换

> 适用版本：0025 已应用之后的普通功能演进。0026 从 0025 升级，不改写 0018 contract 或 0017 闸门；团队编排仍未实现。

### 18.1 启动与迁移

- revision 为 0018 或更新时，普通启动继续应用后续功能迁移；0017 及更早仍停在 contract 闸门。
- 0026 以 SQLite 表重建方式把 `runs.scope_kind` 的 CHECK 从 `workspace/expert` 放宽为包含 `workspace_expert`；列、`uq_run_operation`、活动 Run 部分唯一索引与外键保持，迁移末尾校验 `foreign_key_check`。
- `execution_snapshots.scope_kind` 自 0021 起无该 CHECK，无需重建；Run 与 Snapshot 共用同一 scope_kind。备份必需表不变，因为 0026 不新增表。
- 降级 0026 前先统计 `runs.scope_kind='workspace_expert'`；存在此类历史时拒绝并提示人工审查，只有计数为 0 才恢复旧 CHECK。失败整批回滚，revision 不前进。

### 18.2 切换与执行语义

- `PATCH /conversations/{id}/next-composition` 仍要求无活动 Run；主执行者必须已加入参与者、实例与 Conversation 同 Workspace、实例与所属 Expert/Workspace 未归档。活动 Run 返回 409 `conversation_busy`。
- 下一次 `POST /conversations/{id}/runs` 创建 Attempt 时解析 `primary_workspace_expert_id`：RuntimeIdentity 使用实例 ID、实例 `runtime_home`、固定 `expert_revision`，以及 `config_overrides` 覆盖后的 prompt/provider/model/thinking/reasoning；Workspace 文件/网络/预算策略不变。准入 `prepare_request` 与 Snapshot 使用同一 Workspace 共享 memory namespace，prepared/config_hash 与 Attempt Snapshot 一致；ask_expert 子请求在 prepare 前注入父 Run namespace。
- ExecutionSnapshot 的 `scope_kind=workspace_expert`、`scope_id/runtime_id` 为实例 ID；`working_root` 为 Workspace 根，`memory_namespace` 与普通 Workspace runtime 相同，不读取 Expert 直属 memory。`config_hash` 指纹包含 scope、policy、模型、提示词与 runtime_revision。
- 执行循环只消费 Snapshot；`allow_ask_expert` 仅对 `scope_kind='workspace'` 的主 Agent 为真，WorkspaceExpert 主执行者不能继续派生专家。不创建侧栏 Conversation。
- Conversation 所有权仍是 Workspace；历史 Run/Attempt/Snapshot 不因后续切换变化。重试/恢复沿用原 Snapshot 的 WorkspaceExpert 身份，普通 HITL/取消仍结算当前 Attempt。
- 前端组合选择器切换 primary 时保留仍活跃的参与者；运行轨迹过程详情展示历史 Attempt 的 scope/runtime/model，不把当前草稿回填到历史。

### 18.3 验证入口

- `app/backend/tests/test_h2_f06_workspace_expert_main_switch.py`：普通 Workspace 无参与者运行、切换后的 Fake Runtime scope/runtime_home/prompt/model、config_overrides、共享 memory 与 Expert 直属隔离、历史 Snapshot 不变、活动 Run 409、归档/跨 Workspace 实例拒绝、取消/恢复/重试，以及 0026 升级/降级保护。
- `app/frontend/src/features/conversation/composition.test.ts` 与 `RunTrace.test.tsx`：主执行者切换保留参与者、历史执行者摘要。
- 全量后端、Ruff、前端 tsc/Vitest/build、OpenAPI/TS、contracts、备份/迁移、边界、内部架构与文档检查。

## 19. 0027 请求级 RunComposition

> 适用版本：0026 已应用之后的普通功能演进。0027 从 0026 升级，不改写 0018 contract 或 0017 闸门；团队编排仍未实现。

### 19.1 启动与迁移

- revision 为 0018 或更新时，普通启动继续应用后续功能迁移；0017 及更早仍停在 contract 闸门。
- 0027 为 `runs` 与 `execution_snapshots` 增加可空 `composition_json JSON`。迁移按每个历史 Run 已持久化的 `scope_kind/scope_id/workspace_id/runtime_revision/created_at` 生成 legacy composition：主执行者为原 scope、参与者为空，hash 由固定字段重新计算；同一 Run 的所有历史 Snapshot 写同一组合。迁移不读取 Conversation 当前草稿。
- 组合列刻意不作为 ORM 常规列：仓储按目标 schema 是否含该列读取/写入，保证 0017/0018 只读路径不会出现 `no such column`。测试用 `create_all` 会显式补列。
- 降级 0027 删除两列并丢失请求级组合，重新升级只回填 legacy 形状，不伪造参与者；需要保留组合审计时先备份并整体回退代码/生成物，不能只降级 revision。

### 19.2 冻结与读取语义

- Run 准入在运行身份临界区内同时读取 `Conversation.next_composition` 与 `conversation_participants`，生成 `primary_kind/primary_id/participant_workspace_expert_ids/requested_revision/created_at/hash`。参与者必须已加入当前 Conversation、属于同一 Workspace，且实例与 Expert 未归档；WorkspaceExpert 主执行者仍校验实例 runtime Home。
- 无专家主执行者时 primary_kind=`workspace`、primary_id 为 Workspace ID；专家直接主执行时为 `workspace_expert`，primary_id 为实例 ID。Expert 直属 Conversation 为 `expert`，参与者为空。`requested_revision` 取冻结执行身份的 runtime_revision/expert_revision。
- 创建 Run 与首个 Attempt 后写 `run.composition_selected` 持久事件，payload 含 run_id、attempt_id、composition_hash 与完整组合；Run seq 与事件序号在同一事务内推进。
- 幂等重放必须先于组合解析：同一 operation_id 已完成 Run 的重放直接返回原 Run 并补齐 Attempt，即使 Expert/WorkspaceExpert 随后归档；不同消息仍按原 operation_id 冲突失败。
- 取消与 retry 不改变 Run 组合：取消只推进 Run/Attempt 状态；retry 新建 Attempt/Snapshot 时继承 Run 的冻结组合。
- `RunDTO`、`ExecutionSnapshotDTO` 和 Conversation Snapshot 的 runs 返回 `composition`；后续修改 next_composition 只影响新 Run，历史 Run/Snapshot 与事件不变。只有旧 schema 缺列或 0027 行为 NULL 时才按 scope 回退 legacy；非空但 hash/字段损坏的组合返回不可用，禁止静默伪造历史。
- 前端 RunTrace 展示冻结主执行者、参与者数量与组合 hash 前缀；它展示 Run/Snapshot 事实，不把当前草稿回填历史。

### 19.3 失败与回滚

- 参与者不在当前 Conversation、跨 Workspace、实例或 Expert 归档时创建 Run 失败关闭，不产生 Run、Attempt 或组合事件。
- Run 创建、Attempt/Snapshot、组合事件与用户消息在同一事务内；失败整批回滚，不留下孤立 Attempt 或已消费序号。
- 代码回滚时保留 0027 列仍可读；降级 0027 会删除组合列，历史 Run 只能重新按 legacy 形状回填，不能恢复当时参与者。

### 19.4 验证入口

- `app/backend/tests/test_h2_f09_run_composition.py`：领域 hash/严格校验、普通 Workspace、参与者 roster、F06 专家切换、ask_expert 父 Run、草稿变更不影响旧 Run、legacy 回填、0026↔0027 升降级、已归档 Expert 的幂等重放、损坏组合失败关闭与 retry/cancel 组合不变。
- F04/F06/F07 迁移 head 断言、`test_workbench.py` 事件顺序与 `test_g3a_event_persistence.py` 序号回归已同步计入 `run.composition_selected`。
- `app/frontend/src/features/conversation/RunTrace.test.tsx`：组合摘要；OpenAPI/TS、contracts、全量后端、Ruff、前端 tsc/Vitest/build、迁移/备份、边界、内部架构与文档检查。
- `app/frontend/tests/e2e/h2-acceptance.spec.ts`：11 条隔离数据根 H2 验收，auto fixture 对每条断言无 `/profiles` 与 console/page error；覆盖组合冻结、Snapshot participants、活动 Run 409、config_overrides/显式 sync、多 Workspace 实例各自执行并以 Snapshot `runtime_home/memory_namespace` 和真实 checkpoint SQLite 行验证隔离、归档后 Run/Attempt/Snapshot 回读、实例删除清理、MemoryCommit API/DB owner 隔离、390px 与记忆深链刷新。
- `SYNCORE_FAKE_CHECKPOINTS=1` 只在 E2E 启动脚本设置，Fake Runtime 据此在实例/Expert 的真实 runtime Home 写 `.octop/checkpoints.sqlite` 行；生产运行不设置，也不改变产品 API 或迁移数据。

## 20. 0028 Snapshot prompt 冻结与 Expert 生命周期加固

> 适用版本：0027 已应用之后的普通功能演进。0028 从 0027 升级，不改写 0018 contract 或 0017 闸门。

### 20.1 启动与迁移

- revision 为 0018 或更新时，普通启动继续应用后续功能迁移；0017 及更早仍停在 contract 闸门。
- 0028 为 `execution_snapshots` 增加非空 `system_prompt` 与 `prompt_hash`。新 Run 准入解析完整 prompt（含 A2UI 后缀）后一次写入；HITL 恢复、retry 与 Runtime Adapter 只读 Snapshot。
- 历史 Snapshot 无法还原当时完整 prompt；升级时覆盖 Workspace/WorkspaceExpert/Expert 三类 scope，从当前 WRC/Expert/WorkspaceExpert override 做一次显式回填并计算 hash。A2UI 开启的历史行追加升级时当前 A2UI snippet；历史逐字后缀不可恢复是明确降级策略，当前 snippet 无法生成时迁移失败关闭，不静默省略。该回填是迁移时兼容动作，不是运行时读取 live Expert。
- 0028 同时放宽 `experts` 的来源/工作根成对约束：允许来源 Workspace 永久删除后 `source_workspace_id=NULL` 且保留 `working_root`。Expert 定义、Home 与历史 Run 不随 Workspace 删除。降级前如存在这类独立 Expert 会拒绝，需先人工确认来源语义。
- 降级 0028 删除 `system_prompt/prompt_hash` 并恢复旧约束；需要保留 prompt 审计或独立 Expert 时先备份并整体回退代码/生成物。

### 20.2 冻结、并发与删除语义

- WorkspaceExpert Run 的 Snapshot `scope_kind=workspace_expert`；`has_active_for_expert` 经 `run_attempts → execution_snapshots → workspace_experts.expert_id` 命中当前 Expert，覆盖 `pending/running/waiting_for_approval`。
- Expert PATCH/archive 与 WorkspaceExpert 准入同时持有 Expert 定义锁；准入还持有实例锁，避免“检查无活动 Run→写 Snapshot”窗口内 prompt 漂移。Snapshot prompt 为空时 loop 将 Run 结算 failed，RuntimeRequest/Fake/Octop 返回 `execution_snapshot_prompt_missing`，不得回退 live Expert。
- `update_next_composition`、`attach_participant`、`detach_participant` 与准入共用 Conversation 串行锁；准入在锁内重新解析当前组合后再获取目标身份锁，覆盖等待期间 Workspace→WorkspaceExpert 切换。
- 执行前重新计算 Snapshot prompt 的 SHA-256 并与 `prompt_hash` 比较；不一致时以 `execution_snapshot_prompt_hash_mismatch` 失败关闭。
- 完整 `system_prompt` 只保存在数据库供执行/审计；RunDTO/ExecutionSnapshotDTO 默认只返回 `prompt_hash`，避免约 35k 内部 A2UI 提示词进入默认 API。
- 独立 Expert 的来源 Workspace 已删除时，准入跳过空 `workspace_id` 的 Workspace 查询，使用保留的 `working_root` 构建 sandbox/Snapshot。
- `DELETE /api/workbench/experts/{id}?confirm=true` 要求 Expert 已归档、无活动 Run、无任何 WorkspaceExpert 引用；否则返回 `expert_not_archived`、`expert_busy`、`expert_in_use`。缺 confirm 返回 `expert_delete_confirmation_required`。
- 删除清理直属 Conversation/messages/Run/RunEvent/Attempt/Snapshot/Invocation/Approval/Artifact、Expert-owned MemoryCommit 与 Expert Home；保留 Workspace、WorkspaceExpert 共享记忆、其他用户文件与复制出的记忆。Home 先隔离再提交数据库，事务失败会恢复。
- Workspace 永久删除不再因 `experts.source_workspace_id` 阻断；同一事务解除来源指针，保留 Expert 定义、`working_root` 与 Home。

### 20.3 验证入口

- `app/backend/tests/test_h2_f10_final_hardening.py`：完整 prompt/hash 冻结与 hash 不符失败、HITL 恢复忽略 live Expert、空 prompt 失败关闭、三 scope A2UI 回填、删来源后 Expert 直属 Run、workspace_expert 活动 Run 409、attach/组合更新与准入串行化竞态、Expert 删除确认/归档/引用/清理、Workspace 删除解除来源与单 head。
- F01/F04/F07/F09/ticket09 迁移与 Workspace 守卫断言已同步到 0028；前端 `ExpertSettings.test.tsx` 覆盖删除确认，OpenAPI/TS 已重新生成。
- 全量结果：后端 493、contracts 28、CLI 86、前端 145、Playwright 42 passed/1 skipped；Ruff、tsc、Vite build、OpenAPI/TS 零漂移、文档/UI/边界/内部架构通过；0018 空库与真实生产只读副本升级 0028（integrity ok、外键 0、prompt 已回填），0028 备份恢复 integrity ok、外键 0。
- 并发矩阵：后端全量与 Playwright 串行执行，二者分别通过；此前并行时出现一次 `expert_runtime_init_failed`，串行矩阵未复现，保留为环境并发风险，不以重试/跳过掩盖。

## 21. 0029 固定 WorkspaceExpert 执行配置

[0029](../../app/backend/migrations/versions/0029_h2_workspace_expert_config.py) 接续 0028，新增可空的 `workspace_experts.pinned_config`。旧库只记录实例版本和覆盖，不保存历次 Expert 定义。历史 ExecutionSnapshot 可能包含覆盖和拼接后的提示词，不能据此反推原定义。

### 21.1 升级前只读盘点

停写并确认无活动 Run。用支持 `workspace_expert` 的新版 `h2_migration_baseline.py` 对升级前的库执行 §11 备份、校验和隔离恢复。旧工具会对含实例主执行历史的 0028 库误报 `runtime_mapping_missing`。新版仍报错时停止迁移，按 §11 核查身份和快照。

**只对受控的 0028 副本**运行以下查询，用 SQLite 的 `mode=ro` 打开数据库；不要为盘点启动新版 Host，它会自动应用功能迁移。仅在本地核对 ID、版本及归档标记，不导出提示词或凭证。

```sql
SELECT w.id, w.workspace_id, w.expert_id, w.expert_revision, e.runtime_revision,
       CASE WHEN e.id IS NULL OR s.id IS NULL THEN '引用缺失'
            WHEN w.expert_revision = e.runtime_revision THEN '同版'
            WHEN w.expert_revision < e.runtime_revision THEN '实例落后'
            ELSE '实例版本超前' END AS revision_state,
       w.archived_at IS NOT NULL AS instance_archived,
       e.archived_at IS NOT NULL AS expert_archived,
       s.archived_at IS NOT NULL AS workspace_archived
FROM workspace_experts AS w
LEFT JOIN experts AS e ON e.id = w.expert_id
LEFT JOIN workspaces AS s ON s.id = w.workspace_id
ORDER BY revision_state, w.id;
```

| 迁移前情况 | 0029 处理与后续选择 |
| --- | --- |
| 同版 | 从该 Expert 回填五项配置，包括已归档的同版实例；保留覆盖，不改变归档状态。 |
| 实例落后 | 保留原 `expert_revision` 和 `config_overrides`，新列为 SQL `NULL`。可以保留历史、暂不执行；接受最新定义时再按 §21.2 逐个同步。必须保留旧配置时先暂停切换，另行核对可信的同版备份，不用最新值冒充旧版。 |
| 归档 | 回填仍只看版本是否相同。已归档实例不能同步或执行，保留历史即可。仅 Expert 或 Workspace 已归档时，先确认是否恢复相应对象，再按实例情况处理。 |
| 引用缺失或实例版本超前 | 暂停切换，核查外键和备份，不手工改版本号或强制同步。 |

### 21.2 显式同步与复核

- 迁移后只读检查 `SELECT id, expert_revision FROM workspace_experts WHERE pinned_config IS NULL;`。**版本落后不等于配置缺失**：升级后定义再次变化时，已有快照的实例仍可用原配置执行。缺少快照时，主执行者与 `ask_expert` 都先检查作用域和归档，再以 `workspace_expert_config_invalid` 拒绝新执行；单改覆盖不能解锁。
- 确认实例、Workspace 和 Expert 均未归档，Workspace 无活动 Run。经用户确认接受当前定义后，调用 `POST /api/workbench/workspace-experts/{workspace_expert_id}/sync`。仅更新这一个实例的版本和配置；同版缺快照时补齐，已有同版快照时不重写。同步不会恢复旧值，也不会清空覆盖。
- 创建与同步都保存 `prompt`、`model`、`provider_id`、`thinking`、`reasoning_level`。两个入口在此基础上应用实例覆盖。用隔离数据核对同步前后的实际请求和版本，并比对其他实例、历史 Attempt 与 ExecutionSnapshot。确认迁移链单 head、`PRAGMA integrity_check;` 返回 `ok`、`PRAGMA foreign_key_check;` 无结果，再按 §11 验证升级后的备份与恢复。

### 21.3 回退限制

任一实例（包括已归档实例）有非空快照且版本不同于当前定义时，降级以 `0029_downgrade_requires_review` 拒绝，避免丢失旧配置。即使通过检查，降级也会删除快照列，旧代码不再保护缺少配置的实例。不要批量同步、清空快照或删除实例来绕过检查。需回到升级前状态时，停写并保留现场，用支持上述三类运行身份的备份工具将升级前的 0028 基线恢复到全新隔离目录。核对恢复库的 revision、路径、升级后的新增数据和 §11 未覆盖的文件，再决定是否使用匹配 0028 的 Host 切换。

### 21.4 受控副本验收

在 Linux 隔离根用 §12.1 初始化空库，另取两组停写的 0028 合成副本。为副本重定位可写目录，保留历史快照原文。只对独立副本启动新版 Host，通过 Bootstrap 和实例列表读取结果。升级前后分别按 §11 创建不同名称的基线并恢复到新目录。以原始历史行和 checkpoint 内容为准，逐项复核以下结果。

- 空库和两组副本均到达 0029，Alembic 只有一个 head。两组分别包含 WorkspaceExpert 主执行与 Expert 直属 Run、WRC 主执行与 Expert 直属 Run。
- 两组合计 4 个实例。同版 2 个从定义回填五项配置，保留独立覆盖。落后 2 个保留 V1 与原覆盖，定义已到 V2，`pinned_config` 为 SQL `NULL`。
- 4 份新基线各含 Host DB 与 2 个显式 checkpoint。另用新版工具校验并恢复旧工具生成的 1 份 0028 WRC/Expert 基线。各库完整性检查均为 `ok`，外键违规 0。
- 两组原始数据共 4 条 Run、4 条 Attempt、4 条 ExecutionSnapshot、8 条消息和 16 条事件，升级及恢复后逐行一致。4 个 checkpoint 的线程、运行身份和内容一致。

本次使用 Fake Runtime 与合成 checkpoint，未演练生产切换、真实 Provider 续跑或整根文件恢复。
