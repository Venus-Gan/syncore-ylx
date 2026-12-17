# 06: H1-G5 RunCoordinator 与 EventJournal/SSE 分离

**What to build:** RunCoordinator 保留准入、执行、取消、审批和 events 的稳定外观，内部 RunAdmission、ExecutionLoop 与 EventJournal/subscriber 各自拥有清晰职责；draft/live buffer、durable event 和 API StreamingResponse 不再混在同一层。

**Blocked by:** 04 H1-G3 WorkbenchStore facade 内部仓储抽离；05 H1-G4 OctopRuntime facade 内部装配与投影抽离

**Status:** done

- [ ] 对外 RunCoordinator 准入、取消、审批和事件接口保持兼容。
- [ ] RunAdmission、ExecutionLoop、EventJournal/SSE subscriber 内聚分离，application 不导入 FastAPI 或 API schemas。
- [ ] draft/live buffer 与 durable event 的所有权明确，终态 replay 和断连恢复语义不变。
- [ ] 事件持久化、慢订阅者、reset、取消、HITL、崩溃恢复与并发测试通过。
- [ ] 100k delta、QueueFull、断连与终态 replay 保持既有语义，模块文档与 history 同步。
