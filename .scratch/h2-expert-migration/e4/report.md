# H2 真实 Provider E4 执行报告

- 执行时间：2026-12-10（Asia/Shanghai）
- 仓库：`/home/system/DSHProjet/syncore-ylx`
- HEAD：`cb6f1c5`
- 隔离数据根：`.e2e-data/h2-real-e4/source`
- 隔离 Workspace：`.e2e-data/h2-real-e4/workspace`
- 生产数据根：`~/.syncore-ylx`（未读取、未写入；目录 mtime 仍为 2026-12-08）
- **最终状态：BLOCKED — E4 未通过。真实模型调用成功，但 pre-contract 0017 的 Artifact 持久化触发 P0 缺陷。按任务要求停止，未生成 acceptance/recovery，未执行 v3、restore、browser 或 0018 contract。**

## 1. 结论

两次真实模型 Run（普通 Workspace 与 Expert）都完成了模型调用并请求 `write_file`，但审批后在同一处失败：

```text
(sqlite3.IntegrityError) NOT NULL constraint failed: artifacts.profile_id
```

失败发生在 `artifacts` 表插入阶段。0017 schema 仍保留 `artifacts.profile_id NOT NULL` 且无默认值，而当前写入路径只写 `workspace_id` / `expert_owner_id`。因此任何在 0017 pre-contract 阶段生成新 Artifact 的真实 Run 都会失败，E4 产生新 Artifact 的验收项无法成立。

这是产品代码/schema 问题，不是 Provider 密钥、网络、Host 启动或测试数据问题。

## 2. 环境与密钥

- 系统钥匙串探测：`backend=keychain`、`secure=true`、`platform=linux`、`secret_present=true`。
- 未读取、打印或写入 Provider 密钥；脚本和报告不包含 secret。
- Provider：`id=test`、`protocol=openai-responses`、`base_url=https://api.codesonline.dev/v1`、`model=deepseek-v4.1-flash`、`secret_ref=provider/test/api_key`。
- 0017 pre-contract 启动环境：`SYNCore_DATA_DIR=<source>`、`SYNCore_H2_PRECONTRACT_ACCEPTANCE=1`、`SYNCore_RUNTIME=octop`、`SYNCore_SECRET_STORE=auto`。

## 3. 0015 数据集

脚本：`.scratch/h2-expert-migration/e4/seed_0015.py`

- Workspace：`workspace-e4`，root_path 为隔离 Workspace。
- Profile：`legacy-default`（default）与 `legacy-expert`（expert）。
- 各自 Conversation、历史 Message、succeeded Run、agent_home Artifact。
- 两个 Home 均含 `MEMORY.md`、`artifacts/history.txt`、完整 Octop `memory.sqlite`（41 张表）和 LangGraph checkpoint。
- Provider 表插入 `provider_accounts(test, ... enabled=1)` 与 `provider_models(test, deepseek-v4.1-flash, thinking=1, reasoning_levels=off..ultra, default=medium)`。
- 第一次数据集使用手写简化 memory schema，真实 Run 前测试发现 Octop 需要完整 schema（`no such column: parent_id`）；该数据集与其备份已改名为 `*.failed-toy-memory`，未作为 E0 证据，随后用真实 `octop_memory.Memory` 完整重建。

## 4. E0 v2 基线（01 版代码）

- 临时 worktree：commit `1e920e8`，使用其 `scripts/h2_migration_baseline.py` 创建。
- **有效 E0 v2 backup_id：`backup-20261210T011230Z-907046f5`**
- 备份目录：`.e2e-data/h2-real-e4/backups-e0-v2/backup-20261210T011230Z-907046f5`
- manifest：`format=syncore-host-db-backup`、`format_version=2`、manifest sha256 `adcef815d37c4d93537081105f0c34bc86b64d157a634d00f1f8617c7d8abaf2`。
- baseline schema：`0015_reasoning_level`；行数 Workspace=1、Profile=2、Conversation=2、Message=2、Run=2、Artifact=2、A2UI=0、RunEvent=0。
- 两个 Agent Home 均 hash 成功，文件数 3，Home SHA-256：
  - default：`08ae9deb38188f37402dc4e77a8714e5da5e8468390dc4f24238d4dd1a37e12b`
  - expert：`7b33b23b1f5dac467c6bc6271c343b877bcde086e133d8ade51fa2919b714e18`
- 备份包含 Host DB 与两个显式传入的 `memory.sqlite` checkpoint DB。
- 恢复验证：`integrity_check=ok`、外键违规 0、history counts messages=2/runs=2/artifacts=2；临时恢复目录已清理。
- 临时 worktree 已删除。

## 5. 0017 升级与 prepare

