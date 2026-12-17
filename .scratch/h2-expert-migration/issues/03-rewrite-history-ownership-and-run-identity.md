# 03: 重写历史所有者、Artifact 归属与 Run 运行身份

**What to build:** 保留迁移期 profile_id 旧列，同时回填每个 Conversation 恰好一个所有者：旧 default 会话归 Workspace；旧用户 Expert 会话归新 Expert 直属。Artifact 按同一规则归属；用户 Expert 的历史 Run runtime_id 重写为新 Expert ID，default 的 Run 保留原 runtime_id 并解析到 WorkspaceRuntimeConfig。旧表与旧 Home 仍是冻结快照，只做双读校验。

**Blocked by:** 02 — Expand 新 Expert 与 WorkspaceRuntimeConfig 结构

**Status:** done

- [ ] 每个 Conversation 的 workspace_id/expert_owner_id 恰好一个非空，且与旧 Profile 的 kind/workspace 映射一致。
- [ ] 每个 Artifact 的 Workspace/Expert 所有者可解析，旧到新计数一致，无孤儿外键。
- [ ] 用户 Expert 的 Run runtime_id 全部指向新 Expert；default Run runtime_id 保持不变并解析到 WorkspaceRuntimeConfig。
- [ ] 历史消息、Run、Artifact 通过 Host application boundary 可读；旧 profile_id 只作迁移校验，不参与新所有权判断。
- [ ] 行数、映射、外键和抽样内容校验失败时迁移失败并保留旧结构。
- [ ] 旧表、旧 Home 和旧映射不删除，不建立长期双写。
- [ ] 专项迁移测试覆盖 default、单 Expert、多 Workspace 和缺失映射。
