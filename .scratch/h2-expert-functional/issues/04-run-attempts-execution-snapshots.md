# 04: RunAttempt、ExecutionSnapshot 与 AgentInvocation

**What to build:** 把 Run 拆成用户意图与不可变 Attempt：新增 run_attempts、execution_snapshots、agent_invocations；每次实际执行创建 Attempt 并引用唯一 Snapshot；approval/artifact/event/invocation 带 attempt_id；取消、恢复、重试创建新 Attempt。

**Blocked by:** 01 — Expert CRUD 与直属 Conversation

**Status:** done

- [x] schema/domain 值对象与 0022+ 迁移；Run 与 Attempt 状态机、单活跃约束。
- [x] 准入创建 RunComposition/Attempt/Snapshot；模型、scope、policy、runtime_revision、config_hash 唯一事实源（RunComposition 由 F09/0027 完成）。
- [x] 执行、HITL、取消、恢复、重试、事件 seq/attempt_id、Approval/Artifact 关联完整。
- [x] API/DTO 暴露 Run 与 Attempt 两层；历史 Run 回填/兼容。
- [x] 并发、崩溃恢复、未知副作用不自动重放；后端/契约/前端测试。

**Follow-up:** 本票准入中的 RunComposition 部分由 F09（0027）补齐；RunAttempt/ExecutionSnapshot 主语义不变。