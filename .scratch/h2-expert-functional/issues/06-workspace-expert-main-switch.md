# 06: WorkspaceExpert 主执行者切换

**What to build:** Workspace Conversation 的 next_composition 可选择已登记 WorkspaceExpert 作为下一 Attempt 主执行者；直接切换由实例真正执行，不是 ask_expert 冒充；历史 Attempt/Snapshot 不变。

**Blocked by:** 02 — WorkspaceExpert 生命周期；03 — 参与者与 next_composition；04 — RunAttempt/ExecutionSnapshot/AgentInvocation

**Status:** done

- [ ] 切换只在无活动 Run 时写入 next_composition；活动 Run 冲突/排队语义明确。
- [ ] 下一 Attempt 使用 WorkspaceExpert 的 runtime_home、revison、Workspace shared memory；config_hash 含 scope。
- [ ] 历史 Run/Attempt/Snapshot 不变；Conversation 所有权不变。
- [ ] API/前端切换入口与历史展示；取消/恢复/重试正确。
- [ ] 多 Workspace 实例隔离与权限不可提升测试。
