# 09: 真实运行验收、删除旧结构并关闭 H2 出口

**What to build:** 在迁移后的真实 Host 上完成验收矩阵：普通 Workspace、Expert 直属、历史消息/Run/Artifact、checkpoint/memory 恢复、备份恢复和浏览器入口；无 P0/P1 后先把 Expert 来源 Workspace/受管工作根从临时映射落到稳定字段，再通过显式人工 contract 闸门删除旧 agent_profiles、旧 `agents/<profile-id>`、legacy 映射和迁移期旧列，并同批收缩备份白名单与映射查询。普通 Host 启动不得自动执行不可逆 contract。删除后旧入口和旧运行数据不再被引用，只能依赖备份恢复。

**Blocked by:** 08 — Profile 到 Expert 的命名收敛（宽重构）

**Status:** done (controlled real E4 + production root migrated; production has no Expert/Artifact)

- [ ] 每个 Conversation 恰好一个所有者；历史消息、Run、Artifact 可读且所有者正确。
- [ ] 每类 scope 至少一个历史 Run 在新 Home 下完成恢复；不同 Expert/Workspace 不串数据。
- [ ] 普通 Workspace runtime-config 可编辑，default 不出现在专家列表；Expert API 正常。
- [ ] 旧 /profiles 返回 404；前端不再产生旧请求；备份恢复演练通过。
- [ ] 浏览器验收覆盖普通 Workspace 和 Expert 入口，无 P0/P1。
- [ ] 删除映射前，RuntimeIdentity 不再依赖 legacy_profile_expert_map.source_workspace_id；Expert 直属 Snapshot 运行身份可解析，workspace_has_experts 限制收敛或明确保留。
- [ ] 普通启动默认只升级到 0017，不执行 0018、不删除旧 Home；检测到旧结构时输出显式 contract 执行指引。
- [ ] 提供显式 contract 命令/受控开关，DDL 前校验 E0 备份 manifest、E4 验收报告（无 P0/P1）和历史恢复演练证据；任一缺失或无效时在修改 schema 前失败关闭。
- [ ] 0018 成功后的旧 Home 清理仍受同一 contract 闸门控制；清理失败保留 manifest 可重试，不自动重跑 DDL。
- [ ] 补回归：默认启动不升级 0018/不删旧 Home；缺备份、缺验收报告、无效 manifest 在 DDL 前失败；闸门通过后才升级并清理；0018 DDL 中途失败不留下半删结构。
- [ ] 运行 Home 删除只接受精确 canonical root（agents/<id>、workspaces/<workspace-id>/runtime、experts/<expert-id>），拒绝数据根、中间目录、尾斜杠和 symlink；补安全边界回归。
- [ ] 明确 Expert 更新时 runtime_revision 的语义并补测试，避免 Provider/模型变更不产生新 revision 的历史行为被带入出口。
- [ ] 删除旧表、旧 Agent Home、旧映射与迁移期旧列后，迁移/备份/恢复测试仍通过。
- [ ] 删除 `legacy_profile_expert_map` 的同一变更中，从备份必需表白名单、manifest 所有权/映射摘要、基线脚本和缺表测试中移除该表，不留下 09 后必然 `missing_key_tables` 的路径。
- [ ] 新增 post-09 schema 的备份/恢复回归：映射表不存在时备份与临时恢复成功，历史消息/Run/Artifact 与所有者仍可读。
- [ ] 文档、Runbook、changelog 和模块状态更新；明确删除后只能从备份恢复。
