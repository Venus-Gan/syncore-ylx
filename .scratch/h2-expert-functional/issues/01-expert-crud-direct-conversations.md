# 01: Expert CRUD 与直属 Conversation

**What to build:** 用户 Expert 支持创建、读取、更新、归档/恢复；Expert 直属 Conversation 支持创建多个会话、历史读取、发送 Run、取消、HITL、Artifact 与恢复。新增 0019+ 功能迁移，并让已完成 0018 的库在普通启动时自动应用后续功能迁移；迁移期闸门仍只保护 0018。

**Blocked by:** None (can start immediately)

**Status:** done

- [ ] POST /experts 创建用户 Expert，生成独立 Home/working root，default WRC 不进入 Expert API。
- [ ] GET/PATCH/archive/unarchive Expert；活动 Run 阻止 material change；runtime_revision 只随执行配置变化。
- [ ] POST/GET /experts/{id}/conversations 创建/列出直属 Conversation；workspace_id 为空、expert_owner_id 正确。
- [ ] 直属 Conversation 可发送 Run、取消、HITL、Artifact、恢复；Expert Home 与 memory 隔离。
- [ ] 普通启动在 revision>=0018 时应用 0019+ 功能迁移；0017 旧库仍停在闸门，不自动跨 0018。
- [ ] 前端有最小 Expert 列表/创建/编辑/归档与直属会话入口；OpenAPI/TS 同步。
- [ ] 后端全量、前端、契约、迁移、架构、文档检查通过。
