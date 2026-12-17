# 10: H2 最终 P1 加固

**What to build:** 修复最终总审的 3 个 P1：ExecutionSnapshot 冻结完整 system prompt；活跃 WorkspaceExpert Run 阻止 Expert 更新/归档；实现 Expert DELETE 并解除 Workspace 删除死锁。附回归、文档和冷迁移/浏览器验证。

**Blocked by:** 01–09

**Status:** done

- [x] 0028 迁移：execution_snapshots 冻结 system_prompt/prompt hash；HITL 恢复只读 Snapshot，不读 live Expert.prompt；旧 Snapshot 兼容/回填。
- [x] has_active_for_expert 覆盖 scope_kind=workspace_expert（join workspace_experts）；Expert PATCH/archive 在锁内阻止活动 Run；补竞态回归。
- [x] DELETE /experts/{id}：要求已归档、显式 confirm、无活动 Run、无 WorkspaceExpert 引用（或明确阻断规则）；清理直属 Conversation/Home；保留 Workspace/WorkspaceExpert 记忆与文件。
- [x] Workspace 删除不再因 experts.source_workspace_id 阻断；按来源语义置空/保留，补测试。
- [x] 前端 Expert 删除确认；OpenAPI/TS；P2：Runbook head 0027、favicon 404、票/文档状态。
- [x] 全量门禁 + 冷迁移 0018→0028 + 生产只读副本升级 + 备份/恢复 + H2 11 条 E2E。