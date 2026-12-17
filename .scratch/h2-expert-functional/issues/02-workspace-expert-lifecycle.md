# 02: WorkspaceExpert 生命周期

**What to build:** Workspace 可添加 Expert 实例，固定 expert_revision，创建独立 runtime_home/checkpoint，只使用 Workspace 共享长期记忆；支持配置覆盖、显式同步、归档、删除和活动 Run 阻止。

**Blocked by:** 01 — Expert CRUD 与直属 Conversation

**Status:** done

- [ ] workspace_experts 表与 0020+ 迁移；活跃 (workspace_id, expert_id) 唯一。
- [ ] 添加时固定 Expert revision、创建受控 runtime_home；不创建私有长期 memory namespace。
- [ ] 更新 config_overrides/显式同步 revision；活动 Run 阻止。
- [ ] 归档实例后历史可读；删除实例清理运行状态但保留 Expert/Workspace 记忆与文件。
- [ ] “归档后不能加入新 Conversation”的最终拒绝由 03 参与者切片通过 ConversationParticipant 入口验证；F02 只保留 archived_at seam。
- [ ] Expert 更新不自动改变已有实例；历史 ExecutionSnapshot 不变。
- [ ] API/OpenAPI/TS/前端最小入口与测试。
