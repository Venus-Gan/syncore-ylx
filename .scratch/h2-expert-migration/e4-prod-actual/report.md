# 真实生产根 H2 迁移执行报告（0014 → 0018，PASSED）

- 执行时间：2026-12-10 09:53–10:00（Asia/Shanghai）
- 生产根：`/home/system/.syncore-ylx`
- 仓库：`/home/system/DSHProjet/syncore-ylx`，HEAD `4694bbf`
- 最终 revision：`0018_h2_contract_cleanup`
- 最终状态：**PASSED**；生产根写探测通过，未新增测试 Expert，未读取或打印密钥。

## 1. 写探测、停写与前置审计

- 最小写探测：创建并写入 `/home/system/.syncore-ylx/.dsh-sub-write-probe/probe.txt` 成功，SHA-256 `a37d6740…f7062240`。探测后删除该目录。
- 生产根无 Host 进程；端口 8000/8765/8766 均无监听。
- 0014 计数：3 Workspace、4 Conversation、3 default Profile、1 failed Run、1 Message、0 Artifact。
- 生产 b732 Profile 的 `.octop/memory.sqlite` 实际有 2 条 checkpoint、41 表；Provider `test` 的模型元数据仍为 `context_window=1/max_output_tokens=0`，全程未修改。
- 生产根当时没有用户 Expert/Artifact；本次也没有新增任何生产 Expert 或测试 Artifact。

## 2. 完整备份

- 路径：`.e2e-data/prod-actual-backup-20261210T015412Z`
- 复制方式：`cp -a` 整个生产根（agents、logs、workbench.db、local-api-token）。
- 生产根与备份逐项比较：180 个条目，文件类型/权限/size/mtime/content 全部一致。
- tree SHA-256（含元数据）：`e8354bf117bda01e8dfee4bf70cca520a741633de11efa02504e6ec94fdf2224`
- workbench.db：`1b16b88995462b3ec3ef52b69d544140310922459f5a4cb76f0eaf0b88f81d74`
- b732 memory.sqlite：`cb78c24e8b32c82260d3c4f1256fbe962725d45618bf1a8c8eeff91d5ac290a7`
- 备份根 mtime_ns：`1796867652259078515`。
- 说明：写探测创建/删除目录使生产根目录 mtime 从原始 0014 值更新；该备份是探测清理后的精确快照。旧备份 `.e2e-data/prod-actual-backup-20261210T015120Z` 保留未动。

## 3. 0015 与 E0 v2

- 用当前代码将生产 DB 从 `0014_workspace_conversation_archive` 升到 `0015_reasoning_level`；DB SHA-256 从 `1b16b889…` 变为 `44741033…`。
- 在临时 worktree `1e920e8` 用 01 版 `scripts/h2_migration_baseline.py` 创建 E0 v2：
  - backup_id：`backup-20261210T015444Z-a7e0d874`
  - 路径：`.e2e-data/prod-actual-e0-v2/backup-20261210T015444Z-a7e0d874`
  - schema：`0015_reasoning_level`
  - 计数：Workspace=3、Profile=3、Conversation=4、Message=1、Run=1、Artifact=0、run_events=2
  - runtime_id=1、Agent Home=3、显式 checkpoint DB=1（b732）。
  - 临时恢复：integrity=ok、外键 0、messages=1/runs=1/artifacts=0；临时目录已自动删除。
- 临时 worktree 已删除，`git worktree list` 仅剩主工作区。

## 4. 0017 与 prepare

- 当前代码升级到 `0017_h2_rewrite_history_ownership`。
- `h2_contract_apply.py --data-dir /home/system/.syncore-ylx --prepare` 成功：
  - 3 个 WorkspaceRuntimeConfig，3 个 runtime Home；
  - experts=0，legacy_profile_expert_map=0；
  - 3 个旧 Profile Home 仍保留；
  - b579 runtime 与 b732 旧 Home 的 checkpoint 均可由 Octop Memory 解析（thread a52...）。
- 生产 3 个 Workspace 根未写入文件；只创建了 `workspaces/<id>/runtime` 隔离 Home。

