# Agent 工作台总览

> 模块 ID：`agent-workbench`
> 代码路径：`apps/web`（规划；前端 `src/`，后端 `backend/src/`）
> 状态：开发中；P0 功能已实现，真实模型待验证
> 维护责任：暂未指定
> 最后核对：2026-12-03

## 1. 功能与目标

Agent 工作台是 syncore-ylx 当前优先实现的本地产品模块。它通过本地 FastAPI 后端和浏览器 Web 提供 Agent 配置、会话执行、人工介入、富 UI 与本地产物能力。当前以单本地用户为前提，不把云端服务或桌面打包作为运行条件。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| AgentProfile 展示 | 已实现 | 展示名称、模型、提示词与 Agent Home；模型来自环境变量 `OPENAI_MODEL_NAME` |
| AgentProfile 编辑 | 部分实现 | 后端 `PATCH /api/workbench/profiles/{id}` 支持名称和提示词，前端未接入入口 |
| 模型与工具配置 | 未实现 | 模型只能经环境变量更换，且后端启动时用环境变量覆盖库中值；工具尚不可配置 |
| Conversation 与历史 | 已实现 | 每个 Conversation 属于一个 AgentProfile |
| Run 执行与流式消息 | 已实现 | 支持有序事件、取消和失败状态 |
| HITL | 已实现 | 审批后延续同一个 Run |
| A2UI 富内容 | 已实现 | 首个切片验证文本、基础容器和表格 |
| Artifact | 已实现 | 查看和下载 Agent 产生的本地文件 |
| 本地恢复 | 已实现 | 刷新恢复读模型；后端重启后标记未完成 Run |
| 用户体系与云端同步 | 不在当前范围 | 后续独立设计 |
| ACP、AG-UI、A2A | 不在当前范围 | 当前使用自定义 HTTP + SSE |
| Tauri 打包与发布 | 不在当前范围 | 核心能力完成后再评估 |

## 2. 边界

- **负责**：本地 Web 工作台、应用层 Agent/Conversation/Run 模型、Run 协调、Web 事件契约、A2UI 投影、应用读模型和 Artifact 元数据。
- **不负责**：登录与租户、云端同步、多实例调度、外部 Agent 协议互操作、octop 内部 memory/checkpoint 实现、桌面安装包。
- **代码归属**：`apps/web/src` 承载 React 与 A2UI renderer；`apps/web/backend/src` 承载应用服务、RunCoordinator、应用存储和 `OctopRuntimeAdapter`。后端以扁平应用模块为主，`api/` 是已确定的 HTTP/SSE 入口包，其他子包随真实职责增加。不在公共包提前放置本地应用专属装配。
- **应用与 runtime 决策**：见[ADR-0011](../../adr/0011-apps-web-local-workbench.md)。
- **富 UI 与传输决策**：见[ADR-0010](../../adr/0010-a2ui-over-http-sse.md)。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    User["本地用户"] -->|"浏览器操作"| Web["apps/web<br/>规划"]
    Web -->|"HTTP 命令 / SSE 事件"| Workbench["apps/web/backend<br/>规划"]
    Workbench -->|"Python adapter"| Octop["octop-harness<br/>单一进程内 manager"]
    Workbench -->|"应用读模型"| AppDB["应用 SQLite<br/>规划"]
    Octop -->|"checkpoint / memory / session"| RuntimeStore["Agent Home<br/>runtime 私有状态"]
    Workbench -->|"Artifact 元数据 / 文件"| Files["Agent workspace<br/>规划"]
```

阅读起点为本地用户。当前所有运行节点均为规划；Web 不直接读取 checkpoint、memory 或 Agent 文件系统。

### 3.2 内部结构图

```mermaid
flowchart LR
    Routes["HTTP / SSE Routes"] --> Service["WorkbenchService"]
    Service --> Coordinator["RunCoordinator"]
    Service --> Store["WorkbenchStore"]
    Coordinator --> Adapter["OctopRuntimeAdapter"]
    Adapter --> Manager["HarnessAgentManager"]
    Adapter --> Projector["事件投影器"]
    Projector --> A2UI["A2UIStreamProjector"]
    Projector --> Events["WorkbenchEvent"]
    A2UI --> Events
