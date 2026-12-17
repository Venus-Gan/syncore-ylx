# 02: Expand 新 Expert 与 WorkspaceRuntimeConfig 结构

**What to build:** 增量新增 experts、workspace_runtime_configs、legacy_profile_expert_map，并给 Conversation/Artifact 增加 Workspace/Expert 所有权列；default Profile 迁为 Workspace runtime config，保留原 runtime_id、runtime_revision 与旧 home 映射；kind=expert 的 Profile 分配新不透明 ID 和 `experts/<expert-id>` 目标路径。旧表、旧 API、旧目录仍可读，旧代码路径行为不变。

**Blocked by:** 01 — 建立迁移前基线、备份与恢复闸门

**Status:** done

- [ ] 一个 Workspace 恰好一条 WorkspaceRuntimeConfig，default Profile 不出现在 experts。
- [ ] 每个旧 kind=expert 都获得唯一新 Expert ID，legacy 映射一一对应，不复用旧 ID。
- [ ] WorkspaceRuntimeConfig 保留 default 的原 runtime_id、模型/提示词/revision 与旧 home 映射。
- [ ] 新表/新列均为增量；旧 /profiles、Bootstrap、Conversation 读写测试仍通过。
- [ ] 重复运行迁移不产生重复 Expert、配置或映射；失败时不留下部分映射。
- [ ] 不移动或复制 checkpoint/memory 文件，不删除旧表、旧目录或旧列。
- [ ] 迁移、Store 与 API 回归通过；文档记录新结构与临时映射边界。
