# Agent 工作台总览

> 模块 ID：`agent-workbench`
> 代码路径：`app/frontend`（前端 `src/`）、`app/backend`（后端 `src/`）、`app/scripts`
> 状态：开发中；M1“每日可用工作台”前端已实现，真实模型执行与专家管理待完成
> 维护责任：暂未指定
> 最后核对：2026-12-06
> 目标决策：产品根 `app/`，领域模型 Workspace → Conversation → Run；已完成目录迁移，Profile 为过渡内部模型

## 1. 功能与目标

Agent 工作台是 syncore-ylx 当前优先实现的本地产品模块。产品方向是先稳定类似 Codex/DSH 的 Workspace/Conversation/Run 主链路；专家、ACP、用户体系与平台能力后置。当前以单本地用户为前提，不把云端服务或桌面打包作为运行条件。

M1 界面范围包括可拖拽三栏、左侧 Workspace/Conversation 导航、主对话阅读与输入区、右侧运行检查器、Provider 设置弹窗。桌面目标宽度为 1024/1200/1440；移动端仍不在本轮范围。左栏结构如下，只显示已经具备能力的入口：

```text
+ 新建对话
专家                         [后续]
技能 · 专家套件 · MCP        [后续]
资料库                       [后续]
────────────────────────
工作区
▾ MyWorkspace 1
    ● 对话 A
      对话 B
▸ MyWorkspace 2
────────────────────────
⚙ 本地运行信息（只读）
```

v1 实际显示“新建对话 + 工作区分组 + 会话列表 + 设置”。未实现的入口不渲染成灰色死按钮；工作区创建、专家管理和资料库按后续阶段逐步开放。

当前明确缺口（下一批）：

- Provider 配置已接通 GUI，但三种协议的真实模型调用、系统凭据库和异常服务形态尚未完整验收。
- 专家创建/切换/独立 SandboxPolicy 仍待实现；当前每个 Workspace 只有默认专家。
- Skills/MCP 管理与记忆编辑器尚未开始；不在 M1 范围。
- 上下文用量依赖 runtime 返回；不可用时界面明确显示未知，不做 token 估算。

移动端适配不属于本轮范围：Web 左栏以桌面三栏布局为运行前提，不提供移动端或窄窗折叠适配。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 默认专家展示 | 已实现 | 左栏“本地运行信息”展示默认专家名称、模型、Workspace 与 Agent Home；模型仍来自环境变量 |
| 专家配置 | 部分实现 | 后端 `PATCH /api/workbench/profiles/{id}` 支持名称和提示词；前端未接入，专家 CRUD 未开放 |
| Provider 与模型配置 | 部分实现 | 全局 Provider/模型表、凭据只写、模型发现和模型目录已实现；上游缺少元数据时上下文/输出默认 512K/128K；主对话可直接选模型和思考开关，真实模型调用待验收 |
| 工作区与左栏 | 已实现 | Workspace 创建/切换/重命名/删除、真实搜索、空态、长标题和折叠持久化已接入；当前/唯一/活动 Run 保护由后端与界面共同提示 |
| 会话级模型/思考 | 已实现 | 输入区选择器通过 `PATCH /conversations/{id}/model` 保存到当前会话；切换会话不串模型，活动 Run 返回 409；空值回退默认专家 |
| 上下文用量 | 已实现 | 读取 `GET /conversations/{id}/context-usage`，显示 used/max、输入/输出/推理 token 与 source；unknown 显示未知，不伪造 |
| 三栏布局 | 已实现 | 左/右栏拖拽、方向键调整、双击复位、一键收起/展开和 localStorage 持久化；中心阅读区保留最小宽度 |
| 弹窗与设置层 | 已实现 | Dialog 与 Provider 设置挂载到 body portal，具备焦点陷阱、滚动锁、Escape 和焦点恢复 |
| 对话阅读 | 已实现 | 用户右对齐、助手左对齐；同角色消息分组；时间、复制、Markdown/代码块、reasoning 面板和未知/错误态 |
| 专家管理 | 后续 | 创建、切换、独立目录和沙箱策略在对话主链路稳定后开放 |
| Conversation 与历史 | 已实现 | 创建、列表、快照、行内重命名、删除与空工作区播种已接通；手动标题不被首次 Run 覆盖 |
| Run 执行与流式消息 | 已实现 | 支持有序事件、取消和失败状态 |
| HITL | 部分实现 | fake runtime 已验证审批后延续同一个 Run；真实工具审批、完整参数与 ask-user respond 待完成 |
| A2UI 富内容 | 已实现 | 首个切片验证文本、基础容器和表格 |
| Artifact | 部分实现 | 元数据与下载已接通，fake runtime 已验收；真实 runtime 的产物投影与路径归属待完成 |
| 本地恢复 | 已实现 | 刷新恢复读模型；后端重启后标记未完成 Run |
| 用户体系与云端同步 | 不在当前范围 | 后续独立设计 |
| ACP、AG-UI、A2A | 不在当前范围 | 当前使用自定义 HTTP + SSE |
| Tauri 打包与发布 | 不在当前范围 | 核心能力完成后再评估 |

