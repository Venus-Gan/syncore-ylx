# 数据库迁移与恢复手册

> 所属模块：`api`  
> 覆盖模块：`api`、`marketplace`、`desktop-local`  
> 适用环境：local / test / prod  
> 状态：verified
> 最后验证：2026-12-16，Linux 临时目录的所有者备份与隔离恢复、隔离库 0033 → 0034 → 0035 → 0036 → 0037、重复升级、历史回填和降级保护。2026-12-15，隔离 SQLite 库验证 0032 → 0033、重复升级、部分 DDL 失败、备份恢复与降级守卫；同轮包含 0029 → 0031 的重复升级、部分 DDL 失败与新目录恢复；2026-12-10，受控 0015 数据集 + 真实 Provider E4 通过；H2 0016/0017、0018 contract、0019–0028 功能迁移、旧 0022/0024 补表、单 head、备份/恢复与正常 Host/API 冒烟已覆盖；真实外部 Provider、Windows/macOS 未验证。当前生产 revision 与验证边界见[项目当前状态](../status.md)。
> 对应版本或提交：见 Git 历史

## 1. 当前可用范围

本地工作台已有 Alembic 执行器、0001–0037 迁移和备份/恢复 Python seam；`ylx db ...` 仍是规划命令。H2 的 0016 expand、0017 历史运行身份重写、运行数据复制、迁移后备份白名单、受控契约删除、0019–0029 功能迁移与旧 0022/0024 补表已建立 Expert/WorkspaceRuntimeConfig、受控运行 Home，并移除旧 Profile 结构。[0030 迁移计划](0030-execution-spool.md)仅扩展执行输出 Artifact 元数据，旧行不回填，已有执行产物时拒绝降级；[0031 迁移计划](0031-toolchain-snapshot.md)新增 ToolchainGrant Snapshot 事实，旧行保持 NULL/空串，存在 grant 时拒绝降级；[0032 迁移计划](0032-shell-approval.md)新增一次性 Shell 审批表，旧库不生成授权，存在 pending/claimed 行时拒绝降级；[0033 迁移计划](0033-change-set-patch.md)给 Artifact 增加可空 ChangeSet 元数据，旧行保持 NULL，存在 change_set_patch 行时拒绝降级。[0034 迁移计划](0034-shell-side-effects.md)增加 Shell 副作用账本，保留原 Attempt 的未知标志，存在任何账本记录时拒绝降级。0017 及更早的普通启动停在 contract 闸门，0018 必须由显式 `scripts/h2_contract_apply.py` 校验 E0 备份、E4 报告与恢复演练后应用；已处于 0018 的库由普通启动继续迁移到当前功能 head。0018 降级不可逆，失败只能使用迁移前备份恢复到新目录。当前 head、生产 revision 和已验证/未验证边界统一见[项目当前状态](../status.md)，迁移与恢复演练见[H2 Expert 迁移与恢复手册](h2-expert-migration.md)。

Git 回退只恢复迁移源码，不会撤销已经应用的数据库变化。生产恢复不能默认依赖 `downgrade`。

## 2. 目录与责任

| 数据归属 | 迁移目录 | 执行器状态 |
| --- | --- | --- |
| FastAPI 主服务 | `services/api/migrations` | 未初始化 |
| 市场/资产中心 | `services/marketplace/migrations` | 未初始化 |
| 桌面本地后端 | `apps/desktop/src-tauri/migrations` | 未初始化，Rust 工具待选 |

每个服务拥有自己的迁移和版本记录，不让其他服务直接执行或修改其迁移。

## 3. 新迁移的必需材料

1. 使用[迁移计划模板](../templates/migration-plan.md)记录结构与数据变化。
2. 明确受支持的旧版本、影响的 API/事件/客户端和迁移顺序。
3. 给出旧版本升级、重复执行防护、业务验证和失败恢复测试。
4. 明确锁、耗时、批处理、备份和恢复方式。
5. 破坏性变化关联 ADR、模块 history 和项目 changelog。

## 4. Expand / Contract 流程

### Expand

先新增兼容字段、表或索引，保持旧读写路径可用。新增字段优先允许空值或提供兼容默认值。

### 迁移与回填

部署能够同时理解新旧结构的代码，按批回填数据并记录进度、失败和校验结果。双读/双写只在确有兼容需要时使用，并明确结束条件。

### 验证

验证新旧读取路径、约束、行数或校验和，以及旧客户端/旧服务的兼容行为。

### Contract

