# H2 真实 Provider E4 执行报告（v2，823e2c1）

- 执行时间：2026-12-10（Asia/Shanghai）
- 仓库：`/home/system/DSHProjet/syncore-ylx`
- HEAD：`823e2c1`
- 隔离数据根：`.e2e-data/h2-real-e4-v2/source`
- 隔离 Workspace：`.e2e-data/h2-real-e4-v2/workspace`
- 恢复副本：`.e2e-data/h2-real-e4-v2/restore`
- 生产数据根：`~/.syncore-ylx`（未读取、未写入，mtime 仍为 2026-12-08）
- 结论：**E4 通过；真实 Provider、Artifact、恢复演练、浏览器、0018 contract 与 post-09 备份恢复均完成。**

## 1. 隔离数据与 E0 v2

- 新建 0015 数据集，未复用上一轮失败的 0017 source。
- Workspace：`workspace-e4`；default Profile `legacy-default`；用户 Expert Profile `legacy-expert`。
- 每个 Profile 均有 Conversation、历史 Message、succeeded Run、agent_home Artifact。
- 两个旧 Home 均有 `MEMORY.md`、`artifacts/history.txt`、完整 41 表 Octop `memory.sqlite` 与 LangGraph checkpoint。
- Provider：`id=test`、`protocol=openai-responses`、`base_url=https://api.codesonline.dev/v1`、`model=deepseek-v4.1-flash`、`secret_ref=provider/test/api_key`、`enabled=1`；thinking/reasoning 元数据可用。
- 系统钥匙串：`backend=keychain`、`secure=true`、secret 存在；未读取、打印或写入密钥。

E0 v2 使用 01 版代码（临时 worktree `1e920e8`）创建，worktree 已删除。

- **E0 v2 backup_id：`backup-20261210T013010Z-4a4215b3`**
- 路径：`.e2e-data/h2-real-e4-v2/backups-e0-v2/backup-20261210T013010Z-4a4215b3`
- schema：`0015_reasoning_level`
- 行数：Workspace=1、Profile=2、Conversation=2、Message=2、Run=2、Artifact=2
- 恢复验证：`integrity_check=ok`、外键违规 0、messages=2/runs=2/artifacts=2。

## 2. 0017 升级与 prepare

- 当前 HEAD 将 source 从 `0015_reasoning_level` 升级到 `0017_h2_rewrite_history_ownership`。
- `h2_contract_apply.py --prepare`：`status=prepared`。
- Expert ID：`460f8918cdcc4e80a50b11b0622ebce4`。
- WRC runtime_id=`legacy-default`；runtime_home=`source/workspaces/workspace-e4/runtime`。
- 映射 `legacy-expert -> 460f8918...` 存在。
- 旧 Home 保留；新 Expert Home 与新 Workspace runtime Home 已创建并复制。
- 0017 Artifact 修复已生效：`artifacts.profile_id` 的 `notnull=0`，为 NULL 允许。

## 3. 真实模型 Run（pre-contract 0017）

启动参数：
`SYNCore_DATA_DIR=<source>`、`SYNCore_WORKSPACE_DIR=<workspace>`、`SYNCore_H2_PRECONTRACT_ACCEPTANCE=1`、`SYNCore_RUNTIME=octop`、`SYNCore_SECRET_STORE=auto`。

WRC 与 Expert 均设置为 `test/deepseek-v4.1-flash`、thinking=true、reasoning_level=medium（runtime_revision=2）。

| 范围 | run_id | 状态 | 耗时 | tokens | 新 Message | 新 Artifact |
| --- | --- | --- | --- | --- | --- | --- |
| 普通 Workspace | `efc9007dec6642699397d6a45fe3b7b1` | succeeded | 61.888s | 30883 | 2 | 1 |
| Expert | `36a63b1ba3ee44229896cd2e976e5d22` | succeeded | 13.242s | 31329 | 2 | 1 |

Artifact 下载验证：
- `e4-default.txt`：15 bytes，sha256 `3db8f448...32c4`，内容 `REAL-E4-DEFAULT`，HTTP 200。
- `e4-expert.txt`：14 bytes，sha256 `3e6fbe2b...1315`，内容 `REAL-E4-EXPERT`，HTTP 200。

对应数据库行 `profile_id=NULL`，新所有权列分别为 `workspace_id=workspace-e4` 与 `expert_owner_id=460f8918...`。两个 Home 的 checkpoint 均从 1 增至 3，memory 41 表可解析。

真实 Run 后停写，未再写入 source。

## 4. 0017 pre-contract v3 与独立恢复

- **v3 backup_id：`backup-20261210T013221Z-687a4fb9`**
- 路径：`.e2e-data/h2-real-e4-v2/backups-v3-precontract/backup-20261210T013221Z-687a4fb9`
- schema：`0017_h2_rewrite_history_ownership`
- 行数：messages=6、runs=4、artifacts=4、experts=1、workspace_runtime_configs=1、approvals=2、run_events=16。
- 包含旧表/旧映射、新 Home hash，以及两个显式新 Home checkpoint DB。
- 创建时临时恢复：`integrity_check=ok`、外键 0、messages=6/runs=4/artifacts=4。

