# 05: ask_expert 子调用

**What to build:** 普通 Workspace 主 Agent 可通过受控 ask_expert(workspace_expert_id, task) 调用已登记实例；Host 创建 AgentInvocation，使用实例 runtime_home 与 Workspace 共享记忆，结果返回主 Run，不生成侧栏 Conversation。

**Blocked by:** 02 — WorkspaceExpert 生命周期；04 — RunAttempt/ExecutionSnapshot/AgentInvocation

**Status:** done

- [ ] ask_expert 工具只允许主 Agent 调用；禁止子调用再派生、未登记 ID、跨 Workspace、权限提升。
- [ ] 子调用有独立 runtime_id/checkpoint/thread、Workspace 共享 memory；不成为长期 Private memory。
- [ ] 事件写入同一 Run 调用树，含 run_id/attempt_id/invocation_id/parent_invocation_id/workspace_expert_id。
- [ ] 取消父 Run 结算整棵调用树；失败/超时/未知副作用明确。
- [ ] Fake/真实 runtime 集成测试与 SSE/日志关联。
