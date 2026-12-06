# ADR-0009：本地工作台在 FastAPI 进程内嵌入 octop-harness

> ID：ADR-0009
> 状态：superseded
> 范围：agent-workbench
> 日期：2026-12-03
> Supersedes：无
> Superseded by：[ADR-0011](0011-apps-web-local-workbench.md)

本 ADR 已被 ADR-0011 替代，仅保留决策要点作历史追溯；当前目录与交付边界以 ADR-0011 为准。

## 背景与决策

本地工作台需要单进程内运行 Agent，octop-harness 提供 `HarnessAgentManager` 的流式执行、取消、历史与 HITL，但不提供 HTTP 接口、应用读模型或 Web UI。原决策是在 `services/api` 的 FastAPI 进程内嵌入一个 manager，经 `OctopRuntimeAdapter` 隔离 octop 类型；`AgentProfile`/`Conversation`/`Run` 分别对应 agent/thread/一次执行，应用 SQLite 与 octop 自有 checkpoint、memory、session JSONL 分离；每 Conversation 最多一个活动 Run，重启后未完成 Run 标记为 `interrupted` 且不自动续跑。备选的独立 sidecar、远程 runtime、Routes 直接创建 agent 和复用 octop CLI 因增加进程协议、认证或职责分散而被排除。

## 被替代原因与当前落点

后续确认本地后端与 Web 是同一联合交付应用，`services/api` 应保留给未来平台服务。ADR-0011 将后端位置改为 `apps/web/backend`，其余进程内 runtime、应用与 runtime 状态分离、每会话单活动 Run 等原则继续有效。

完整目标结构、Run 状态机和数据归属见[Agent 工作台总览](../modules/agent-workbench/overview.md)（初始为规划，P0 已实现，当前状态以模块索引为准）；运行关系见[总体架构](../architecture/overview.md)。
