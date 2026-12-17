# H2 真实数据副本迁移验收报告

- 执行时间：2026-12-10（Asia/Shanghai）
- 生产数据根：/home/system/.syncore-ylx，未读写；mtime 保持 2026-12-08 12:26:45.282453593 +0800
- 真实副本：.e2e-data/prod-migration-copy/source
- 原始 0014 只读副本：.e2e-data/prod-migration-copy/source-0014-pristine
- 恢复副本：.e2e-data/prod-migration-copy/restore
- post-09 restore：.e2e-data/prod-migration-copy/restores/post09
- 代码：起点 823e2c1；执行期间集成分支新增 4694bbf（仅文档，app/scripts/packages/apps 无 diff），实际代码一致。
- 最终状态：通过。

## 1. 真实副本初始数据

0014 DB 审计：

- 3 Workspace、4 Conversation、3 default Profile、1 failed Run、1 Message、0 Artifact、0 real checkpoint。
- Provider：test / openai-responses / https://api.codesonline.dev/v1 / deepseek-v4.1-flash，secret_ref=provider/test/api_key；未读取密钥。
- 真实 Workspace roots：/home/system/syncore-workspace、/home/system/DSHProjet、/home/system/DSHProjet/home。
- 真实 Agent Home 副本在 source/agents/<profile-id>；DB 原路径指向生产，已在副本内重写。

副本内路径处理：

- 3 个真实 Workspace 映射到 prod-migration-copy/workspaces/<workspace-id>。
- 3 个真实 default Profile 的 agent_home 重写为 source/agents/<profile-id>。
- 真实 Workspace 文件内容未复制：H2 备份边界不包含 Workspace 文件，且真实 Artifact=0；只保留隔离目录和 DB 路径映射。未写入任何生产 Workspace。

## 2. 0015 数据集与 E0 v2

在 0014 副本上升级到 0015_reasoning_level，新增：

- 测试 Workspace workspace-e4-test，独立目录。
- legacy-default-test（default）与 legacy-expert-test（expert）。
- conversation-default / conversation-expert，各自历史 Message、succeeded Run、Artifact。
- 两个测试 Home 的 MEMORY.md、artifacts/history.txt、完整 41 表 memory.sqlite 与 checkpoint。
- 共 5 个 Profile、6 个 Conversation；真实 3 Workspace/4 Conversation 全部保留。
- 初始计数：Workspace=4、Profile=5、Conversation=6、Message=3、Run=3、Artifact=2。

失败尝试保留：

- 第一次 0015/E0 使用副本原有 provider_models.context_window=1，真实 Run 在模型调用前返回 Context remains above the input budget（1.7s / 1.2s），未产生 Artifact。
- 该副本与 E0 保存为 source.attempt-context1、backups-e0-v2.attempt-context1，未用于最终验收。
- 从 pristine 重建后，仅在隔离副本内把模型窗口修正为 512000/128000，再重新生成 E0。

最终 E0 v2：

- backup_id：backup-20261210T014255Z-2818d0cb
- 路径：.e2e-data/prod-migration-copy/backups-e0-v2/backup-20261210T014255Z-2818d0cb
- schema：0015_reasoning_level
- 计数：Workspace=4、Profile=5、Conversation=6、Message=3、Run=3、Artifact=2。
- 恢复验证：integrity ok、外键 0、messages=3/runs=3/artifacts=2。
- 01 版临时 worktree 已删除。

## 3. 0017 prepare 与真实模型 Run

当前代码升级到 0017，--prepare 成功：

- 4 个 WorkspaceRuntimeConfig。
- 1 个测试 Expert：32602266b8b3431199864e6421d5e54f。
- 旧 5 个 Home、旧表、旧映射保留。
- 3 个有 checkpoint 的新 Home：真实 b579 runtime、测试 Workspace runtime、测试 Expert Home。

WRC 与 Expert 均设为 test/deepseek-v4.1-flash、thinking=true、reasoning_level=medium。

| 范围 | run_id | 状态 | 耗时 | tokens | Artifact |
| --- | --- | --- | --- | --- | --- |
| 测试 Workspace default | 1b2bda77f7374ee68d7b19774070e5dc | succeeded | 15.820s | 31078 | REAL-E4-DEFAULT 下载 200 |
| 测试 Expert | 11abc348f63e46fb99bd8091977d9693 | succeeded | 19.289s | 31090 | REAL-E4-EXPERT 下载 200 |

两个新 Artifact 的 profile_id=NULL，0017 Artifact 修复在真实副本上生效。真实历史 Run 2254d38ef4c2439992a4c0e8ee039ce4 保持 failed 且可读。

## 4. 0017 v3 与多 Workspace 恢复