```

`OctopRuntimeAdapter` 集中处理 octop 类型与生命周期；Routes 和 Web 只使用工作台模型与事件。

### 3.3 Run 状态机

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: 接受执行
    pending --> failed: 启动执行失败
    running --> waiting_for_approval: 收到 HITL 请求
    waiting_for_approval --> running: 审批后 resume
    running --> cancelling: 用户取消
    waiting_for_approval --> cancelling: 用户取消
    cancelling --> cancelled: 上游停止且资源清理完成
    running --> succeeded: 执行正常完成
    running --> failed: 执行失败
    waiting_for_approval --> failed: 恢复或审批失败
    pending --> interrupted: 后端重启时发现未完成
    running --> interrupted: 后端重启时发现未完成
    waiting_for_approval --> interrupted: 后端重启时发现未完成
    cancelling --> interrupted: 后端重启时发现未完成
```

`succeeded`、`failed`、`cancelled` 和 `interrupted` 是当前终态。重试通过新的 Run 或明确的后续恢复操作表达，不把终态直接改回 `running`。

### 3.4 执行与 HITL 时序

```mermaid
sequenceDiagram
    participant Web
    participant API as Workbench API
    participant Run as RunCoordinator
    participant Octop as OctopRuntimeAdapter
    participant A2UI as A2UIStreamProjector

    Web->>API: POST /conversations/{id}/runs（operation_id）
    API->>Run: 创建 pending Run 并执行幂等检查
    Run->>Octop: manager.stream(agent_id, thread_id)
    Octop-->>A2UI: assistant token
    A2UI-->>Run: 文本或已校验 A2UI 消息
    Run-->>Web: SSE（run_id + seq）
    Octop-->>Run: hitl_required
    Run-->>Web: approval.required，Run 等待
    Web->>API: POST /runs/{run_id}/approval
    API->>Run: 提交 decision
    Run->>Octop: manager.resume_hitl(...)
    Octop-->>Run: 后续事件
    Run-->>Web: 同一 Run 的后续 SSE
    Run-->>Web: run.completed / run.failed / run.cancelled
```

SSE 断开不等于 Run 停止；审批与后续事件沿用同一 Run。完整状态恢复和失败分支以第 7 节的不变量为准。

## 4. 上下文与依赖

### 4.1 直接依赖

| 模块/外部系统 | 方向与类型 | 用途 | 接口/契约 | 必需性 |
| --- | --- | --- | --- | --- |
| `web` | 本模块 → 浏览器运行时；运行时 | 工作台交互和 A2UI 渲染 | HTTP、SSE、A2UI v1.0 | 必需 |
| FastAPI | 本模块 → Web 框架；运行时 | HTTP、应用 lifespan 和本地后端装配 | FastAPI/OpenAPI | 必需 |
| octop-harness | backend → runtime；运行时 | Agent 执行、checkpoint、memory、工具与 HITL | `HarnessAgentManager` | 必需 |
| A2UI Python SDK | backend → A2UI；运行时 | prompt、流式解析和协议校验 | A2UI v1.0 | 必需 |
| A2UI React/Web Core | Web → renderer；运行时 | 受信组件渲染与 Surface 状态 | A2UI v1.0 | 必需 |
| 应用 SQLite | backend → 本地存储；运行时 | 应用资源与 Web 读模型 | 版本化迁移 | 必需 |
| `contracts` | 双方 → 公共契约；构建时 | 跨端事件和关联 ID | 当前技术 Envelope；工作台 Schema 待定义 | 必需 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 本地用户 | 通过浏览器使用工作台 | Web 页面 | 无直接代码契约 |
| `ylx CLI` | 后续开发启动、检查和测试编排 | CLI 调用真实工程命令 | 只编排，不复制工作台业务逻辑 |
| 未来桌面壳 | 复用本地后端和 Web 产物 | 后续 ADR | 当前不预设 Tauri IPC |

## 5. 对外接口

以下是 P0 已落地入口；精确字段以生成的 OpenAPI/SSE Schema 为准，本表不代替 Schema。

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| AgentProfile CRUD | HTTP | v1 | backend / Web | [OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json) |
| Conversation CRUD 与快照 | HTTP | v1 | backend / Web | [OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json) |
| 创建 Run | `POST /api/workbench/conversations/{conversation_id}/runs` | v1 | Web / backend | 以 `operation_id` 幂等 |
| Run 事件 | `GET /api/workbench/runs/{run_id}/events?after=<seq>` | envelope v1 | backend / Web | SSE；[RunEvent Schema](../../../packages/contracts/workbench/run-event.schema.json) |
| 取消 Run | `POST /api/workbench/runs/{run_id}/cancel` | v1 | Web / backend | OpenAPI 快照 |
| HITL decision | `POST /api/workbench/runs/{run_id}/approval` | v1 | Web / backend | OpenAPI 快照 |
| A2UI action | `POST /api/workbench/conversations/{conversation_id}/actions` | A2UI v1.0 | Web / backend | A2UI 消息 + 工作台信封 |
| Artifact 读取 | `GET /api/workbench/artifacts/{artifact_id}` | v1 | backend / Web | OpenAPI 快照 |