## 2. 边界

- **负责**：本地 Web 工作台、应用层 Agent/Conversation/Run 模型、Run 协调、Web 事件契约、A2UI 投影、应用读模型和 Artifact 元数据。
- **不负责**：登录与租户、云端同步、多实例调度、外部 Agent 协议互操作、octop 内部 memory/checkpoint 实现、桌面安装包。
- **代码归属**：`app/frontend/src` 承载 React 与 A2UI renderer；`app/backend/src` 承载应用服务、RunCoordinator、应用存储和 `OctopRuntimeAdapter`。后端以扁平应用模块为主，`api/` 是已确定的 HTTP/SSE 入口包，其他子包随真实职责增加。不在公共包提前放置本地应用专属装配。
- **本轮不负责**：移动端适配、窄窗折叠和移动专用交互；Web 运行前提是桌面三栏布局。
- **目标产品根与 runtime**：见[ADR-0016](../../adr/0016-app-product-root.md)。
- **目标领域模型**：见[ADR-0017](../../adr/0017-workspace-conversation-run.md)。
- **数据根与 Agent Home**：见[ADR-0018](../../adr/0018-workspace-runtime-data-layout.md)。
- **Provider 与模型配置**：见[ADR-0019](../../adr/0019-provider-sqlite-secret-reference.md)。
- **富 UI、事件与传输**：见[ADR-0020](../../adr/0020-conditional-a2ui-hybrid-events.md)。
- **桌面复用边界**：见[ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md)。
- **本地观测**：见[ADR-0022](../../adr/0022-local-jsonl-langfuse-otel.md)。
- **app/apps/services/packages 边界**：见[ADR-0023](../../adr/0023-app-services-packages-boundaries.md)。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    User["本地用户"] -->|"浏览器操作"| Web["app/frontend<br/>对话工作台"]
    Web -->|"HTTP 命令 / SSE 事件"| Workbench["app/backend<br/>应用内后端"]
    Workbench -->|"Python adapter"| Octop["octop-harness<br/>单一进程内 manager"]
    Workbench -->|"应用读模型"| AppDB["应用 SQLite<br/>~/.syncore-ylx/workbench.db"]
    Octop -->|"checkpoint / memory / session"| RuntimeStore["Agent Home<br/>~/.syncore-ylx/agents/<profile-id>"]
    Workbench -->|"文件工具 root_dir"| Files["用户 Workspace<br/>本机目录"]