恢复到 `.e2e-data/h2-real-e4-v2/restore`：
- 复制并重定位 Workspace、WRC runtime_home/legacy_agent_home、experts.agent_home/working_root、mapping legacy_agent_home；同时修正旧表 agent_profiles.agent_home。
- **恢复副本 DB 中 source 根路径残留：0**。
- `integrity_check=ok`、外键违规 0；历史 messages=6、runs=4、artifacts=4。

## 5. 恢复副本验收

启动恢复副本 pre-contract Host（端口 8766）后：

- bootstrap 200；Workspace 与 Expert 历史消息均可见。
- 4 个 Artifact 全部 HTTP 200 且内容正确：两个历史 agent_home Artifact + 两个新 workspace Artifact。
- `/api/workbench/experts` 200，返回 1 个 Expert。
- `/api/workbench/profiles` **404**。
- 恢复副本真实短对话：`83d4c4a30294458b89d3937c9c7e3ae0`，succeeded，5.649s，14258 tokens，回复 `RESTORE-E4-OK`。
- 恢复副本两个 Home 的 checkpoint/memory 均可解析：workspace checkpoint=4，expert checkpoint=3，memory_nodes 各 2 行。

## 6. Playwright 浏览器验收

环境可用：Playwright Chromium headless + Vite dev server（127.0.0.1:5175 代理恢复 Host 8766）。

- 普通 Workspace 历史消息、已完成的真实 Run 消息与 `RESTORE-E4-OK` 可见。
- Expert 历史消息、Expert 真实模型回复与 Expert 名称（行内 `专家 · 隔离验收...`）可见。
- 网络请求包含 `/api/workbench/experts` 200，**没有任何 `/profiles` 请求**。
- 无 console error。
- 截图：`browser-workspace.png`、`browser-expert.png`；证据：`browser-evidence.json`。

## 7. acceptance / recovery

- `.scratch/h2-expert-migration/e4-v2/acceptance.json`
- `.scratch/h2-expert-migration/e4-v2/recovery.json`

六项 checks 均为 `passed`：workspace_history、expert_history、checkpoint_memory、backup_restore、browser_no_profiles、legacy_cleanup_safety；P0/P1=0；`e0_backup_id=backup-20261210T013221Z-687a4fb9`。

## 8. 0018 contract

`h2_contract_apply.py --apply` 输出：

- status=applied
- revision_before=`0017_h2_rewrite_history_ownership`
- revision_after=`0018_h2_contract_cleanup`
- ddl_applied=true
- deleted_legacy_homes：`source/agents/legacy-default`、`source/agents/legacy-expert`

0018 后核验：

- `agent_profiles`、`legacy_profile_expert_map` 均不存在。
- `conversations.profile_id`、`artifacts.profile_id` 均不存在。
- 旧 Home 已删除；cleanup manifest 不再存在。
- 数据保留：Conversation=2、Message=6、Run=4、Artifact=4、Expert=1、WRC=1。
- 外键违规 0，integrity=ok。
- 正常 0018 Host（不带 pre-contract 开关）bootstrap、历史、Expert/Workspace、4 个 Artifact 下载、runtime-config 均 200；`/profiles` 404；所有 Run succeeded。

## 9. post-09 备份与恢复

- **post-09 v3 backup_id：`backup-20261210T013558Z-675db424`**
- 路径：`.e2e-data/h2-real-e4-v2/backups-v3-post09/backup-20261210T013558Z-675db424`
- schema：`0018_h2_contract_cleanup`；messages=6、runs=4、artifacts=4。
- 创建时自动恢复：integrity ok、外键 0。
- 独立 restore 到 `.e2e-data/h2-real-e4-v2/restores/post09`：revision=0018、integrity ok、外键 0、旧表不存在、messages=6/runs=4/artifacts=4/experts=1。

## 10. 证据文件

- `real-runs-0017.json`、`real-runs.log`：pre-contract 真实 Run。
- `precontract-bootstrap.json`、`wrc-update.json`、`expert-update.json`。
- `restore-v3-result.json`、`restore-api-evidence.json`、`restore-api.log`。
- `post09-api-evidence.json`、`post09-api.log`。
- `browser-evidence.json`、`browser-workspace.png`、`browser-expert.png`。
- `acceptance.json`、`recovery.json`。
- 日志：`host-precontract.log`、`host-restore.log`、`host-post09.log`。
- `seed_0015.py`、`run_real.py`、`restore_v3.py`、`verify_restore.py`、`verify_post09.py`、`browser_check.cjs`。

## 11. 失败与未验证项

- 产品失败：无。上一轮 P0 的 `artifacts.profile_id` 已由 `823e2c1` 修复，本轮两次真实 Run 均成功落库。
- Harness 期间有一次旧 token 路径导致的 401；在创建任何 Run 前修正，未写入 source，不计入产品失败。
- 未验证项：无。
- 未修改仓库跟踪文件；HEAD 仍为 `823e2c1`；未提交。
