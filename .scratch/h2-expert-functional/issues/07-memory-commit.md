# 07: MemoryCommit 与长期记忆写入

**What to build:** 长期记忆只能通过 application MemoryCommit 写入，owner 只能是 Expert 或 Workspace；记录来源 Conversation/Run/Attempt、actor、内容 hash、revision、review 状态、撤销/删除；checkpoint 不自动入库。

**Blocked by:** 01 — Expert CRUD 与直属 Conversation；02 — WorkspaceExpert 生命周期

**Status:** done

- [ ] memory_commits 表与 0023+ 迁移；owner_kind/owner_id、来源链、supersedes/撤销/删除。
- [ ] application MemoryCommit 写入/读取/审查/撤销 API；runtime 不能直接写 Host 长期记忆。
- [ ] Expert 与 Workspace 记忆隔离；WorkspaceExpert 不能成为 owner；跨作用域复制需显式审查。
- [ ] 删除/备份/恢复按 owner 保留来源链；checkpoint 不自动成为 MemoryCommit。
- [ ] 后端/API/测试/文档。
