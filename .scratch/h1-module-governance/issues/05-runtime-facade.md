# 05: H1-G4 OctopRuntime facade 内部装配与投影抽离

**What to build:** OctopRuntime 继续作为稳定 RuntimeAdapter，对外只消费明确 RuntimeRequest/ExecutionSnapshot 子视图并产生带 attempt_id 的事件；Provider/Model 装配、AgentFactory、Stream 投影和 Checkpoint 删除成为内部实现细节，Host records 不再被 runtime 反查。

**Blocked by:** 02 H1-G2 Run 领域状态与安全策略抽离

**Status:** done

- [ ] RuntimeAdapter 兼容 facade 与 application 拥有的公开 runtime port 保持单一事实源。
- [ ] Provider/Model 装配、Agent 生命周期、流事件投影和 checkpoint 删除完成内聚抽离，不制造浅 Protocol。
- [ ] runtime 不读取 Host records，事件保留 attempt_id，HITL 与取消语义不变。
- [ ] Octop 1.0.14 私有 _file_capture/_workspace 访问集中在一个 adapter 内。
- [ ] runtime_request、runtime_adapter、runtime_backend、隔离、真实三协议、HITL 与 checkpoint 测试通过，文档同步。