旧路径停止使用并完成发布后，再在独立版本中移除旧字段、表或代码。不得在同一个不可回退步骤中同时删除旧结构并切换到新读取路径。

## 5. 规划命令

以下命令展示目标入口，当前尚未注册：

```bash
ylx db status --service api
ylx db migrate --service api --dry-run
ylx db migrate --service api
ylx db backup --service api
```

H2 迁移前不可使用上述规划命令代替基线。当前可执行入口为：

```bash
mise exec -- uv run --directory app/backend --no-sync python ../../scripts/h2_migration_baseline.py --help
```

恢复备份是高风险操作，需要单独确认目标环境、备份版本和影响范围，不提供默认无人值守回滚。

## 6. 执行前检查

- 确认目标环境、数据库和模块所有权。
- 确认备份完成且恢复步骤经过验证。
- 确认当前迁移版本、应用版本和发布顺序。
- 确认迁移事务、锁和超时策略。
- 确认没有不兼容的旧实例仍在运行。

## 7. 失败处理与恢复

优先判断数据库是否处于部分迁移状态，并保留迁移 ID、执行日志和 `trace_id`。根据迁移性质选择前滚修复、暂停后续发布或恢复备份。

恢复后必须验证应用兼容、数据约束和关键业务路径。未经过恢复演练的备份只能视为未验证恢复能力。

## 8. 工作台在线备份与临时恢复验证

当前 `app/backend/src/backup.py` 已提供 Python API，尚未注册为 ylx db 命令：

- `backup_host_database`：使用 SQLite Online Backup API 备份 Host DB 与显式 Octop checkpoint DB，生成唯一目录、manifest v3、基线报告、大小和 SHA-256。
- `verify_backup`：只读校验 manifest 自摘要、artifact hash、路径边界、integrity_check、外键、关键新表、Run 状态，并用备份内数据库交叉校验 schema、表计数、WRC/Expert 所有权摘要和 runtime_id 映射；篡改后重新签名的 manifest 会以 `baseline_mismatch` 失败。
- `restore_backup`：仅复制到全新临时目录并验证；Host DB 与 manifest 显式列出的 checkpoint DB 都会复制，活动 Run 只在 Host DB 副本中标记为 interrupted，读取历史消息/Run/Artifact/A2UI，重算 WRC/Expert 所有者并确认 runtime_id 映射和表计数不变，不写回 Host DB。
- `create_migration_baseline` / `verify_migration_baseline`：迁移后备份闸门，要求无活动 Run、新表关系与 runtime_id 映射完整、WRC/Expert 运行 Home 文件数/大小/hash 一致，并在临时目录完成恢复。

manifest 版本语义：v2 是 01 引入的 H2 迁移前备份，按旧 Profile 和旧 Agent Home 解释数据；06 起当前代码只接受 v3，v2 会以 `legacy_backup_incompatible` 明确拒绝，不静默回退。需要在 H2 前恢复 v2 备份时，必须使用创建该备份的旧版本代码；升级到 06 前应先完成 E0 迁移前基线。

必需表白名单：`workspaces`、`workspace_runtime_configs`、`experts`、`conversations`、`runs`、`messages`、`a2ui_messages`、`artifacts`、`approvals`、`run_events`。09 后 `legacy_profile_expert_map` 与 `agent_profiles` 不应再存在，也不参与备份必需表或运行身份映射。

覆盖边界：备份包含 Host DB 与显式 checkpoint DB；基线报告只记录 WRC/Expert 运行 Home 的文件数、大小和 hash，不包含 Octop memory、Artifact 文件或 Agent Home 文件本身。providers.yaml、credentials.json、.env、local-api-token 等凭据文件不复制。数据库内部已有内容按原样备份，备份目录仍属敏感数据。恢复目标已存在时拒绝覆盖，损坏 manifest/hash/路径逃逸、缺新表、外键违规或基线不一致明确失败。

H2 停写、活动 Run 处理、失败停止和人工恢复步骤见[H2 Expert 迁移与恢复手册](h2-expert-migration.md)，不得只凭本节的 API 列表直接迁移。

### 8.1 离线所有者备份与隔离恢复

需要受管运行文件时使用 [owner_backup.py](../../app/backend/src/owner_backup.py)。上节的 Online Backup 只保证各 SQLite 库各自一致。两种入口都没有在线多目录一致性保证。