Run 事件外层至少包含 `version`、`run_id`、`conversation_id`、`operation_id`、`seq`、`type` 和 `payload`。首版事件类型为：

- `run.started`、`run.completed`、`run.failed`、`run.cancelled`、`run.interrupted`。
- `message.delta`、`message.completed`。
- `tool.started`、`tool.completed`、`tool.failed`。
- `approval.required`。
- `a2ui.message`。
- `artifact.available`。

原始 LangGraph state、内部 configurable 和未筛选 runtime chunk 不属于对外接口。

## 6. 数据结构与存储

### 6.1 核心模型

| 逻辑模型 | 权威来源 | 存储位置 | Schema/迁移 | 保留与敏感级别 |
| --- | --- | --- | --- | --- |
| AgentProfile | 工作台 | 应用 SQLite | [初始迁移](../../../apps/web/backend/migrations/versions/0001_initial.py)已落地 | 本地配置；不得包含明文密钥 |
| Conversation | 工作台 | 应用 SQLite | 初始迁移已落地 | 可能包含用户内容 |
| Run | 工作台 | 应用 SQLite | 初始迁移已落地；状态机与 `operation_id` 幂等约束见 §3.3/§7.2 | 状态、错误摘要和关联 ID |
| Web 消息读模型 | 工作台 | 应用 SQLite | 最终文本；token delta 不入库 | 可能包含敏感对话内容 |
| A2UI 消息 | 工作台 | 应用 SQLite | 仅保存已校验消息 | 用于刷新后重建 Surface |
| Artifact 元数据 | 工作台 | 应用 SQLite | 类型、大小、路径和归属待定义 | 文件可能包含敏感内容 |
| checkpoint / graph state | octop-harness | Agent Home 的 runtime SQLite | octop 自有迁移与兼容规则 | 执行恢复；不直接作为 Web 读模型 |
| memory | octop-harness | Agent Home | octop-memory 自有规则 | 长期记忆，按敏感数据处理 |
| session JSONL | octop-harness | Agent Home | octop 自有格式 | 诊断/导出，不作为前端历史事实源 |

关系为：一个 AgentProfile 拥有多个 Conversation 和 Artifact；一个 Conversation 拥有多个 Run；一个 Run 产生有序工作台事件和 A2UI 消息。当前 workspace 是 AgentProfile 的属性，不另设独立 Workspace 实体。

P0 阶段 `AgentProfile.model` 不是独立可配置项：它由后端环境变量 `OPENAI_MODEL_NAME` 提供，`WorkbenchStore.ensure_default()` 在每次启动时用该值覆盖库中记录，因此数据库中的 `model` 只是环境配置的投影。修改模型需要改环境变量并重启；应用内修改与持久化尚未实现。

### 6.2 本地目录原则

开发期数据根目录暂定为 `<repo>/.var/agent/`，正式忽略规则随实现添加。每个 Agent Home 包含人格/记忆 Markdown、artifacts 和 `.octop` runtime 状态。安装期路径及是否提供统一环境变量在发布形态设计时决定。

Provider secret 由后端环境或宿主私有配置提供，不写入 Agent workspace 的 `.env`，不进入普通 API 响应、SSE 或日志。

## 7. 内部结构与状态流转

### 7.1 内部组成

| 组件 | 职责 |
| --- | --- |
| WorkbenchService | AgentProfile、Conversation、Run 与 Artifact 的应用用例 |
| RunCoordinator | 每会话串行约束、后台执行、取消、HITL、事件顺序和启动恢复 |
| WorkbenchStore | 应用 SQLite 访问、读模型和版本化迁移 |
| OctopRuntimeAdapter | manager 生命周期、Agent 装配、执行、历史、取消和 octop 事件归一化 |
| A2UIStreamProjector | assistant 文本与 A2UI 的流式分离、Catalog 校验和错误降级 |
| React renderer | Conversation/Run 视图、HITL、A2UI Surface 和 Artifact 展示 |

