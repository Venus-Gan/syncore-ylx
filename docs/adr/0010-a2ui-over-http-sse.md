# ADR-0010：Agent 富 UI 采用 A2UI 并经 HTTP 与 SSE 传输

> ID：ADR-0010
> 状态：superseded
> 范围：agent-workbench
> 日期：2026-12-03
> Supersedes：无
> Superseded by：[ADR-0020](0020-conditional-a2ui-hybrid-events.md)

## 背景与问题

本地工作台需要在普通对话文本之外展示表格等富内容，并支持后续用户交互。octop-harness 负责 Agent 执行但不提供 Web 渲染协议；A2UI 提供流式 JSON UI 消息、Catalog、Agent 端解析与校验以及 Web 渲染能力，但不规定必须使用某一种传输。

需要确定 UI 描述格式、octop 流到渲染器的投影方式、用户 action 的返回通道，以及普通消息和 A2UI 消息的顺序与恢复语义。

## 决策

1. 使用 A2UI v1.0 作为 Agent 富 UI 协议，并维护 syncore-ylx 自己的受信 Catalog。包版本与协议版本分别治理。
2. 后端通过 `A2UIStreamProjector` 将正常 assistant token 流送入 A2UI Agent SDK 的流式 parser：普通文本投影为消息事件，合法 A2UI 内容投影为 `a2ui.message`。reasoning、工具参数和工具结果不进入该 parser。
3. Web 使用 A2UI React/Web Core 渲染受信 Catalog，不执行模型生成的任意 HTML 或 JavaScript。只有通过协议和 Catalog 校验的消息才发送给 renderer；失败时提供文本降级和明确错误。
4. 使用 HTTP POST 承载发送消息、取消、HITL 和 A2UI action，使用 SSE 承载后端到 Web 的有序事件。当前不引入 WebSocket、AG-UI、A2A 或 ACP。
5. 每个 Run 使用单调递增的事件序号。浏览器通过 Conversation 快照与 SSE 续订恢复；token delta 不持久化，最终文本和已验证 A2UI 消息进入应用读模型。
6. 第一版 A2UI action 经后端校验后转换为结构化输入并创建新 Run，不直接调用任意后端函数。
7. LangGraph 原始 state、内部 configurable 和未筛选的 runtime chunk 不进入 Web 事件契约。

## 备选方案

- **WebSocket**：支持全双工，但当前服务端推送与低频客户端命令可由 SSE + POST 分别承担，不需要额外连接模型。出现高频双向绑定或客户端持续流式上传时复审。
- **AG-UI、A2A 或 ACP**：提供额外集成协议，但当前没有相应互操作需求，引入后不能替代本项目仍需定义的 Run 与读模型。
- **自定义 `render_ui` 工具**：适合以后由宿主确定性生成 UI；首版优先复用 A2UI 官方 prompt、流式 parser 和校验能力，不另造一套模型输出协议。
- **模型输出任意 HTML/JavaScript**：实现直接但扩大注入与执行风险，不符合受信 Catalog 的安全边界。

## 后果

- HITL 与 A2UI action 不需要 WebSocket，仍可在同一 Run 的事件序列中表达审批前后过程。
- 应用需要维护事件顺序、SSE 重连、A2UI 消息持久化、Surface 归属和解析失败降级。
- A2UI 包升级必须同时检查 Python parser、Web renderer、Catalog 和协议兼容性，不能只验证安装成功。
- 大数据量 UI 需要后续限制消息大小并设计分页或 Artifact 引用，避免把大文件或大量二进制内容放入对话和 A2UI 消息。
- 未来增加其他 transport 时应复用工作台外层事件语义，而不是让业务逻辑依赖 SSE。

## 当前架构落点

- [Agent 工作台总览](../modules/agent-workbench/overview.md)记录 A2UI 投影、时序、接口和数据读模型；初始为规划，P0 已实现，当前状态以模块索引为准。
- [工具链版本治理](../architecture/toolchain-versioning.md)分别登记 A2UI 包版本与协议版本。
- 协议与传输约束以 [A2UI v1.0 specification](https://a2ui.org/specification/v1.0-a2ui/) 为上游事实源。

## 验证与复审

首个垂直切片需要验证混合文本与 A2UI 的流式解析、非法消息拦截、表格渲染、页面刷新后的 Surface 重建、SSE 断线续订、action POST 和解析失败降级。出现高频双向状态同步、多人实时协作或外部协议互操作需求时复审传输选择。