## 5. 生产 0017 pre-contract v3 快照

- backup_id：`backup-20261210T015542Z-360e3c21`
- 路径：`.e2e-data/prod-actual-v3/backup-20261210T015542Z-360e3c21`
- schema：`0017_h2_rewrite_history_ownership`
- 计数：Workspace=3、Conversation=4、Message=1、Run=1、Artifact=0、Expert=0、WRC=3。
- 显式 checkpoint：b579 runtime 的 `octop-001.sqlite3`；manifest 含旧表与旧 Profile 映射边界。
- 备份时自动临时恢复 integrity=ok、外键 0、messages=1/runs=1/artifacts=0。

## 6. v3 恢复副本与 pre-contract Host

- 恢复目标：`.e2e-data/prod-actual-restore`
- 恢复结果：revision=0017、integrity=ok、外键 0；3 Workspace/4 Conversation/1 Message/1 Run/0 Artifact/0 Expert/3 WRC。
- 路径重定位：3 个真实 Workspace 各自映射到 restore 内独立目录；3 个 WRC runtime 与 3 个旧 Profile Home 全部复制到 restore；DB 中生产绝对路径残留 **0**。
- 说明：v3 备份边界不含 Workspace 文件，且生产 Artifact=0；恢复只创建 Workspace 隔离目录，不复制生产 Workspace 内容。
- pre-contract Host 启动成功（`SYNCore_H2_PRECONTRACT_ACCEPTANCE=1`，端口 8766）：
  - 4 个真实 Conversation 全部 200；
  - a52... 的 Message「你好啊，你有什么功能」与 failed Run `2254d38e…` 可读；
  - /experts=200（空数组），/profiles=404；
  - b579 runtime 与 b732 旧 Home 的 checkpoint 均解析成功。
- 第一次启动因未显式设置 `SYNCore_WORKSPACE_DIR`，Host 在恢复副本中误建了一个默认 Workspace，随后因 pre-contract 的 legacy_profile_id NOT NULL 失败。生产根未被触碰；恢复目录从 v3 重新恢复后，显式设置恢复副本的 b579 workspace 目录再启动成功。该失败只发生在一次性恢复副本，最终证据使用干净恢复副本。

## 7. Playwright 与生产根不变性

- 用生产构建的 Workspace UI 访问 restore Host（`http://127.0.0.1:8766`）：
  - 历史消息与 failed Run 错误详情可见；
  - 请求列表没有 /profiles；
  - /experts=200，bootstrap=200，console error=0；
  - 截图：`browser-workspace-prod.png`。
- 生产根在 restore/Playwright 前后内容不变：
  - 排除 mtime 的内容 SHA-256：`66bce759…a28608`（前/后一致）；
  - workbench.db SHA-256 始终为 `cf7cce21…722d8f`；
  - 唯一变化是 SQLite 读产生的 `workbench.db-shm` mtime，内容 SHA-256 未变。
- 生产 Provider 元数据未修改，因此未在生产发起可选真实模型短对话；真实模型路径由受控真实 E4 覆盖。

## 8. acceptance / recovery

- acceptance：`.scratch/h2-expert-migration/e4-prod-actual/acceptance.json`
- recovery：`.scratch/h2-expert-migration/e4-prod-actual/recovery.json`
- 两份报告均引用生产 v3 `backup-20261210T015542Z-360e3c21`；acceptance P0/P1=0，六项 checks 全部 passed。
- `expert_history` 明确注明：“生产无用户 Expert/Artifact；Expert path covered by controlled real E4（`.e2e-data/h2-real-e4-v2`）”，不是生产 Expert 证据。
- recovery：restored_schema_version=0017、integrity=ok、外键 0、历史与 checkpoint 均 verified、生产路径残留 0。

## 9. 0018 apply

命令使用生产 v3 + acceptance + recovery，执行 `h2_contract_apply.py --apply`：

- status=applied
- revision：`0017_h2_rewrite_history_ownership` → `0018_h2_contract_cleanup`
- deleted_legacy_homes：3 个真实旧 Home（637c...、b732...、ba6a...）
- ddl_applied=true

