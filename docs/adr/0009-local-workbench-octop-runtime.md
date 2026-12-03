# ADR-0009：本地工作台在 FastAPI 进程内嵌入 octop-harness

> ID：ADR-0009
> 状态：superseded
> 范围：agent-workbench
> 日期：2026-12-03
> Supersedes：无
> Superseded by：[ADR-0011](0011-apps-web-local-workbench.md)

## 背景与问题

syncore-ylx 当前优先实现单本地用户的 Agent 工作台，交付形态为浏览器 Web 与本地 FastAPI 后端。用户体系、云端能力、ACP、Tauri 打包和发布不在当前阶段内。

octop-harness 是 Python runtime library，不提供工作台所需的 HTTP 接口、应用读模型或 Web UI。其 `HarnessAgentManager` 使用进程内注册表管理 Agent，并提供流式执行、取消、历史与 HITL 能力。需要决定 runtime 的进程归属、应用状态与 runtime 状态的所有权，以及执行生命周期的约束。

## 决策

1. 在 `services/api` 的 FastAPI 进程中嵌入一个 `HarnessAgentManager`，由应用 lifespan 创建和关闭；当前不引入独立 Python sidecar 或远程 runtime 服务。
2. 本地工作台通过 `OctopRuntimeAdapter` 使用 runtime。HTTP Routes、Web 和普通业务模型不接触 octop 配置对象、LangGraph state、checkpoint 结构或原始事件。
3. `AgentProfile` 对应一个 runtime agent 和一个 Agent Home；`Conversation` 对应一个 thread；`Run` 是应用层一次执行及其可能发生的 HITL resume。当前不另设独立 Workspace 聚合实体。
4. 每个 Conversation 同时最多一个活动 Run，不同 Conversation 可以并行。取消、审批和事件顺序由应用层 RunCoordinator 统一管理。
5. 应用 SQLite 保存 AgentProfile、Conversation、Run 和 Web 读模型；octop 自有 checkpoint、memory 与 session JSONL 继续由 octop 管理。两者不互相作为对方的存储实现。
6. 后端重启时不自动续跑。未结束 Run 标记为 `interrupted`，历史检查点保留；进程内 HITL 请求上下文不视为可跨进程恢复的应用状态。
7. 当前不启用 ACP，不要求 `services/api` 之外的云端用户或任务服务参与本地执行。

## 备选方案

- **独立 Python sidecar**：可以隔离进程，但当前会增加进程协议、生命周期和故障恢复复杂度；单进程 manager 已满足本地工作台需要。
- **远程 runtime 服务**：适合后续云端或多实例部署，当前会引入不必要的网络、认证和部署依赖。
- **Routes 直接创建 `HarnessAgent`**：会把配置、事件和资源清理解散到接口层，也不符合 octop 对 manager 入口的推荐。
- **复用 octop CLI 作为工作台后端**：CLI 面向终端交互，不承担本项目的 Web 读模型、Run 幂等和 A2UI 契约。

## 后果

- 首条执行链路保持单进程、单机和较低运维成本，octop 升级的影响集中在 adapter。
- 应用需要显式实现 Run 状态机、每会话并发约束、配置空闲重建和启动时的中断恢复。
- 应用 SQLite 与 runtime SQLite 分别需要版本演进和备份策略；不能用 Git 回滚替代数据恢复。
- 进程重启会中断活动执行，不能承诺无缝恢复 HITL。未来出现独立扩展、多实例或强隔离需求时，应重新评估 sidecar 或独立 runtime 服务。
- 当前决策不妨碍以后增加 Tauri 壳，但桌面打包不构成当前实现的输入。

## 当前架构落点

- [Agent 工作台总览](../modules/agent-workbench/overview.md)记录目标模块结构、Run 状态机和数据归属，当前为规划。
- [总体架构](../architecture/overview.md)登记本地 Web + FastAPI 的运行关系。
- octop-harness 上游边界见 [TencentCloud/octop-harness](https://github.com/TencentCloud/octop-harness)。

## 验证与复审

首个垂直切片需要验证 manager 的启动与关闭、每会话串行执行、跨会话并行、取消、HITL、配置重建、进程重启后的 Run 状态和历史读取。出现多进程执行、跨主机调用或独立扩缩容需求时复审本决策。
