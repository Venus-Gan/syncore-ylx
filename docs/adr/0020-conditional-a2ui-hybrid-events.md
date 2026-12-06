# ADR-0020：条件化 A2UI 并采用混合事件持久化

> ID：ADR-0020  
> 状态：accepted  
> 范围：agent-workbench  
> 日期：2026-12-06  
> Supersedes：ADR-0010  
> Superseded by：无

## 背景与问题

ADR-0010 的 HTTP POST + SSE、受信 Catalog 和轻量事件取舍仍然适用，但 A2UI 不能成为 Harness 硬依赖；活跃流重连还需要有界 delta 与明确的快照重置语义。

## 决策

1. 保留 HTTP POST + SSE、有序公共 seq、受信 Catalog 和 A2UI action 创建新 Run；当前不引入 ACP、AG-UI、A2A 或 WebSocket。
2. A2UI 是可选产品投影，只按 Surface/Workspace 条件启用；非法内容继续文本降级，不执行任意 HTML/JavaScript。
3. Host 持久化生命周期、工具、审批、最终消息和已验证 A2UI 等关键事实；live token delta 使用有界缓冲区，不做全量事件溯源。
4. durable replay、buffer replay 与 live follow 共用连续 seq。delta 缺口无法补齐时发送带 reset 的 Run snapshot，再从最新 seq 继续。
5. 终态重放必须立即结束；慢消费者不得拖垮 Run 或其他订阅者。
6. 原始 runtime state/configurable/chunk 不直接进入 Web 契约，事件演进必须同步生产者、消费者、Schema 与生成物。

## 备选方案

- 全量事件溯源：可精确重放，但每 token 入库会增加 SQLite 写入和迁移成本。
- 只存最终消息：简单，却无法可靠支持活跃流重连和中途诊断。
- 把 A2UI 写入内核或自研 DSL：分别造成宿主耦合或重复建设协议与 renderer。

## 后果

- 需要测试有界缓冲、reset、终态重放、慢消费者、断线重连和消息去重。
- A2UI 升级同时验证 Python parser、Catalog、renderer 和持久化投影。
- 本 ADR 描述目标恢复语义，不代表现有实现已通过。

## 当前架构落点

当前 a2ui_projector.py、runtime_adapter.py 与 SSE 测试是迁移基础；G0/G3 先建立证据再修改行为。

## 验证与复审

验证混合文本/A2UI、条件开关、非法降级、10 万 delta 有界行为、缺口 reset、终态重放和 action POST。出现持续双向流或外部互操作需求时复审传输。