### 7.2 执行不变量

- 一个 FastAPI 进程只拥有一个 manager，并在应用关闭时释放。
- 一个 Conversation 同时最多一个活动 Run；不同 Conversation 可以并行。
- 创建 Run 使用 `operation_id` 幂等，网络重试不得重复执行同一用户操作。
- 浏览器断开不自动取消 Run；SSE 是订阅通道，不是执行本体。
- `cancel` 先进入 `cancelling`，等待上游停止后进入 `cancelled`。
- HITL resume 延续原 Run 和事件序号。
- Agent 配置变更只在相关 Agent 空闲时重建。
- 后端启动时将历史非终态 Run 标记为 `interrupted`，不自动续跑。

## 8. 失败与安全边界

- 本地后端默认仅绑定 loopback，并限制可信 Web Origin；无登录体系不等于可以监听公开网络。
- backend 必须显式设置文件工具 `root_dir`，不能依赖可访问整机的默认配置。
- 内置文件工具默认拒绝 `/.octop/**` 与敏感环境文件；runtime 自身的私有读写不经过该工具通道。
- 首个切片使用隔离 workspace 和文件工具。shell 与用户指定项目目录在后续切片单独评估权限和沙箱。
- Provider key、MCP secret 和配置中的敏感 header 不进入 Web、A2UI 或日志。
- A2UI renderer 只接受受信 Catalog，非法消息返回可见错误并降级为文本，不执行任意 HTML/JavaScript。
- 工具错误和模型错误进入 Run 失败语义；不向浏览器泄露 provider secret、内部堆栈或完整 graph state。
- 当前无多用户授权模型，不能将本地 HTTP 接口暴露给不受信网络或其他用户。

## 9. 可观测性与配置

- 创建 Run 时接受并验证 `operation_id`，同一用户操作的重试保持不变；HTTP 请求使用独立 `request_id`。
- backend 将 `operation_id`、`request_id`、`trace_id` 与 `run_id`、`conversation_id` 关联，日志不记录 secret 或完整敏感 payload。
- octop 使用宿主日志配置，不为同一进程另建相互冲突的文件日志所有者。
- 指标、链路追踪和告警选型仍未决定，不由本模块提前承诺。
- 语言与依赖基线见[工具链版本治理](../../architecture/toolchain-versioning.md)；A2UI 包版本与协议版本分别管理。
- ACP 不启用，云端配置、用户体系和桌面安装路径均不在当前配置范围内。

## 10. 验证与操作

工作台已实现并通过 fake runtime 功能验收。启动、配置和恢复见[Agent 工作台使用手册](../../runbooks/agent-workbench.md)。

首个垂直切片的验收范围：

1. 创建默认 AgentProfile 和 Conversation，发送消息并接收流式文本。
2. 渲染一个 A2UI 表格，非法 A2UI 有可见降级。
3. 刷新后恢复消息和 Surface；SSE 断线后可续订或通过快照恢复。
4. 支持取消与一次 HITL，事件顺序和 Run 状态正确。
5. 后端重启后历史可读，非终态 Run 为 `interrupted`。
6. 验证每会话串行、跨会话并行及 `operation_id` 重试幂等。

测试设计：

- 使用 fake runtime 覆盖 Run 状态机，不依赖真实模型或外部网络。
- 使用 octop 集成测试覆盖 manager 生命周期、事件映射和资源释放。
- 使用 A2UI 官方案例/conformance 数据覆盖 parser、Catalog 和 renderer 的兼容组合。
- 使用 Web 契约测试覆盖 SSE 顺序、重连、快照降级和敏感字段过滤。
- 使用 Python 3.13 与 Node 26 的安装、导入、构建和首个真实模型 smoke 验证版本基线。

已验证：后端 16 项、公共契约 22 项、Web 6 项测试，Ruff、TypeScript、Vite 构建、5 条浏览器功能 E2E 和视觉矩阵。当前未验证：DeepSeek 真实模型执行、Linux CI、其他操作系统行为及旧版本 SQLite 数据升级；`ylx setup` 在 DSH 沙箱内受 pnpm Windows 固定锁目录限制，直接 shell 冻结安装已验证。

## 11. 历史

参见[模块历史](history.md)。功能、接口、数据、状态或依赖变化时，同步更新本总览、相关 ADR 和图。