- v3 backup_id：backup-20261210T014420Z-2829b90b
- schema：0017；Workspace=4、Conversation=6、Message=7、Run=5、Artifact=4、Expert=1、WRC=4。
- 显式 checkpoint：真实 b579 runtime、测试 Workspace runtime、测试 Expert Home。

恢复到 prod-migration-copy/restore：

- 4 个 Workspace 各自映射到 restore/workspaces/<workspace-id>；测试 Workspace 保持独立目录。
- WRC runtime_home/legacy_agent_home、Expert agent_home/working_root、mapping legacy_agent_home、旧 agent_profiles.agent_home 全部重写。
- 恢复副本 DB 中 source/生产路径残留：0。
- integrity ok、外键 0；4 Workspace、6 Conversation、7 Message、5 Run、4 Artifact。

恢复副本 Host 验证：

- 真实 4 个 Conversation 全部 200：a52... 的历史消息「你好啊，你有什么功能」和 failed Run 可读；其余 3 个空会话可读。
- 测试 Workspace/Expert 历史可读。
- 4 个 Artifact 全部下载 200。
- /experts 200；/profiles 404。
- 恢复副本真实短对话：f4942b9eb4c64f2094000f1e2ed0d9ce，succeeded，13.689s，回复 RESTORE-PROD-E4-OK。
- checkpoint/memory：真实 b579 与两个测试 Home 的 checkpoint 均可由 Octop Memory 解析；测试 Workspace/Expert memory_nodes 各 2。真实两个空 Workspace 无 memory/checkpoint，与其无 Run 一致。

## 5. Playwright

环境可用：Chromium headless + Vite dev server（5175 代理恢复 Host 8766）。

- 普通 Workspace 历史、真实 Run 消息与恢复短对话可见。
- Expert 历史、Expert 名称与真实回复可见；active row 断言为 Expert 标题。
- /experts 200；网络中没有 /profiles 请求；无 console error。
- 截图：browser-workspace.png、browser-expert.png；证据：browser-evidence.json。
- 双入口指普通 Workspace 与 Expert 两个 UI 入口；真实 4 个 Conversation 的逐条读取由恢复副本 API 证据覆盖。

## 6. acceptance / recovery 与 0018

- acceptance：.scratch/h2-expert-migration/e4-prod/acceptance.json
- recovery：.scratch/h2-expert-migration/e4-prod/recovery.json
- 六项 checks 全部 passed；P0/P1=0；e0_backup_id=backup-20261210T014420Z-2829b90b。

--apply 输出：

- status=applied
- revision：0017_h2_rewrite_history_ownership -> 0018_h2_contract_cleanup
- deleted_legacy_homes：5 个旧 Home（3 个真实 default + 2 个测试 Profile）。
- ddl_applied=true

0018 后：

- agent_profiles、legacy_profile_expert_map 不存在。
- conversations.profile_id、artifacts.profile_id 不存在。
- 4 Workspace、6 Conversation、7 Message、5 Run、4 Artifact、1 Expert、4 WRC 保留。
- 真实 failed Run 与历史消息仍可读；外键 0、integrity ok。
- 正常 0018 Host 验证 4 Workspace、6 Conversation、4 Artifact 下载、Expert、WRC、/profiles 404 全部通过。

## 7. post-09 备份与恢复

- post-09 v3 backup_id：backup-20261210T014808Z-7b7a87c2
- schema 0018；Workspace=4、Conversation=6、Message=7、Run=5、Artifact=4。
- 自动恢复验证 integrity ok、外键 0。
- 独立 restore 到 prod-migration-copy/restores/post09：revision=0018、旧表不存在、integrity ok、外键 0、真实历史消息仍可读。

## 8. 失败/未验证项与边界

- 第一次真实 Run 因副本模型 context_window=1 失败；已保留副本并从 pristine 重建，最终数据不含这些失败 Run。修正仅发生在隔离副本内。
- 最终产品失败：无。
- 真实 Workspace 的文件内容未复制：真实 Workspace 根分别是一个空目录、仓库根和 2.5G 缓存目录；H2 备份不包含 Workspace 文件，且真实 Artifact=0，因此只做 DB 路径映射与独立目录创建，没有向生产 Workspace 写入。
- 未验证项：无。
- 未修改仓库跟踪文件、未提交、未打印密钥；生产数据根 mtime 未变。

## 9. 证据文件

- copy-0015-seed.json、real-runs-0017.json、real-runs.log
- precontract-bootstrap.json、wrc-update.json、expert-update.json
- restore-v3-result.json、restore-api-evidence.json、restore-api.log
- checkpoint-memory-evidence.json
- browser-evidence.json、browser-workspace.png、browser-expert.png
- acceptance.json、recovery.json
- post09-api-evidence.json、post09-api.log
- host-precontract.log、host-restore.log、host-post09.log
- seed_prod_copy.py、run_real.py、restore_prod_v3.py、verify_restore.py、verify_post09.py、browser_check.cjs