```

阅读起点为本地用户。图中 Profile 路径是当前过渡实现；目标关系以 ADR-0017/0018 为准，迁移未完成前不得把目标写成现状。当前代码已使用 `~/.syncore-ylx`、独立用户 Workspace 与 Agent Home，Web 不直接读取 checkpoint、memory 或 Agent 文件系统。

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
| 未来桌面壳 | 复用本地后端和 Web 产物 | [ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md) | 当前不预设 Tauri IPC |

## 5. 对外接口

以下是已落地入口；精确字段以生成的 OpenAPI/SSE Schema 为准，本表不代替 Schema。

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| Bootstrap | `GET /api/workbench/bootstrap` | v1 | backend / Web | 返回 `workspaces`、`providers`、`current_workspace_id`、`profiles`、`conversations` 与快照 |
| Workspace 管理 | `GET/POST /api/workbench/workspaces`、`PATCH/DELETE /api/workbench/workspaces/{id}`、`POST /{id}/activate` | v1 | backend / Web | 当前 Workspace 按 `last_opened_at` 推导；删除不删除工作区目录 |
| Provider 管理 | `GET/POST /api/workbench/providers`、`PATCH/DELETE /{id}` | v1 | backend / Web | 配置写 `providers.yaml`，密钥只写 `credentials.json` |
| 模型发现 | `POST /api/workbench/providers/discover-models` | v1 | backend / Web | 后端代理，限制 http/https、超时、重定向和响应大小 |
| 专家模型绑定 | `PATCH /api/workbench/profiles/{id}` | v1 | backend / Web | 接受 `provider_id + model`；不把密钥写入 Profile |
| AgentProfile 读取与更新 | `GET /api/workbench/profiles`、`PATCH /api/workbench/profiles/{profile_id}` | v1 | backend / Web | 不提供创建/删除 |
| Conversation 管理与快照 | HTTP | v1 | backend / Web | 创建时可选 `workspace_id`；重命名会把 `title_source` 置为 manual；删除级联应用读模型；会话可覆盖 provider/model/thinking |
| 会话模型选择 | `PATCH /api/workbench/conversations/{id}/model` | v1 | backend / Web | 会话级覆盖默认专家，活动 Run 禁止切换 |
| 上下文用量 | `GET /api/workbench/conversations/{id}/context-usage` | v1 | backend / Web | 来自 octop context usage；不可用时返回 available=false |
| 打开工作区目录 | `POST /api/workbench/workspaces/{id}/reveal` | v1 | backend / Web | 仅本机、仅 Workspace 记录路径，使用系统 opener，不执行 shell |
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
| Workspace | 工作台 | 应用 SQLite | 0002 迁移新增；`root_path` 唯一 | 用户本地目录与对话作用域；不含 runtime 状态 |
| Provider 配置 | 工作台 | Host SQLite `provider_accounts/provider_models` | 0012 迁移；仅保存 `secret_ref`，YAML/JSON 仅导入导出 | 预设、协议、端点与模型元数据；未知能力不伪造 |
| Provider 凭据 | 独立 SecretStore | OS Keychain；显式受限文件回退或开发 Env | 文件回退 `0600`、加锁、原子替换和备份；损坏即失败 | 不进入 API 响应、SQLite、导出或日志 |
| AgentProfile | 工作台 | 应用 SQLite | [初始迁移](../../../app/backend/migrations/versions/0001_initial.py) + 0002 增加 `workspace_id`、`kind`、`agent_home` | 本地配置；不得包含明文密钥 |
| Conversation | 工作台 | 应用 SQLite | 初始迁移；0003 增加 `title_source`，0005 增加 `provider_id/model/thinking` 会话覆盖；Workspace 由 Profile 派生，不单独存 | 可能包含用户内容 |
| Run | 工作台 | 应用 SQLite | 初始迁移已落地；状态机与 `operation_id` 幂等约束见 §3.3/§7.2 | 状态、错误摘要和关联 ID |
| Web 消息读模型 | 工作台 | 应用 SQLite | 最终文本；token delta 不入库 | 可能包含敏感对话内容 |
| A2UI 消息 | 工作台 | 应用 SQLite | 仅保存已校验消息 | 用于刷新后重建 Surface |
| Artifact 元数据 | 工作台 | 应用 SQLite | 类型、大小、路径和归属待定义 | 文件可能包含敏感内容 |
| checkpoint / graph state | octop-harness | Agent Home 的 runtime SQLite | octop 自有迁移与兼容规则 | 执行恢复；不直接作为 Web 读模型 |
| memory | octop-harness | Agent Home | octop-memory 自有规则 | 长期记忆，按敏感数据处理 |
| session JSONL | octop-harness | Agent Home | octop 自有格式 | 诊断/导出，不作为前端历史事实源 |

关系为：一个 Workspace 拥有一个默认专家 AgentProfile；一个专家拥有多个 Conversation 和 Artifact；一个 Conversation 拥有多个 Run；一个 Run 产生有序工作台事件和 A2UI 消息。Conversation 通过 Profile 的 `workspace_id` 派生所属 Workspace；Conversation 可用 `provider_id/model/thinking` 覆盖默认专家，空值回退 Profile。默认专家由启动播种迁移创建，`kind=default` 在每个 Workspace 唯一；迁移见 ADR-0013。

`AgentProfile.model` 是默认值，只在创建默认专家时由环境变量播种，启动不再覆盖数据库已有值；M1 的模型选择保存到 Conversation，避免切换会话时串用模型。Provider/模型配置见 ADR-0014。

### 6.2 本地目录原则

数据根为 `~/.syncore-ylx`，详细布局、权限和迁移见 ADR-0012。默认用户 Workspace 为 `~/syncore-workspace`，由启动播种创建；每个专家的 Agent Home 保存 runtime 状态和 artifacts，默认不写入用户项目目录。

当前代码已使用 `~/.syncore-ylx`，不再向仓库 `.var/agent` 写运行数据；`.var/agent` 仅通过显式迁移脚本处理。Provider secret 由系统凭据库或受保护的回退文件提供，不写入 `providers.yaml`、SQLite、Agent workspace、普通 API 响应、SSE 或日志。

## 7. 内部结构与状态流转

### 7.1 内部组成

| 组件 | 职责 |
| --- | --- |
| WorkspaceService | Workspace 创建、切换、重命名、删除和默认专家播种 |
| ConversationService | Conversation 标题来源与级联删除 |
| ProviderService / CredentialStore | Provider 配置、模型发现、密钥引用与专家绑定校验 |
| WorkbenchStore | Run、事件、消息、A2UI、Artifact 与快照的持久化 |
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
- 默认专家的文件工具根是用户 Workspace；受管专家默认只能访问自己的 Agent Home/受管 Workspace。
- 沙箱权限由独立 `SandboxPolicy` 表达，默认 `workspace_only`；追加目录或 host 级权限属于后续能力，不能靠修改 Workspace 字符串绕过。
- Provider key、MCP secret 和配置中的敏感 header 不进入 Web、A2UI 或日志。
- 自定义 Provider 的模型发现必须由后端发起，限制协议、重定向、超时和响应大小，并脱敏错误。
- OpenAI 兼容协议在 Base URL 路径为空时自动补 `/v1`；已有路径、Anthropic 协议和自定义网关路径不猜测；模型列表返回 HTML 时提示检查 API 根路径。上游不返回 token 元数据时默认上下文 512K、最大输出 128K，并允许手工修正。
- A2UI renderer 只接受受信 Catalog，非法消息返回可见错误并降级为文本，不执行任意 HTML/JavaScript。
- 工具错误和模型错误进入 Run 失败语义；不向浏览器泄露 provider secret、内部堆栈或完整 graph state。
- 当前无多用户授权模型，不能将本地 HTTP 接口暴露给不受信网络或其他用户。

## 9. 可观测性与配置

- 创建 Run 时接受并验证 `operation_id`，同一用户操作的重试保持不变；HTTP 请求使用独立 `request_id`。
- backend 将 `operation_id`、`request_id`、`trace_id` 与 `run_id`、`conversation_id` 关联，日志不记录 secret 或完整敏感 payload。
- backend 在数据根 `logs/workbench.jsonl` 写结构化 JSONL（10 MB 轮转、权限 `0600`），字段遵循 `packages/contracts/logging/log-event.schema.json`；HTTP 请求传播 `x-request-id` 与 `x-trace-id`，Run 日志携带 `run_id`、`conversation_id` 和 `operation_id`。
- 上述 `0600`/`0700` 为 POSIX 权限位，在 Linux/macOS 生效；Windows 上由 NTFS ACL 决定，代码仍调用 `os.chmod` 但不承诺该权限位，平台差异在测试中显式标注。
- octop 使用宿主日志配置（`file_logging=False`），不再另建 `~/.octop-harness/logs`，其日志与 backend 共用 JSONL 文件。
- 本地观测为 JSONL + 默认关闭的 Langfuse + 可选 OTel，见 ADR-0022；Langfuse 已复用 Octop callback 实现 Run metadata、flush 和故障隔离，默认零上报，OTel 与指标/告警不提前承诺。
- 语言与依赖基线见[工具链版本治理](../../architecture/toolchain-versioning.md)；A2UI 包版本与协议版本分别管理。
- ACP 不启用，云端配置、用户体系和桌面安装路径均不在当前配置范围内。
- 配置入口包括 Provider 预设、模型发现、手工模型元数据、密钥引用和会话级模型选择；系统凭据库仍待实现，当前使用 `0600` 的凭据回退文件。

## 10. 验证与操作

工作台已实现并通过 fake runtime 功能验收。启动、配置和恢复见[Agent 工作台使用手册](../../runbooks/agent-workbench.md)。

G0 已建立 octop-harness 1.0.14 的本地合成 LangGraph 协议 fixture（31 条记录）与确定性并发回归。G1 已完成 Profile/Workspace Runtime 隔离、请求级模型、局部 Provider 生命周期和 0006 Run 执行快照；模型切换不重建 Agent，thinking 因 Octop 1.0.14 的 ModelConfig 语义而局部重建。环境 OpenAI-compatible 的真实 Octop 流式 smoke 已通过；真实工具/HITL、其他协议和删除恢复仍未验收。Provider 全局 reset、SSE 终态重放和慢订阅者回归已转为普通通过；Workspace 删除仍为 G3b strict xfail。G3a 已实现事件单事务、run.reset、heartbeat、Approval 0007 持久化与一次性领取。G2a 已用真实 Octop + 本地 mock Provider 验收工具安全、approve/reject/respond、审批过期与参数/配置绑定；0008/0009 保存脱敏动作快照并清理历史潜在原值。G2b 已验收真实 tool/usage 投影、Workspace Artifact hash/下载和 Workspace 条件化 A2UI；0010 保持旧 Run/Artifact 兼容。前端设置、reset/HITL 接入和真实外部工具调用不在该结论内。F3a 已完成按 Conversation 的状态隔离、迟到快照/SSE 防护和 A2UI 错误隔离；完整 Playwright 17 项通过、1 项跳过。G3b 已完成条件状态机、有界取消和 Conversation/Workspace checkpoint 删除；0011 记录保留 Agent Home，全部 G0 strict xfail 已消除。后端本地 API 已启用 loopback/Host/Origin/token、请求大小、速率与超时防护。前端 F3b/F4/F2b 已完成 run.reset 原子恢复、A2UI 重建、真实 HITL/respond、授权 Blob Artifact、Workspace A2UI 开关和真实 Run badge；默认 Vite proxy 浏览器全量通过，下一步仅做独立目录迁移。

M1 界面范围包括 body portal 弹窗、可拖拽/收起三栏、会话级模型与思考、上下文用量、对话阅读重做和系统目录打开；HITL、A2UI、取消与主题回归通过。数据根与 Workspace/默认专家已按 ADR-0012/0013 迁移，Provider/模型配置按 ADR-0014 落地。

首个垂直切片的验收范围：

1. 创建默认 AgentProfile 和 Conversation，发送消息并接收流式文本。
2. 渲染一个 A2UI 表格，非法 A2UI 有可见降级。
3. 刷新后恢复消息和 Surface；SSE 断线后可续订或通过快照恢复。
4. 支持取消与一次 HITL，事件顺序和 Run 状态正确。
5. 后端重启后历史可读，非终态 Run 为 `interrupted`。
6. 验证每会话串行、跨会话并行及 `operation_id` 重试幂等。

M1 验收范围：

1. Dialog 与 Provider 设置挂载到 `document.body`，焦点陷阱、滚动锁、Escape 与焦点恢复可用。
2. 三栏支持拖拽、方向键、双击复位、一键收起和 localStorage 持久化；1024/1200/1440 宽度下中心阅读区不小于 480px。
3. 用户消息右对齐、助手左对齐，Markdown/代码块、时间、复制和 reasoning 面板正常；未知上下文用量不伪造。
4. 模型与 thinking 保存到当前 Conversation，切换会话不串模型，活动 Run 切换被拒绝。
5. reveal 成功调用系统 opener；失败保留路径复制和可见后端错误。
6. 首 token 前显示等待状态；SSE 中断显示可恢复错误，并从快照或 `after=seq` 续订，不丢失已收到内容。

测试设计：

- 使用 fake runtime 覆盖 Run 状态机，不依赖真实模型或外部网络。
- 使用 octop 集成测试覆盖 manager 生命周期、事件映射和资源释放。
- 使用 A2UI 官方案例/conformance 数据覆盖 parser、Catalog 和 renderer 的兼容组合。
- 使用 Web 契约测试覆盖 SSE 顺序、重连、快照降级和敏感字段过滤。
- 使用 Python 3.13 与 Node 26 的安装、导入、构建和首个真实模型 smoke 验证版本基线。

已验证：后端 41 项、公共契约 22 项、Web 42 项测试，Ruff、TypeScript、Vite 构建、16 条浏览器 E2E；M1 弹窗/三栏/对话/模型/上下文/reveal 回归与 1024-1440 布局通过。旧 `0001_initial` 数据、真实 `.var/agent` 副本与 0003 降级/升级均可通过。当前已用 moss/openai-responses 完成单轮真实 Smoke；其余协议真实调用、系统凭据库、Linux CI、其他操作系统行为未验证；`ylx setup` 在 DSH 沙箱内受 pnpm Windows 固定锁目录限制，直接 shell 冻结安装已验证。

本轮验收：M1 的弹窗、三栏、会话级模型/思考、上下文用量、对话阅读与 reveal 均可用，且 Workspace/Conversation 管理、Provider 配置、HITL、A2UI、取消和主题不回归；密钥不进入 SQLite、Provider 响应或日志。后续验收：三种 Provider 协议的真实调用；专家级模型子集与 SandboxPolicy 边界；系统凭据库或等价安全存储。

## 11. 历史

参见[模块历史](history.md)。功能、接口、数据、状态或依赖变化时，同步更新本总览、相关 ADR 和图。

实现缺口与后续优先级统一见[项目路线图](../../roadmap.md)；历史验收证据见[模块历史](history.md)。