- `run_migrations(url, "0017_h2_rewrite_history_ownership")`：`0015_reasoning_level -> 0017_h2_rewrite_history_ownership`。
- `h2_contract_apply.py --prepare`：`status=prepared`、`revision=0017`。
- 新 Expert：`e801a6c1360544dcbd0dca40e6253900`，source_workspace_id=`workspace-e4`。
- WRC runtime_id=`legacy-default`，runtime_home=`<source>/workspaces/workspace-e4/runtime`。
- 映射 `legacy-expert -> e801a6c1360544dcbd0dca40e6253900` 存在。
- 旧 Home `<source>/agents/legacy-default`、`<source>/agents/legacy-expert` 均保留。
- 新 Home 的 `memory.sqlite` 均为完整 41 表 schema。

## 6. pre-contract Host 与真实模型 Run

Host 日志：`.scratch/h2-expert-migration/e4/host-precontract.log`

- `GET /api/health`：200。
- `GET /api/workbench/bootstrap`：200，runtime=octop，Workspace 与 Expert 历史会话可见。
- WRC PATCH：200，provider/model 设为 test/deepseek-v4.1-flash，thinking=true，reasoning_level=medium，runtime_revision 2。
- Expert PATCH：200，同样配置。

### Run 1：普通 Workspace

- conversation：`conversation-default`
- run_id：`63f7b20213554fa6b4af39645173ea91`
- 模型调用完成，请求 `write_file`，HITL 审批后继续。
- 状态：**failed**
- 耗时：30.757s
- 模型 usage：30740 input / 89 output / 30829 total tokens，calls=2。
- 文件：`workspace/artifacts/e4-default.txt` 已产生（15 bytes）。
- 新 Message：1（用户消息）；新 Artifact 行：0。
- 错误：`NOT NULL constraint failed: artifacts.profile_id`。

### Run 2：Expert

- conversation：`conversation-expert`
- run_id：`9321e75b29d64245b24a5f08a8760ea7`
- 模型调用完成，请求 `write_file`，HITL 审批后继续。
- 状态：**failed**
- 耗时：55.318s
- 模型 usage：15522 input / 120 output / 15642 total tokens，calls=1。
- 文件：`workspace/artifacts/e4-expert.txt` 已产生（14 bytes）。
- 新 Message：1（用户消息）；新 Artifact 行：0。
- 错误：`NOT NULL constraint failed: artifacts.profile_id`。

两次 Run 均确认 checkpoint 实际写入：default 与 Expert 的 `memory.sqlite` 都从 1 个 checkpoint 增至 3 个。失败 Run 的 DB 事务未提交 Artifact/assistant 消息，因此不能记为验收通过。

## 7. P0 根因

- 0016 给 `artifacts` 增加 `workspace_id`、`expert_owner_id`，但保留旧列 `profile_id`。
- 0017 仍不删除 `profile_id`。
- `app/backend/src/db_models.py:280` 的 `ArtifactRecord` 已不再映射 `profile_id`。
- `app/backend/src/persistence/repositories/artifact.py:36` 的 `ArtifactRecord(...)` 只写新所有权列，不写 `profile_id`。
- 0017 实际表结构：`artifacts.profile_id VARCHAR(32) NOT NULL`，无默认值。
- 因此 0017 pre-contract 阶段的新 Artifact 插入必然失败。0018 会删除该旧列，但 0018 只能在 E4 通过后由 contract 应用，形成先后矛盾。

## 8. 停止点与未执行项

按任务“真实模型失败则记录错误并停止，不伪造 passed”，本轮在步骤 4 后停止：

- 未创建 0017 pre-contract v3 快照。
- 未用 restore_backup 恢复独立目录。
- 未在恢复副本启动 Host。
- 未执行 Playwright/浏览器验收。
- 未生成 acceptance.json、recovery.json。
- 未执行 `h2_contract_apply.py --apply`；revision 仍为 `0017_h2_rewrite_history_ownership`，`agent_profiles` 与 `legacy_profile_expert_map` 仍存在。
- 未创建 post-09 备份。
- 未提交代码，未修改仓库跟踪文件。

## 9. 证据文件

- `real-runs-0017.json`：两次真实 Run 的完整结构化结果。
- `real-runs.log`：Run 状态/审批/耗时日志。
- `precontract-bootstrap.json`：pre-contract bootstrap。
- `wrc-update.json`、`expert-update.json`：模型配置结果。
- `host-precontract.log`：Host 启动与异常栈。
- `seed_0015.py`、`run_real.py`：可复现种子与真实 Run harness。
- E0 v2 备份目录中的 `manifest.json`、`migration-baseline.json`。

未生成虚假 acceptance/recovery，也没有把失败 Run 标为 passed。
