# 03: 参与者与 next_composition

**What to build:** Workspace Conversation 可添加/移除 ConversationParticipant，并把下一 Run 的主执行者/参与者写入 Conversation.next_composition；只有无活动 Run 时可改，历史不变。

**Blocked by:** 02 — WorkspaceExpert 生命周期

**Status:** done

- [x] conversation_participants 表与 0021+ 迁移；unique(conversation_id, workspace_expert_id)。
- [x] 添加/移除/查询参与者 API，校验实例属于同一 Workspace 且未归档。
- [x] next_composition 可编辑草稿；活动 Run 返回冲突；不改变 Conversation 所有权。
- [x] 历史 Conversation snapshot 保留参与者/组合摘要；删除/归档语义正确。
- [x] 前端参与者选择器与组合摘要；OpenAPI/TS 同步。
