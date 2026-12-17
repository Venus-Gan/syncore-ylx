# 04: H1-G3 WorkbenchStore facade 内部仓储抽离

**What to build:** 调用方继续通过稳定的 WorkbenchStore facade 获得原有事务与业务语义，而 Workspace、Conversation、Run、Approval、Event、Artifact 的持久化实现可按聚合内聚演进，application 不被迫依赖新的 God Store port。

**Blocked by:** 02 H1-G2 Run 领域状态与安全策略抽离

**Status:** done

- [ ] WorkbenchStore 公开方法签名、返回值和事务语义保持兼容，直接调用方无需了解内部 repository。
- [ ] 优先抽离 Workspace/Conversation/Run，并完成 Approval/Event/Artifact 的合理内部归属，不机械地每类一文件。
- [ ] application 所需小 ports 由调用方拥有，facade 在适配层实现；没有 ports/store.py 式 God Store。
- [ ] SQLAlchemy records 不进入 API，迁移、并发、快照、审批一次性领取、事件序号与删除测试全部通过。
- [ ] 未批量接受快照或改变数据库结果，模块 overview、直接依赖、history 与测试选择已更新。