0018 后审计：

- `agent_profiles`、`legacy_profile_expert_map` 不存在；
- `conversations.profile_id`、`artifacts.profile_id` 不存在；
- 3 Workspace、4 Conversation、1 Message、1 failed Run、0 Artifact、0 Expert、3 WRC 保留；
- 真实 failed Run 与历史消息可读；integrity=ok、外键 0；
- 旧 `agents/` Home 文件已删除，旧 Home 内容仍可从 0014 完整备份恢复。

## 10. 正常 Host、post-09 备份与独立恢复

- 正常 Host（端口 8765，生产 data dir，未启用 pre-contract 开关）启动成功：
  - API：3 Workspace、4 Conversation、1 Message、1 failed Run、0 Artifact、0 Expert、/profiles=404、/experts=200；
  - Playwright：Workspace 历史与失败详情可见；无 /profiles 请求；console error=0；
  - 证据：`post09-api-evidence.json`、`browser-post09-evidence.json`、`browser-post09.png`。
- 为生成一致快照，验证后停止正常 Host；当前无 uvicorn 进程、8765/8766 均无监听。
- post-09 v3：
  - backup_id：`backup-20261210T015929Z-81e7aa54`
  - 路径：`.e2e-data/prod-post09-v3/backup-20261210T015929Z-81e7aa54`
  - schema=0018；计数 3/4/1/1/0/0/3；自动恢复 integrity=ok、外键 0。
- 独立恢复：`.e2e-data/prod-post09-restore`，从 post-09 backup 恢复：
  - revision=0018、旧表不存在、profile_id 列不存在、integrity=ok、外键 0；
  - 4 Conversation/1 Message/1 failed Run 可读；
  - 证据：`post09-restore.json`。

## 11. 最终生产状态与哈希

- revision：`0018_h2_contract_cleanup`
- 计数：Workspace=3、Conversation=4、Message=1、Run=1、Artifact=0、Expert=0、WRC=3。
- 外键违规=0，integrity=ok。
- 最终 workbench.db：`800ce189fa6562b1b9760a70e8dde65f1e3158a261f52c83d50965fc4b08c086`
- 最终 b579 runtime memory.sqlite：`2b9c7e3545284dc4a27ee78327954a9af6a1e5c8164e867401cd7bc1ba5cfebb`
- 最终生产根 tree SHA-256（含元数据）：`264dc0bf8c6fc1cd9196feee9c7afa2f4883b5a0089808aed84539ddd5e10064`
- 最终生产根 mtime_ns：`1796867969894722635`，187 个条目。

## 12. 失败、未验证项与边界

- 失败/处置：pre-contract Host 第一次启动因 `SYNCore_WORKSPACE_DIR` 未设置而误建恢复副本 Workspace，并在 legacy_profile_id NOT NULL 处启动失败；随后从 v3 重建干净恢复副本并显式设置 workspace 目录，成功。生产根未受影响。
- 未验证项：生产真实模型短对话未执行（Provider 元数据仍为 1/0，避免修改生产；受控真实 E4 已覆盖模型路径）。
- 生产无用户 Expert/Artifact；Expert 路径仅由受控真实 E4 覆盖，未把测试 Expert 写进生产。
- Workspace 文件内容不在 H2 备份边界；生产 Artifact=0，恢复只做 DB 路径映射与隔离目录。
- 未读取/打印任何密钥；未提交仓库变更。

## 13. 证据文件

- `prod-before.json`、`backup-manifest.json`、`prod-precontract-before.json`、`prod-precontract-after.json`、`prod-final.json`
- `e0-v2-baseline.json`、`prepare-0017.json`、`v3-baseline.json`
- `restore-v3-run.json`、`precontract-api-evidence.json`、`checkpoint-memory-evidence.json`
- `browser-evidence.json`、`browser-workspace-prod.png`
- `acceptance.json`、`recovery.json`、`apply-0018.json`
- `post09-api-evidence.json`、`browser-post09-evidence.json`、`browser-post09.png`
- `post09-baseline.json`、`post09-restore.json`
- `host-precontract.log`、`host-normal.log`
