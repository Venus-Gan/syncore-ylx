# 02: H1-G2 Run 领域状态与安全策略抽离

**What to build:** Run 状态、合法迁移、活动/终态集合与安全策略解析拥有独立领域归属；审批适配器继续负责脱敏、HITL 归一化和 resume，外部 security_snapshot、action_hash 与审批行为保持等价。

**Blocked by:** 01 H1-G1 显式 composition root 与 Runtime 依赖方向

**Status:** done

- [ ] RunStatus、ACTIVE/TERMINAL、合法迁移和默认值移入 domain，既有 Store 与 Coordinator 行为不变。
- [ ] SecurityPolicy/Snapshot 解析与审批 DTO 适配分离，当前公共 security_snapshot 内容保持兼容。
- [ ] 策略只能收窄；非法 root 被拒绝；policy_hash 稳定且敏感值不进入 hash 原文。
- [ ] G2a/G2b、HITL、路径拒绝、action_hash 与新增领域/策略单元测试通过。
- [ ] 模块 overview、history 与需求追踪按实际变化更新，不改变 HTTP、SSE、数据库或目录语义。