1. 关闭所有 Host，或在维护窗口停掉新准入和所有写入，等事务、checkpoint、产物发布和删除完成。保持停写直到备份函数返回。`maintenance_mode=True` 表示调用方已执行这些操作，函数不会替你停止进程。无法确认停写时中止。
2. 选择原数据根、运行目录与 Workspace 外的独立备份位置，预留备份与恢复空间。恢复路径还须避开备份目录、Expert 工作根和历史 Snapshot 的工作根与运行目录。父目录须已存在，目标须尚不存在，路径不能包含符号链接、`..` 或 `?`。
3. 在后端 Python 环境中用下列函数演练。`host_db` 为源库路径，`backup_root` 为备份父目录，`new_root` 为待创建的隔离目录。

```python
from owner_backup import backup_owner_offline, restore_owner_backup


def rehearse(host_db, backup_root, new_root):
    backup = backup_owner_offline(host_db, backup_root, maintenance_mode=True)
    restored = restore_owner_backup(backup.backup_dir, target_dir=new_root)
    with restored.open_database() as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    return backup.manifest_path, restored.coverage, restored.interrupted_runs
```

4. 核对最终目录的 `manifest.json`。`syncore-owner-offline-backup` v1 记录批次、迁移版本、owner 与 runtime 映射、相对路径、大小、SHA-256、覆盖和排除原因。以 `(owner_kind, owner_id)` 定位组件，同号的 Expert 和 WorkspaceExpert 分开核对。`coverage` 为真只说明该类别至少收录一项。

   - 对照 Workspace runtime、shared、参与实例和 Expert Home 检查 `MEMORY.md`、运行库与产物目录。`memory.sqlite` 含 `checkpoints` 表时只复制一次，并以 `contains_checkpoints` 标记。
   - 在所属组件的 `workspace_artifacts/` 核对逐项登记且大小、摘要匹配的工作根文件。直属 Expert 的相对产物归入该 Expert 组件，来源由对应 Attempt 的 ExecutionSnapshot 确定。若同一组件的同名相对路径指向多个工作根，备份会中止，须核对历史快照和登记记录。按清单读取受管执行输出与 patch。已删除参与实例只收录快照可定位的登记文件，缺失时检查 `exclusions` 中的 `participant_deleted` 和 `artifact_id`，恢复不会重建该实例。
   - 排除普通 Workspace 文件树、SecretStore 和识别出的凭据文件。对话、数据库、输出与 patch 正文仍可能含敏感信息，须限制整个目录访问。

5. 只在副本上核对中断数量和历史终态。`restore_owner_backup` 校验清单、所有权与文件，调用 `WorkbenchStore.interrupt_active_runs()` 统一结算。原 Snapshot 路径只作历史事实，副本文件从 `components` 的映射读取。重读用 `open_database()`，不会重跑结算。不要切换正式 Host 到该根。副本带 SQLite 只读标识，应用拒绝 Store、迁移和新 Attempt。执行前须重新绑定 Workspace、策略和 ToolchainGrant，当前无解锁入口。应用门禁无法约束外部 SQLite 编辑器。

旧的 v3 DB-only 目录可直接传给 `restore_owner_backup`。已过 0018 contract 的旧库按需在隔离副本内升级，返回 `degraded_reason="host_database_only"`，无运行文件。带独立 checkpoint 的 v3 继续用上节 `restore_backup`。0017 及更早版本按 [H2 迁移手册](h2-expert-migration.md)处理，不能借恢复跨过 contract。

发现[符号链接或硬链接](../testing/cross-platform-risk-registry/owner-backup-links.md)、运行库缺页、短读、源变化、空间不足、摘要或终态不符时停止操作，不使用隐藏临时目录或部分副本。保留原库和上次有效备份，排查写入者、磁盘与受管文件后，换全新目标重新演练。清单自摘要仅检查一致性，备份来源须可信。

在仓库根执行 `mise exec -- uv run --directory app/backend --no-sync --frozen pytest tests/test_h4_r3_owner_backup.py tests/test_backup.py` 复核隔离样本。生产与跨平台验证边界见[当前状态](../status.md)。

## 9. 关联资料

- [H2 Expert 迁移与恢复手册](h2-expert-migration.md)
- [ADR-0007：数据库版本化迁移与 Expand/Contract](../adr/0007-database-schema-evolution.md)
- [迁移计划模板](../templates/migration-plan.md)
- [测试策略](../testing/README.md)中的迁移和回归要求
- [0035 审批断点迁移计划](0035-resume-checkpoint.md)
- [0036 Shell 审批 Attempt 身份迁移计划](0036-shell-approval-attempt.md)
- [0037 持久 Queue 迁移计划](0037-persistent-queue.md)
