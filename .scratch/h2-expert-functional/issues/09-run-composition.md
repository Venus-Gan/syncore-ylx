# 09: 请求级 RunComposition 与 Snapshot 投影

**What to build:** 在 Run 准入时把 Conversation.next_composition 与 ConversationParticipant 快照为请求级 RunComposition，持久化到 Run；ExecutionSnapshot 固化参与者 roster 与主执行者；历史 Run 的组合不随后续草稿变化。补齐 F04 票中缺失的 RunComposition 项。

**Blocked by:** 03（参与者/next_composition）、04（RunAttempt/Snapshot）、06（主执行者切换）

**Status:** done

**Implementation evidence:** commit `c7eb8b0` + follow-up commit; 0027/legacy 回填/准入冻结/Snapshot 投影/组合事件/DTO/前端/文档已完成。回归覆盖归档 Expert 重放、损坏组合失败关闭与 retry/cancel 组合不变。

- [x] 领域对象 RunComposition（主执行者 kind/id、participant workspace_expert ids、requested revision、created_at）。
- [x] 持久化：runs.composition_json（或等价）与 execution_snapshots.composition_json；迁移 0027，回填旧 Run 为 legacy composition。
- [x] Run 准入从 next_composition + participants 冻结 composition；F06 主执行者解析改读 RunComposition，不再直接读 live next_composition。
- [x] Snapshot 含 composition/participants 投影；run.composition_selected 事件或等价事实，含 run_id/attempt_id/composition hash。
- [x] API RunDTO/Snapshot 暴露 composition；历史 Run 不变；草稿更改不影响已创建 Run。
- [x] 测试：普通 Workspace、参与者、主执行者切换、ask_expert 父 Run、旧 Run 回填、Snapshot 参与者投影、历史不变、单 head 0027。
- [x] 更新 F04/F08 票与文档，不再声称 RunComposition 已完成直到本票通过。