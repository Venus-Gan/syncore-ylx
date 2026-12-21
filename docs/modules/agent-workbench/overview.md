# Agent 工作台总览

> 模块 ID：`agent-workbench`
> 代码路径：`app/frontend`（前端 `src/`）、`app/backend`（后端 `src/`）、`app/scripts`
> 状态：可用；M1 本地工作台已通过 Linux/Windows 核心与浏览器验收，真实外部行为和平台能力仍按路线图验收
> 维护责任：暂未指定
> 最后核对：2026-12-16
 > 目标决策：产品根 `app/`；执行组合与记忆边界见 ADR-0028，H2 Expert 命名与身份迁移见 ADR-0030，能力依赖见 ADR-0029，H3 执行与编码证据见[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)，H4 恢复与控制事实见[ADR-0033](../../adr/0033-h4-recovery-control-evidence.md)；模块与阶段 spec 见[本地 Harness 正式 spec](../../specs/local-harness/README.md)；前端设置与供应商稳定设计见[功能 spec](../../specs/agent-workbench/frontend-settings.md)
> 当前实施状态：[项目当前状态](../../status.md)；H2 过程材料与证据：[H2 工作区](../../work/h2/index.md)。本总览只维护稳定设计与模块边界，不重复当前 head、生产 revision 或验证清单。

## 1. 功能与目标

Agent 工作台面向单个本地用户，围绕 Workspace、Conversation 和 Run 提供普通对话与专家双作用域执行能力。运行工作台无需云端服务或桌面安装包。ACP、多用户体系与平台能力后置。

本地 Harness 保留普通 Workspace 对话与专家双作用域：Workspace Conversation 通过 RunComposition 切换执行者或发起受控子调用，Expert 直属 Conversation 以 Expert 为主 Agent。普通无专家对话继续保留，团队编排后置；Workspace 内只有共享长期记忆。

云灵汐界面由全局导航、会话列表、主工作区与可收起检查器组成。工作台、Expert、长期记忆、Workspace 配置、Provider 和外观使用独立路由；壳层重构不改变 Run/Attempt/Snapshot、HITL、所有权或权限语义。

```text
工作区范围：当前工作区 ▾ / 全部工作区
+ 新建对话
搜索会话
[全部][进行中][待确认][待回答][已完成][失败][已取消]
分组：时间 ▾        排序：最近更新 ▾
今天
    ● 会话 A                    10:24
    ● 会话 B                    昨天
────────────────────────
⚙ 本地运行信息（只读）
模型与密钥
```

实际显示“工作区范围下拉 + 新建对话 + 搜索 + 状态 chips + 分组/排序 + 会话列表 + 本地运行信息 + Workspace 运行配置 + 模型与密钥 + 最小 Expert 管理”。未实现的入口（技能、MCP、资料库、团队）不渲染成灰色死按钮；按后续阶段逐步开放。会话行显示状态圆点、标题和时间；Expert 直属会话会标注只读专家名并在当前工作区范围下保留入口，不显示模型名或 token；选择「全部工作区」时自动按工作区分组，Expert 直属会话按专家单独成组，分组切回时间时每行时间前带工作区或专家标签。

当前阶段和验证边界见[项目当前状态](../../status.md)，后续能力见[路线图](../../roadmap.md)与[能力地图](../../architecture/local-harness-capabilities.md)。上游功能不等同于 Host 已实现能力；Skills/MCP、Web/Browser、附件/知识、自动化、Headless 与团队编排按各自阶段实施。上下文用量不可用时显示未知，不做 token 估算。设置页与供应商行为见[前端设置与供应商](../../specs/agent-workbench/frontend-settings.md)。

移动端适配不属于本轮范围：Web 以桌面窗口为运行前提，验收基线为 1024×768、1280×800 与 1440×900，不提供手机导航或手机布局。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 本地运行信息 | 已实现 | 左栏只展示 Workspace 路径与当前模型，不暴露 Agent Home、默认专家或运行目录 |
| 普通 Workspace 运行配置 | 已实现 | 设置页通过 `GET/PATCH /workspaces/{id}/runtime-config` 编辑提示词、Provider/模型、thinking、reasoning 与 `runtime_revision`；default 配置不进入专家列表，旧 `/profiles` 不能修改；活动 Run 阻止 material change，归档 Workspace 拒绝读写 |
| 专家配置 | 可用（最小范围） | `GET/POST /api/workbench/experts`、`GET/PATCH/DELETE /api/workbench/experts/{id}`、archive/unarchive 与 `POST /experts/{id}/conversations`；default WRC 不进入列表；创建落 `source_workspace_id/working_root` 与 `experts/<id>` Home；活动 Run 同时阻止执行配置 material change 与归档，删除要求已归档、confirm、无活动 Run 且无 WorkspaceExpert 引用；名称不唯一，以 ID 标识；next_composition 与参与者关系已由 0022 开放，F06 已把 WorkspaceExpert 接入下一 Attempt 主执行者，F09/0027 冻结请求级组合，F10/0028 冻结完整 prompt 并清理 Expert 直属状态 |
| WorkspaceExpert 生命周期 | 可用（最小范围） | `GET/POST /api/workbench/workspace-experts`、`GET/PATCH /workspace-experts/{id}`、sync/archive/delete；创建与显式同步时一起固定 `expert_revision` 和执行配置，实例覆盖 `config_overrides` 独立保存，应用层将 `null` 视为取消覆盖，保留显式 `false`。覆盖、固定基线或归档状态改变后，在实例锁内等待提交成功再关闭旧 runtime。并发演进见 [H4 §2.1](../../specs/local-harness/h4-run-reliability.md#21-事件循环与实例互斥规划)。runtime 为 `workspaces/<id>/runtime/participants/<instance-id>`（0700），不建私有长期 memory；Workspace 活动 Run 或持久活动 Attempt/Invocation 阻止变更；归档后退出活跃列表但历史可读，删除需确认且先关闭对应 runtime、隔离 runtime Home、提交后清理；未清理的受控 quarantine 在应用启动时重试；归档实例不能加入新 Conversation；参与者与 next_composition 由 0022 管理，F06 允许活跃实例担任下一 Attempt 主执行者并使用自身 runtime_home 与 Workspace 共享 memory |
| Provider 与模型配置 | 已实现 | 全局 Provider/模型表、凭据只写、模型发现和模型目录已落地；预设与自定义在同一创建视图选择模板；本地图标、Reasoning 档位、逐字段来源、发现默认值、保存反馈和会话级选档已接入；off/low/high 已通过真实矩阵，其他档位由模型声明与协议映射支持 |
| 工作区与左栏 | 已实现 | Workspace 创建/切换/重命名/归档/恢复、真实搜索、空态、长标题和折叠持久化已接入；新建工作区通过宿主系统目录选择器选定目录后立即创建并按目录名命名，取消不产生记录；工作区范围下拉（当前/全部）、7 个状态 chips（全部/进行中/待确认/待回答/已完成/失败/已取消）、时间/工作区/状态/不分组与最近更新/标题排序；左栏独立“已归档”入口提供恢复与永久删除；最后一个活跃工作区和活动 Run 由后端与界面共同保护 |
| 会话级模型/思考 | 已实现 | 输入区选择器通过 `PATCH /conversations/{id}/model` 保存到当前会话；切换会话不串模型，活动 Run 返回 409；空值回退当前 Workspace 的 runtime config；8 档 Reasoning 选择待运行时 gate |
| 运行轨迹与顶栏状态 | 已实现 | 顶栏只显示当前 Run 状态；LIVE 呼吸底条与终态过程均默认折叠，运行中吸底、终态汇总上移；答复下显示真实用量；历史 trace 通过 `GET /runs/{id}/trace` 读取，新增 `commands`、`change_sets` 和 `report`：命令退出码、修改文件、patch 授权链接及 verified/unverified 限制在现有折叠区展示；F05 的 trace 额外返回 `invocations` 调用事实并渲染最小专家调用树；F06 在过程详情显示历史 Attempt 的 scope/runtime/model 执行者摘要；失败/中断显示 `run.error` 和 Provider 配置入口；reasoning 原文只保留当前页面会话 |
| 上下文用量 | 已实现 | 读取 `GET /conversations/{id}/context-usage`，显示 used/max、输入/输出/推理 token 与 source；unknown 显示未知，不伪造 |
| 桌面工作区布局 | 已实现 | 全局导航、会话列表和主工作区使用固定桌面栅格；检查器可收起/展开并持久化，1024px 桌面窗口无横向溢出；已移除旧左右栏拖拽与宣传式首屏 |
| 检查器四页签 | 已实现 | 运行状态卡常驻，其下为产物 / 文件 / 运行 / 计划四个页签；「文件」只汇总快照产物路径与当前审批涉及的路径，「计划」显示真实参与者摘要、主执行者与可展开选择器 |
| 待处理提醒 | 已实现 | 顶栏铃铛汇总待确认/待回答会话并可一键跳转；只做提醒入口，不做通知中心，不自动弹出 |
| 审批卡接管输入区 | 已实现 | 出现待确认/待回答时审批卡占据输入框位置，不能用 Esc 跳过，也不提供「始终允许」 |
| 专业科技主题 | 已实现 | 冷灰蓝、高信息密度、明确主操作与克制边框；明亮/深色主题共用 `redesign.css` 设计 token，不再使用宣传 hero、玻璃光斑和装饰性 ambient 背景 |
| 弹窗与设置层 | 已实现 | Dialog 只用于确认/输入；Expert、长期记忆、Provider、Workspace 运行配置与外观使用统一 `#/settings/*` 路由和全局导航，不再叠加设置二级导航或全屏设置壳 |
| 对话阅读 | 已实现 | 未选择专家时按普通 Harness 对话呈现：用户轻量短气泡、助手无卡片正文；同角色消息分组；时间、复制、Markdown/代码块、默认折叠 reasoning 面板和未知/错误态 |
| 专家管理 | 已实现 | Expert CRUD/归档、直属多会话、WorkspaceExpert、参与者、请求级 RunComposition、主执行者切换与受控 ask_expert 子调用已落地；团队编排未实现。命名、所有权与迁移边界见 ADR-0028/0030 |
| Conversation 与历史 | 已实现 | 创建、列表、快照、行内重命名、归档/恢复、归档后永久删除与空工作区播种已接通；归档会话隐藏且禁止创建新 Run，恢复后才能继续；手动标题不被首次 Run 覆盖 |
| Run 执行与流式消息 | 已实现 | 支持有序事件、按 Attempt 中断、取消和失败状态；RunCoordinator 保留兼容 facade，准入、执行循环与事件日志/SSE 订阅已分属独立组件；Run/Attempt 两层与 attempt_id 关联已接通；下一 Run 可消费 next_composition 的 WorkspaceExpert 主执行者，切换不改变历史 Snapshot |
| Execution port 与 adapter | 可用（Linux 首发） | `application/runs` 拥有 `ExecutionBackend/ExecutionHandle`；Fake 和 Linux bwrap 共享启动、输出、退出、取消、超时、未知副作用及资源结算契约；生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放，bash/execute 保持禁用 |
| HITL | 已实现 | 真实文件工具审批与 ask-user respond 已验证；`kind=approval`（待确认）与 `kind=question`（待回答）在会话列表与铃铛中分开统计；外部网络/浏览器工具仍按安全策略禁用 |
| A2UI 富内容 | 已实现 | 首个切片验证文本、基础容器和表格 |
| Artifact | 已实现 | 普通文件支持 Workspace 投影、授权下载与路径逃逸防护。受管 Artifact 分两类：execution_spool 按流继承 Conversation owner，关联 Run、Attempt、Execution 与工具调用，并核对已发布流摘要；change_set_patch 关联 Run/Attempt/历史 Snapshot/Execution/tool_call，核对 change_set_metadata、runtime_home 精确映射、patch hash/size。两类均要求 conversation_id，支持完整或 1–65536 字节 offset/limit 分页；change_set_patch 返回 text/x-diff，文件读取/删除使用 dirfd + O_NOFOLLOW、0700/0600 与单链接校验。Conversation/Workspace 永久删除在 DB/Home 清理前按 owner 清理受管文件，失败可重试且无全局 GC。见 [H3-S5](../../work/h3/s5-spool-artifact.md) 与 [H3-S7](../../work/h3/s7-changeset.md) |
| 本地恢复 | 有条件支持 | 刷新恢复读模型，重启仅结算。最新根图审批断点通过[显式恢复](../../contracts/README.md#工作台显式恢复)核验后创建新 Attempt，Shell 和文件写逐项对账 |
| 用户体系与云端同步 | 不在当前范围 | 后续独立设计 |
| ACP、AG-UI、A2A | 不在当前范围 | 当前使用自定义 HTTP + SSE |
| Desktop Shell 与发布 | D0 Linux 开发态已验证 | 复用工作台前端与 Host；打包、Windows/macOS 和生产发布见 `desktop-local`，不在本模块验收范围 |

## 2. 边界

- **负责**：本地 Web 工作台、应用层 Agent/Conversation/Run 模型、Run 协调、Web 事件契约、A2UI 投影、应用读模型和 Artifact 元数据。
- **不负责**：登录与租户、云端同步、多实例调度、外部 Agent 协议互操作、octop 内部 memory/checkpoint 实现、桌面安装包。
- **代码归属**：`app/frontend/src` 承载 React 与 A2UI renderer；`app/backend/src` 按 `domain/`、`application/`、`api/`、`composition/`、`execution/`、`runtime/octop/` 分层。`main.py` 是唯一 composition root；`runtime_adapter.py` 与 `runtime_port.py` 仅作迁移兼容导出。依赖方向与公开入口遵循[模块设计规范](../../architecture/module-design.md)，§4.1 保留模块特有的约束。
- **本轮不负责**：手机布局和移动专用交互；Web 运行前提是桌面窗口与桌面浏览器。
- **目标产品根与 runtime**：见[ADR-0016](../../adr/0016-app-product-root.md)。
- **专家与执行作用域**：见[ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md)。
- **能力依赖与离线边界**：见[ADR-0029](../../adr/0029-local-capability-dependency-resolution.md)。
- **本地模块与沙箱**：见[本地 Harness 架构](../../architecture/local-harness.md)。
- **完整能力与阶段验收**：见[本地 Harness 能力地图](../../architecture/local-harness-capabilities.md)。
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
    Octop -->|"checkpoint / memory / session"| RuntimeStore["运行 Home<br/>workspaces/<id>/runtime 或 experts/<id>"]
    Workbench -->|"文件工具 root_dir"| Files["用户 Workspace<br/>本机目录"]
```

阅读起点为本地用户。当前代码使用 `~/.syncore-ylx`、独立用户 Workspace 与受控运行 Home（`workspaces/<id>/runtime`、`experts/<id>`），Web 不直接读取 checkpoint、memory 或 Agent 文件系统。目标关系仍以 ADR-0028 为准；WorkspaceExpert 实例执行目录为 `workspaces/<id>/runtime/participants/<instance-id>`。专家与 Workspace 只有两类长期记忆，Host SQLite 继续统一保存对话读模型。

### 3.2 内部结构图

```mermaid
flowchart LR
    Main["main.py<br/>composition root"] --> Store["WorkbenchStore"]
    Main --> Providers["ProviderService"]
    Main --> Observability["Observability"]
    Main --> Runtime["OctopRuntime"]
    Routes["HTTP / SSE Routes"] --> Service["WorkbenchService"]
    Service --> Coordinator["RunCoordinator"]
    Service --> Store
    Coordinator --> Port["application/runs/ports.py<br/>RuntimeAdapter"]
    Port -.-> Runtime["OctopRuntime facade"]
    Runtime --> Assembly["ProviderModelAssembly"]
    Runtime --> Factory["AgentFactory"]
    Runtime --> Stream["StreamProjector"]
    Runtime --> Checkpoints["CheckpointStore"]
    Runtime --> Private["OctopPrivateAccess"]
    Factory --> Manager["HarnessAgentManager"]
    Stream --> Projector["事件投影器"]
    Projector --> A2UI["A2UIStreamProjector"]
    Projector --> Events["WorkbenchEvent"]
    A2UI --> Events
```

`main.py` 显式创建并注入 Store、ProviderService、SecretStore、observability 和 runtime。`RunCoordinator` 只依赖 application 拥有的 port；`OctopRuntime` 是兼容 facade，内部职责由 `runtime/octop/` 承担。Routes 和 Web 只使用工作台模型与事件。

### 3.3 Run 状态机

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: 接受执行
    pending --> failed: 启动执行失败
    running --> waiting_for_approval: 收到 HITL 请求
    waiting_for_approval --> running: 本次 Attempt 审批通过或已答复
    interrupted --> waiting_for_approval: 显式 Resume 核验通过并签发新 Attempt 审批
    pending --> cancelling: 中断或取消
    running --> cancelling: 中断或取消
    waiting_for_approval --> cancelling: 中断或取消并注销审批
    cancelling --> cancelled: 上游停止且资源清理完成
    running --> succeeded: 执行正常完成
    running --> failed: 执行失败
    waiting_for_approval --> failed: 恢复或审批失败
    pending --> interrupted: 后端重启时发现未完成
    running --> interrupted: 后端重启时发现未完成
    waiting_for_approval --> interrupted: 后端重启时发现未完成
    cancelling --> interrupted: 用户中断、结果未知或后端重启
```

`succeeded`、`failed`、`cancelled` 和 `interrupted` 是当前终态。图中展示 Run 汇总状态。Retry 用原输入创建新 Attempt，显式 Resume 指向最新已中断的父 Attempt，两者都保留旧终态与原快照。状态集合、默认状态与合法迁移的唯一事实源是 `domain/execution.py`；`WorkbenchStore` 只执行条件迁移，`store` 的常量导出仅作迁移兼容。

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
    Note over Run: 文件受理与审批同事务写入 accepted
    Run-->>Web: approval.required，Run 等待
    Web->>API: POST /runs/{run_id}/approval
    API->>Run: 提交 decision
    Note over Run: 领取审批，文件动作仍为 accepted
    Run->>Octop: manager.resume_hitl(...)
    Octop->>Run: 每个文件 handler 调用前复核身份和参数摘要
    Note over Run: 同事务提交 started 和 tool.started
    Run-->>Octop: 提交成功才允许执行该项
    Octop-->>Run: 后续事件
    Note over Run: 工具结果和文件账本同事务提交
    Run-->>Web: 同一 Run 的后续 SSE
    Run-->>Web: run.completed / run.failed / run.cancelled
```

SSE 断开不等于 Run 停止；审批与后续事件沿用同一 Run。完整状态恢复和失败分支以第 7 节的不变量为准。

### 3.5 Shell 和文件写放行与结果证据

```mermaid
stateDiagram-v2
    [*] --> accepted: 受理意图
    accepted --> started: 提交放行
    started --> completed: 零退出码或文件工具成功
    started --> failed: 非零退出码或文件工具失败
    started --> unknown: 证据缺失或不可信
    note right of unknown
        人工对账只追加 settlement
        保留原状态与未知原因
    end note
```

Shell 和文件工具复用同一账本。`write_file`、`edit_file`、`delete` 在创建待审批记录时逐项受理。审批领取只恢复本次中断。Octop [文件中间件](../../../app/backend/src/runtime/octop/file_release.py)在每个 handler 前经 Journal 复核主线程、Attempt、审批和参数摘要，放行记录与 `tool.started` 一起提交，失败则整笔回滚并阻止执行。参数投影和结果投影都不补发文件启动事件。拒绝、过期或中断时，未放行的意图保留 `accepted`。只有 `unknown` 可按[逐项对账契约](../../contracts/README.md#shell-逐项对账)追加人工结论。

```mermaid
sequenceDiagram
    participant Host as HostShellExecutor
    participant Journal as EventJournal
    participant DB as Host SQLite
    participant Backend as ExecutionBackend
    Host->>Journal: 请求放行
    Journal->>DB: 复核身份和授权，按需消费，登记 started 和 tool.started
    DB-->>Journal: 同一短事务提交
    Journal-->>Host: 发布启动事件后返回
    Host->>Backend: start
    Backend-->>Host: 进程事件与结果
    Host->>Journal: 提交核验后的退出证据
    Journal->>DB: 同一事务写入 execution.exited 和账本结果
    Host->>Journal: 发布工具终态与脱敏摘录
```

从 Host 请求放行开始读，当前 Shell 在放行事务提交后调用后端，已保存的退出结果不依赖后续工具事件。未取得进程启动证据时，失败事件与账本结果共同提交，字段见[工作台执行事件](../../contracts/README.md#工作台执行事件)。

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
| `persistence/repositories` | WorkbenchStore → 内部持久化；进程内 | 按 Workspace/Conversation/Run/Approval/Event/Artifact 聚合承载查询与写入 | 调用方持有的 SQLAlchemy Session；repository 不自行提交 | 必需 |
| `contracts` | 双方 → 公共契约；构建时 | 跨端事件和关联 ID | OpenAPI、RunEvent 与日志 Envelope | 必需 |

模块特有约束：`api/routes/` 只经 `api.dependencies` 调用应用用例，不访问 records、持久化 Session 或 runtime 私有装配；`application/` 不导入具体 adapter、FastAPI/Starlette 或 API schemas；`composition/` 是唯一外层 facade，`main.py` 是唯一 composition root。`RunCoordinator` 只依赖 application/runs 拥有的 `RuntimeAdapter` port，`execution/` 不反查 Conversation 或 Host records。RunAdmission、ExecutionLoop 与 EventJournal 分别拥有窄 Protocol 的持久化 seam，WorkbenchStore 以结构化实现注入。

内部边界由 `app/backend/architecture-policy.yaml`、`architecture-baseline.yaml` 和 `scripts/check_internal_architecture.py` 检查；CI 按 PR base / push before 拒绝基线扩张。Octop 1.0.14 的 `_file_capture`/`_workspace` 私有访问只允许出现在 `runtime/octop/private_access.py`，升级重证范围不扩散。

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 本地用户 | 通过浏览器使用工作台 | Web 页面 | 无直接代码契约 |
| `ylx CLI` | 后续开发启动、检查和测试编排 | CLI 调用真实工程命令 | 只编排，不复制工作台业务逻辑 |
| `desktop-local` | 复用本地后端和 Web 产物 | [ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md)、[desktop-local 总览](../desktop-local/overview.md) | D0 复用 HTTP/SSE，不预设 Tauri IPC |

### 会话控制输入状态

```mermaid
stateDiagram-v2
    [*] --> queued: 显式 Queue
    [*] --> unavailable: Steer 无安全点
    queued --> queued: 取消、中断、失败、unknown 或写入回滚
    queued --> consumed: 指定 Attempt 成功且队首事务提交
    queued --> consumed: 用户确认空闲会话中已对账的队首
    consumed --> [*]
    unavailable --> [*]
```

成功终态写入和自动领取共用 RunAdmission 的会话锁，领取时按会话、执行身份的顺序加锁。Host 在同一领取事务内复核队首、创建 Run 和首个 Attempt、写入消息和初始事件、绑定回执，并将下一条的领取条件转给新 Attempt。写 worker 返回不可变快照。ExecutionLoop 释放会话锁后发布 `run.completed`，随后启动已绑定的 Run。领取失败保留父 Run 的成功终态。

重启、Retry 和无关 Run 的成功均不触发保留输入。用户可显式确认指定队首，事务复核空闲会话、队首身份和前置 Attempt 的副作用对账状态。人工确认只授权该条，原始目标与消费结果用于幂等重放。Run、Queue、Steer、Interrupt、Cancel 和 Retry 在同一会话内校验操作 ID 冲突。控制回执按会话顺序持久化，停止回执随终态提交，重试回执与新 Attempt 同事务提交。

## 5. 对外接口

以下是已落地入口；精确字段以生成的 OpenAPI/SSE Schema 为准，本表不代替 Schema。

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| Bootstrap | `GET /api/workbench/bootstrap` | v1 | backend / Web | 返回 `workspaces`、`providers`、`current_workspace_id`、`experts`、`conversations` 与快照；快照以 `owner` 明确 Workspace/Expert 所有权 |
| Workspace 管理 | `GET/POST /api/workbench/workspaces`、`PATCH/DELETE /api/workbench/workspaces/{id}`、`POST /{id}/activate`、`POST /{id}/archive\|unarchive` | v1 | backend / Web | 当前 Workspace 按 `last_opened_at` 推导；默认列表只返回活跃项；DELETE 仅允许已归档工作区，且不删除工作区目录 |
| Workspace runtime config | `GET/PATCH /api/workbench/workspaces/{workspace_id}/runtime-config` | v1 | backend / Web | 读写普通 Workspace 的提示词、Provider/模型、thinking/reasoning 与 `runtime_revision`；PATCH 可带 `expected_revision`；活动 Run 阻止 material change，归档 Workspace 返回 `workspace_archived` |
| 归档视图 | `GET /api/workbench/archive` | v1 | backend / Web | 返回已归档工作区，以及活跃工作区内已归档的会话；归档工作区下的会话不重复列出 |
| 工作区目录选择 | `POST /api/workbench/workspaces/pick` | v1 | backend / Web | 仅回环；打开宿主系统目录选择器，确认后按目录名创建工作区，取消返回 204 |
| Provider 管理 | `GET/POST /api/workbench/providers`、`PATCH/DELETE /{id}` | v1 | backend / Web | 权威配置写 Host SQLite，密钥由独立 SecretStore 管理；YAML/JSON 仅用于导入导出；活动 Run 或 Expert/WRC 当前绑定阻止删除；会话级覆盖可解绑，历史 Run 快照保留 |
| 模型发现 | `POST /api/workbench/providers/discover-models` | v1 | backend / Web | 后端代理，限制 http/https、超时、重定向和响应大小；固定直连，不继承宿主代理环境 |
| Expert 管理与直属会话 | `GET/POST /api/workbench/experts`、`GET/PATCH /api/workbench/experts/{expert_id}`、`POST /{id}/archive`、`POST /{id}/unarchive`、`POST /{id}/conversations` | v1 | backend / Web | 只返回用户 Expert，不含 default WRC；创建从来源 Workspace 派生 working root 并建立私有 Home；名称/描述不改变 revision，执行配置变化递增；活动 Run 只阻止 material change；归档阻止新直属会话与新 Run，历史会话与快照只读保留；名称不唯一，以 ID 标识 |
| 旧 Profile API | ~~`/api/workbench/profiles`~~ | 已删除 | — | 07 起所有方法返回 404，不保留兼容别名；OpenAPI 与生成 TypeScript 不含该路径 |
| Conversation 管理与快照 | HTTP | v1 | backend / Web | DTO 用 `workspace_id` 与 `expert_owner_id` 恰好一个非空表达所有权，不再返回 `profile_id`；创建时可选 `workspace_id`；重命名会把 `title_source` 置为 manual；`POST /{id}/archive\|unarchive` 管理归档；DELETE 仅允许已归档会话并级联应用读模型；归档会话禁止创建 Run；会话可覆盖 provider/model/thinking；`pending_approval_kind` 用于区分待确认/待回答 |
| 持久 Queue 与 Steer 回执 | `GET/POST /api/workbench/conversations/{conversation_id}/inputs` | v1 | Host / 工作台 HTTP 客户端 | [会话控制输入](../../contracts/README.md#会话控制输入)，按会话顺序读取或幂等提交，`GET inputs/capabilities` 预读投递能力，`POST inputs/{input_id}/confirm` 确认保留队首 |
| 会话模型选择 | `PATCH /api/workbench/conversations/{id}/model` | v1 | backend / Web | 会话级覆盖当前 Workspace runtime config，活动 Run 禁止切换 |
| 上下文用量 | `GET /api/workbench/conversations/{id}/context-usage` | v1 | backend / Web | 来自 octop context usage；不可用时返回 available=false |
| 打开工作区目录 | `POST /api/workbench/workspaces/{id}/reveal` | v1 | backend / Web | 仅本机、仅 Workspace 记录路径，使用系统 opener，不执行 shell |
| 创建 Run | `POST /api/workbench/conversations/{conversation_id}/runs` | v1 | Web / backend | 以 `operation_id` 幂等 |
| Run 与预算读取 | `GET /api/workbench/runs/{run_id}`、`GET /api/workbench/runs/{run_id}/trace` | v1 | backend / Web | 返回 Run/Trace 及可选 `budget`；预算跨 Attempt 汇总 limits、settled、reserved 与覆盖缺口，详见[Run 预算读模型](../../contracts/README.md#run-预算读模型) |
| Run 事件 | `GET /api/workbench/runs/{run_id}/events?after=<seq>` | envelope v1 | backend / Web | SSE；[RunEvent Schema](../../../packages/contracts/workbench/run-event.schema.json) |
| Shell 和文件写副作用 | `GET /api/workbench/runs/{run_id}/side-effects`、`POST /api/workbench/runs/{run_id}/side-effects/{effect_id}/settle` | v1 | Host / 本地 HTTP 客户端 | [逐项对账契约](../../contracts/README.md#shell-逐项对账)，人工结论只作用于指定记录 |
| 显式恢复 | `POST /api/workbench/runs/{run_id}/resume` | v1 | Host / 本地 HTTP 客户端 | [恢复条件及冲突码](../../contracts/README.md#工作台显式恢复) |
| 中断、取消或重试 Run | `POST /api/workbench/runs/{run_id}/interrupt`、`/cancel`、`/retry` | v1 | Host / 工作台 HTTP 客户端 | [控制目标与结算](../../contracts/README.md#工作台中断与取消) |
| HITL decision | `POST /api/workbench/runs/{run_id}/approval` | v1 | Web / backend | OpenAPI 快照 |
| A2UI action | `POST /api/workbench/conversations/{conversation_id}/actions` | A2UI v1.0 | Web / backend | A2UI 消息 + 工作台信封 |
| Artifact 读取 | `GET /api/workbench/artifacts/{artifact_id}` | v1 | backend / Web | DTO 以 `workspace_id|expert_owner_id` 表达归属，不返回 `profile_id`；普通下载按 Run 持久身份解析；受管输出须传所属会话，见[下载契约](../../contracts/README.md#受管输出下载) |

Run 事件外层至少包含 `version`、`run_id`、`conversation_id`、`operation_id`、`seq`、`type` 和 `payload`。RunEvent v1 事件类型包括：

- `run.started`、`run.completed`、`run.failed`、`run.cancelled`、`run.interrupted`。
- `message.delta`、`message.completed`。
- `tool.started`、`tool.completed`、`tool.failed`。
- `execution.started`、`execution.exited` 记录持久生命周期；`execution.stdout`、`execution.stderr` 只进有界 live buffer。
- `approval.required`。
- `a2ui.message`。
- `artifact.available`。

Host Shell 调用的 stdout 与 stderr 共享模型预览总预算，两流先均分，短流剩余份额可转给另一流，仍受单流上限约束。首尾标记计入预览开销，省略量只计原始字节。持久工具事件另存[脱敏摘录](../../contracts/README.md#工作台执行事件)，实时输出块不落库。RunTrace 展示 patch 的 SHA-256 前 12 位、Attempt 与限制。npm/pnpm 测试脚本的帮助与版本查询不计入测试证据。

原始 LangGraph state、内部 configurable 和未筛选 runtime chunk 不属于对外接口。0021 起每次实际执行都有持久 RunAttempt；SSE 顶层与 payload 携带真实 `attempt_id`，Approval、Artifact、RunEvent 与 AgentInvocation 通过表列关联同一 Attempt。F05 的 `invocation.started/completed/failed/cancelled/timed_out` 事件继续使用父 Run 的 `run_id/attempt_id`，payload 另带 `invocation_id/parent_invocation_id/workspace_expert_id`；子调用不进入消息 delta，也不创建侧栏 Conversation。事件 seq 跨 Attempt 单调递增，新 Attempt 不复用旧序号；Run 状态由 Attempt/HITL 汇总，旧 Run 列只保留兼容投影。

## 6. 数据结构与存储

### 6.1 核心模型

| 逻辑模型 | 权威来源 | 存储位置 | Schema/迁移 | 保留与敏感级别 |
| --- | --- | --- | --- | --- |
| Workspace | 工作台 | 应用 SQLite | 0002 迁移新增，0014 增加 `archived_at`；`root_path` 唯一 | 用户本地目录与对话作用域；归档只改变可见性，永久删除不删除目录 |
| Provider 配置 | 工作台 | Host SQLite `provider_accounts/provider_models` | 0012 迁移；仅保存 `secret_ref`，YAML/JSON 仅导入导出 | 预设、协议、端点与模型元数据；未知能力不伪造 |
| Provider 凭据 | 独立 SecretStore | OS Keychain；显式受限文件回退或开发 Env | 文件回退 `0600`、加锁、原子替换和备份；损坏即失败 | 不进入 API 响应、SQLite、导出或日志 |
| WorkspaceRuntimeConfig | 工作台 | 应用 SQLite `workspace_runtime_configs` | 0016 新增；每个 Workspace 唯一，保留原 `runtime_id` 与 `runtime_revision`；0017 起 default Run/Artifact 的 `runtime_id` 由本表解析配置与 `runtime_home`；04 在复制完成后把 `runtime_home` 切到 `workspaces/<workspace-id>/runtime`；05 起本表是普通 Workspace 唯一可编辑事实源；0018 删除迁移期 legacy 列 | 普通 Workspace 主 Agent 的内部执行配置，不进入 Expert 列表；不存在旧 Profile 反向覆盖路径 |
| Expert | 工作台 | 应用 SQLite `experts` | 0016 新增；只保存用户 Expert，使用新不透明 ID，`agent_home` 指向 `experts/<expert-id>`；0017 把用户 Expert 历史 Run 的 `runtime_id` 改为本表 ID；0018 增加稳定的 `source_workspace_id`、`working_root` 并删除旧映射；0019 增加 kind/source-root 检查、名称索引与归档索引 | 本地专家定义；名称不唯一，以 ID 标识；RuntimeIdentity/Snapshot 只读取本表来源字段，不再依赖迁移映射 |
| WorkspaceExpert | 工作台 | 应用 SQLite `workspace_experts` | 0029 增加 `pinned_config`，保存创建或最近一次显式同步时的 `prompt`、`model`、`provider_id`、`thinking`、`reasoning_level` | 主执行者和 `ask_expert` 共用这份配置，再应用实例覆盖。更新 Expert 不改变已固定的配置；同步只影响目标实例的后续执行，不改写历史 ExecutionSnapshot；缺少基线时拒绝新执行，不回读最新定义。存量处理见[迁移手册 §21](../../runbooks/h2-expert-migration.md#21-0029-固定-workspaceexpert-执行配置) |
| Conversation | 工作台 | 应用 SQLite | 初始迁移；0003 增加 `title_source`，0005 增加 `provider_id/model/thinking` 覆盖，0014 增加 `archived_at`，0015 增加 `reasoning_level`；0016 增加 `workspace_id`、`expert_owner_id`，0017 起两列是所有权事实源；0018 删除 `profile_id` 并增加“恰好一个所有者”检查约束；0019 增加 Expert 直属会话的部分复合索引 | 必须恰好归属一个 Workspace 或一个 Expert；可能包含用户内容；归档不等于删除，永久删除清除消息、Run 与应用读模型 |
| Run | 工作台 | 应用 SQLite | 初始迁移已落地；0015 增加不可变 `reasoning_level` 快照；0021 增加 Attempt 汇总（cancelling 为资源结算宽限期）与两层读取；预算私有账本复用 usage JSON，无新增迁移 | 用户意图、operation_id 幂等、整体状态与兼容字段；新执行事实以 Attempt/Snapshot 为准，公开 usage 不暴露预算调用身份账本 |
| RunAttempt | 工作台 | 应用 SQLite `run_attempts` | 0021 新增；`(run_id, attempt_no)` 唯一、`execution_snapshot_id` 唯一，部分唯一索引保证每个 Run 只有一个活动 Attempt；历史 Run 回填第 1 个 Attempt | 一次实际执行的状态、错误、usage、unknown_side_effects 与时间；中断和取消结算当前 Attempt，显式恢复或重试创建新 Attempt |
| ExecutionSnapshot | 工作台 | 应用 SQLite `execution_snapshots` | 0021 新增；不可变，保存 scope、模型、policy/policy_hash、capabilities、runtime_revision、config_hash、working_root/runtime_home 与 memory namespace；[0031](../../runbooks/0031-toolchain-snapshot.md) 新增 ToolchainGrant JSON 与 manifest hash，旧行为 NULL/空串 | 模型、scope、policy、runtime_revision、config_hash、ToolchainGrant 的唯一执行事实源；`capabilities.run_budget` 固化单次 Attempt 限额与版本，历史 Snapshot 不就地修改 |
| Approval | 工作台 | 应用 SQLite `approvals` | [0035](../../runbooks/0035-resume-checkpoint.md) 增加可空 `checkpoint`，记录位置、版本、中断摘要、事件水位与重签来源 | 不对客户端输出图状态或断点位置 |
| SideEffectRecord | 工作台 | 应用 SQLite `side_effects` | 0034 新增，Run、Attempt 和 tool call 联合唯一，保存动作摘要、冻结配置、scope、Invocation、执行证据引用与对账结论 | [迁移与回退](../../runbooks/0034-shell-side-effects.md)，不回填旧记录，不复制输出正文 |
| QueuedInput | 工作台 | 应用 SQLite `queued_inputs` | [0037](../../runbooks/0037-persistent-queue.md) 保存独立操作、原始目标、顺序、来源及消费绑定。指定 Attempt 正常完成可自动领取，保留项支持对账后显式确认 |
| ShellApproval | 工作台 | 应用 SQLite `shell_approvals` | 0032 新增；[0036](../../runbooks/0036-shell-approval-attempt.md) 改为 run_id/attempt_id/tool_call_id 联合唯一，保存 pending/claimed/consumed 状态、action_hash、脱敏 payload、有效期与领取/消费时间 | 保存精确升级审批的哈希事实和按已定义模式脱敏的 command_display；敏感调用整段 [redacted]，覆盖已定义敏感模式但不声称识别所有格式；模型不得传入秘密；claim 与 spawn 前复核活动 Attempt、冻结 Snapshot、policy 与 ToolchainGrant；Retry 后同调用重新申请，旧 Attempt 授权不可领取 |
| AgentInvocation | 工作台 | 应用 SQLite `agent_invocations` | 0021 新增；关联 run_id/attempt_id/parent_invocation_id/workspace_expert_id/invocation_thread_id，带状态、usage、error 与时间；主调用使用会话线程，`ask_expert` 按原 Attempt 关联父调用 | 主调用的父 ID 为空，子调用有独立线程，不生成侧栏 Conversation。历史缺失关系不回填 |
| MemoryCommit | 工作台 | 应用 SQLite `memory_commits` | 0024 新增；owner 仅 Expert/Workspace；来源 Conversation/Run/Attempt、actor、SHA-256、owner 内 revision、review_status、supersedes/copied_from、撤销/软删除与幂等键 | 显式长期记忆审计；WorkspaceExpert 与 checkpoint 不能成为 owner，也不自动入库 |
| Web 消息读模型 | 工作台 | 应用 SQLite | 最终文本；token delta 不入库 | 可能包含敏感对话内容 |
| A2UI 消息 | 工作台 | 应用 SQLite | 仅保存已校验消息 | 用于刷新后重建 Surface |
| Artifact 元数据 | 工作台 | 应用 SQLite | 0010 增加 `root_kind/content_hash`；0016 增加 `workspace_id`、`expert_owner_id`；0017 重建表并保留旧 `profile_id` 值，但允许新行该列为空，所有权继承所属 Conversation；0018 删除 `profile_id`；0021 增加可空 `attempt_id` 并回填历史；[0030](../../runbooks/0030-execution-spool.md) 新增 `execution_id`、`tool_call_id`、`stream`、`observed_bytes`、`artifact_truncated`，旧行均为 NULL，已有执行产物时拒绝降级；普通下载按 Run 的 WRC/Expert 身份解析 Home | 文件可能包含敏感内容；下载校验路径逃逸与符号链接；文件本体由 04 复制到新 Home |
| checkpoint / graph state | octop-harness | Agent Home 的 runtime SQLite | octop 自有迁移与兼容规则 | 执行恢复；不直接作为 Web 读模型 |
| memory | octop-harness | Agent Home | octop-memory 自有规则 | 长期记忆，按敏感数据处理 |
| session JSONL | octop-harness | Agent Home | octop 自有格式 | 诊断/导出，不作为前端历史事实源 |

当前运行关系遵循以下不变量：

- Conversation 恰好归属一个 Workspace 或 Expert；Run 包含 RunAttempt，Attempt 唯一引用不可变 ExecutionSnapshot。
- default Run 由 WorkspaceRuntimeConfig 解析，Expert Run 使用 `experts.id`，WorkspaceExpert 主执行 Run 使用实例 ID 与 runtime Home。事件、审批和 Artifact 显式关联 Attempt。
- 受控 AgentInvocation 使用实例 runtime Home、独立 invocation thread 与 Workspace 共享 memory，随父 Run 取消或结算，不创建侧栏 Conversation。
- Artifact 继承 Conversation 所有权；Workspace 通过 WorkspaceExpert 关联 Expert，ConversationParticipant 表达参与者，next_composition 选择下一次执行者。
- 专家直属记忆归 Expert，Workspace 内只有共享长期记忆，Host SQLite 不按专家拆库。旧 Profile、`profile_id` 与迁移映射已删除，完整约束见 ADR-0028。

[在线备份](../../../app/backend/src/backup.py)按库使用 SQLite Online Backup，保留 manifest v3 和显式 checkpoint，拒绝 v2。基线核对各 revision 必需表、运行身份和记忆来源链，只统计运行目录。各库有独立快照点。

[离线所有者备份](../../../app/backend/src/owner_backup.py)在调用方停写后按 `(owner_kind, owner_id)` 区分 Workspace、Expert 和 WorkspaceExpert，单独登记 runtime 映射、受管相对位置与文件摘要。备份和执行层共用 [Artifact 路径规则](../../../app/backend/src/artifacts.py)。直属 Expert 的相对产物由所属 Attempt 的快照定位工作根，归档到 Expert 组件。已删除参与实例只据历史快照查找登记文件，缺失文件记录排除原因。恢复只写入全新隔离根，按清单映射取受管文件，保留历史 Snapshot 路径。副本经 Store 统一结算和终态核验后，用 SQLite `application_id` 标记只读。只读连接可查询历史，Store 和迁移连接拒绝打开，执行前须重新绑定 Workspace、策略和 ToolchainGrant。覆盖范围和 DB-only 降级见[备份手册](../../runbooks/database-migrations.md#81-离线所有者备份与隔离恢复)。

迁移链与功能 head 以 `app/backend/src/migration_revisions.py` 为准。0017 及更早的普通启动停在 contract 闸门，空库走显式初始化命令；已处于 0018 的库由普通启动继续升级。0018 不可逆，恢复只能使用迁移前备份；逐 revision 背景与验证见[工作台历史](../../history/agent-workbench/README.md)，操作步骤见[H2 迁移手册](../../runbooks/h2-expert-migration.md)。

H2 运行数据迁移使用受控 `--prepare`、快照/恢复证据和 `--apply`，不由普通 Host 启动隐式执行。复制只允许指定文件与登记 Artifact，使用 SQLite backup、staging 和 hash/完整性校验；目标目录缺少合法 journal 时必须逐文件一致才允许接管，否则失败。0018 通过后才清理旧 Home。白名单、namespace、FTS/checkpoint 校验及人工恢复步骤统一见[H2 迁移手册](../../runbooks/h2-expert-migration.md)。

WorkspaceRuntimeConfig 的模型是普通 Workspace 的默认值，由环境变量在缺失时播种；启动不再创建或覆盖旧 Profile。M1 的模型选择保存到 Conversation，避免切换会话时串用模型。Provider/模型配置见 ADR-0014。

### 6.2 本地目录原则

数据根为 `~/.syncore-ylx`，默认用户 Workspace 为 `~/syncore-workspace`。Expert Home、Workspace runtime 和 WorkspaceExpert 实例目录按所有权隔离，受控创建为 POSIX `0700` 并拒绝 symlink 与路径逃逸；详细布局与迁移见 ADR-0028。运行状态不写入用户项目目录，旧 Profile Home 只在历史备份中可能保留。

当前代码已使用 `~/.syncore-ylx`，不再向仓库 `.var/agent` 写运行数据；`.var/agent` 仅通过显式迁移脚本处理。Provider secret 由系统凭据库或受保护的回退文件提供，不写入 `providers.yaml`、SQLite、Agent workspace、普通 API 响应、SSE 或日志。

## 7. 内部结构与状态流转

### 7.1 内部组成

| 组件 | 职责 |
| --- | --- |
| WorkspaceService | Workspace 创建、切换、重命名、归档、恢复、永久删除和默认 WorkspaceRuntimeConfig 播种 |
| ConversationService | Conversation 标题来源、归档、恢复与级联永久删除 |
| ProviderService / CredentialStore | Provider 配置、模型发现、密钥引用与专家绑定校验 |
| WorkspaceService / ConversationService / ProviderService | 具体资源 adapter；由 composition facade 映射为 application 窄 ports，不进入路由 |
| application/<resource> | 按 Workspace、Provider、Conversation、Run、Expert、Artifact 拆分的查询/命令用例；ports 靠近调用方，views DTO 只表达应用返回 |
| api/routes | 按资源拆分 HTTP 与 SSE 传输；只做路径/请求校验、状态码和响应编码，不访问 records 或 runtime 私有装配 |
| composition/ | 外层 facade：将 WorkbenchStore、WorkspaceService、ConversationService、ProviderService、RunCoordinator、Artifact resolver 适配为 application ports |
| WorkbenchStore | 迁移兼容 facade：公开方法签名、事务边界和返回语义保持稳定，内部委托聚合 repository |
| persistence/repositories | Workspace、Conversation、Run+Event、Attempt+Snapshot+Invocation、Approval、Artifact 的内部持久化、Run 状态投影与快照组成输入；只接收调用方 Session，不自行提交；迁移由既有入口管理 |
| RunCoordinator | 迁移兼容 facade：保留准入、执行、取消、审批和事件接口；只依赖 application/runs 的 RuntimeAdapter port |
| RunAdmission | 按实例身份与所属 Expert 组成的一致锁表获取运行身份临界区（取消安全）、归档/幂等校验、RuntimeRequest 装配与 Run 持久化；只依赖 AdmissionStore Protocol |
| application/runs/ask_expert.py | 受控 WorkspaceExpert 子调用；与 RunAdmission 共用实例锁表做短准入，持久 Invocation 是活动占用事实 |
| WorkspaceExpertCommands | WorkspaceExpert 配置、同步、归档与删除；与主执行和子调用共用实例身份锁，数据库复核活动 Attempt/Invocation |
| ExecutionLoop | 后台任务、runtime 流消费、draft、pending tool、取消/HITL 恢复、终态结算与 Host 关闭；SQLite 写经有界 worker；只依赖 ExecutionLoopStore Protocol，重放规范化由 coordinator 注入 Callable |
| EventJournal | durable event 写入边界、有界 live buffer、SSE 订阅者、QueueFull 断开、heartbeat、run.reset 与终态 replay；按 Run 串行提交后发布；只依赖 JournalStore Protocol |
| execute_tool | 已准入 Host 经 ExecutionBackend 和 EventJournal 记录工具与执行生命周期；输出块只在 live buffer，完整原始字节与流摘要由受管 Artifact 关联 |
| domain/execution.py | RunStatus、ACTIVE/TERMINAL、默认状态与合法迁移；ExecutionSnapshot/ExecutionRequest/ProcessIdentity/ProcessEvent/ProcessResult 执行值对象 |
| domain/run_attempts.py | AttemptStatus、ACTIVE/TERMINAL、合法迁移、Run 重开来源与按 Attempt 汇总 Run 状态；不依赖持久化或 runtime |
| domain/ownership.py | RuntimeScope 的 Workspace/WorkspaceExpert/Expert 稳定身份、受控路径与 memory namespace |
| domain/policy.py | Host 工具安全底线、公共安全快照、SandboxPolicy 收窄与 policy_hash |
| application/runs/execution.py | 调用方拥有的 ExecutionBackend/ExecutionHandle port；不依赖 FastAPI、Octop 或具体 adapter |
| execution/bwrap.py、execution/process.py | 由 bwrap 独占真实启动与活动注册；ProcessRef 固定 Linux 进程身份，复核后终止沙箱进程组并通过 PID 1 回收后代 |
| execution/fake.py | 有界 FakeExecutionBackend，按 scope limits 结算退出、取消、超时、未知、截断与资源释放 |
| security_policy.py | 仅把领域安全底线适配为 Octop SecurityPolicy |
| OctopRuntime facade | 兼容 RuntimeAdapter 的装配入口；ProviderService 与 observability 由 composition root 注入，内部职责委托给 runtime/octop 模块 |
| ProviderModelAssembly | Provider/模型配置、协议映射、Reasoning 解析与不可变 RuntimeRequest 构建 |
| AgentFactory | HarnessAgentManager 生命周期、Agent 配置与重建、按 runtime 隔离的 Agent 注册表 |
| StreamProjector | Octop chunk 到文本/reasoning/tool/usage/HITL/artifact 事件的投影，并保留取消与失败结算 |
| CheckpointStore | 在线与离线 checkpoint 删除、错误归一和 Host 记录保留语义 |
| OctopPrivateAccess | 集中封装 Octop 1.0.14 私有文件捕获属性访问 |
| Composition root（`main.py`） | 显式创建 Store、SecretStore、ProviderService、observability 与 runtime 并完成注入；保留 `create_runtime` 作为 runtime 装配工厂 |
| A2UIStreamProjector | assistant 文本与 A2UI 的流式分离、Catalog 校验和错误降级 |
| React renderer | Conversation/Run 视图、HITL、A2UI Surface 和 Artifact 展示 |
| GlobalNav / GlobalTopbar / Sidebar / ComposerDock / InspectorPanel / ConversationComposition / PendingBell | 全局导航、顶栏、会话侧栏、输入区 dock（含审批卡接管）、检查器四页签与待处理提醒；`App.tsx` 只保留状态与装配 |

### 7.2 执行不变量

- 一个 FastAPI 进程只拥有一个 manager，并在应用关闭时释放。
- 一个 Conversation 同时最多一个活动 Run；不同 Conversation 可以并行。
- 创建 Run 使用 `operation_id` 幂等，网络重试不得重复执行同一用户操作。
- 浏览器断开不自动取消 Run；SSE 是订阅通道，不是执行本体。
- Interrupt 与 Cancel 以 Run 和 Attempt 为条件进入 `cancelling`，同时撤销待决与已领取审批。重复停止等待同一结算。执行循环固定调度时的 Attempt，[调用上下文](../../../app/backend/src/application/runs/call_scope.py)由主子任务共享。HITL 退出后保留在途登记，继续时旧上下文仍禁止新增调用。自然耗尽时生成器的 `finally` 可能在最后一次 `anext` 内执行。拉取与显式 `aclose` 共用在途登记。停止时等待流退出，宽限期到期后仍等待显式关流。强制中断未完成的拉取时保留未知结果。Octop 在模型和工具入口校验停止信号，Shell 在进程启动前复核。
- 关流、在途调用与进程清理完成后，终态事务复核调用树、持久工具事件和副作用账本。Cancel 结果已知时进入 `cancelled`，Interrupt 进入带原因的 `interrupted`。缺少结果时两者均为 `interrupted` 并标记未知，禁止直接 Resume、Retry 或自动提升队列。
- 停止任务退出时，如果 SQLite 写 worker 满载导致终态未提交，执行循环按 Attempt 保留首次停止意图、调用上下文和清理失败记录。重放只接续结算，不重复取消运行时。终态提交后，同键重放读取持久回执。
- 已知中断仅允许审批水位后紧接当前 Attempt 的一条用户中断回执。符合显式恢复门禁时仍须重新申请审批。
- HITL resume 延续原 Run、原 Attempt、原 ExecutionSnapshot 和事件序号；从终态重试、恢复或替换执行配置必须创建新 Attempt 与新 Snapshot。重启恢复读取持久 tool 事件，未结算调用先置 unknown_side_effects，人工结算后才允许 retry。
- 一个 Run 同时最多一个活动 Attempt；Attempt 终态由自身 Run 状态同步结算，未知副作用显式记录并阻止自动重放。
- H4-P1 起，RunAdmission、AskExpertService、Retry 与 WorkspaceExpert 配置/同步/归档/删除共用实例身份（含所属 Expert）与按 ID 排序的一致锁表；多锁获取中途取消会释放已取得锁，锁集合变化会全放后重取。共享实例身份锁只覆盖短准入与配置临界区，不覆盖模型调用；同实例子调用按原有语义串行等待。持久活动 Attempt/Invocation 是对配置变更和主执行准入可见的占用事实。
- H4-P2 起，异步用例的 SQLite 写事务统一经每应用共享的有界 `SQLiteWriteWorker` 在专用线程内完成 Session 创建、检查、写入、commit/rollback 与关闭（含 Workspace 永久删除的删除/留存记录与 Shell 审批决策）；调用方取消等待已启动事务落定后才释放准入。Expert 更新按名称、提示词和执行配置代次决定是否重配，WorkspaceExpert 更新、同步和归档按事务返回的变更标志决定是否关闭旧 runtime。即使调用方已取消，这些提交后动作也在锁内完成。
- Run 进入 `running` 时按 Run、Attempt 和会话线程建立主 Invocation。Host 直调可在首次受理时建立同一身份。普通 HITL 复用主调用，Retry 创建独立身份。`ask_expert` 在创建子调用的写事务内复核活动 Attempt 和主线程。
- [审批目标](../../contracts/README.md#工作台审批目标)绑定当前中断。恢复载荷 `ClaimedResume` 固定原 Attempt 和中断 ID。旧字符串仅兼容首个 Attempt 等待中的决策转换，不能授权文件写。
- 普通工具异常退出时，终态事务按 Attempt 检查未闭合调用和 `tool_incomplete`。子工具按 Invocation 分开核对。重启时即使父工具已闭合，已中断的子调用或缺结果事件仍阻止 Retry。启动时同时清除终态 Run 残留的待决和已领取 Shell 审批。
- 文件动作优先使用原工具调用 ID。Octop 中断省略 ID 时按工具名和完整参数匹配唯一待执行调用。单项审批可沿用稳定中断 ID，批量审批缺少唯一身份时拒绝。账本只保存工具名、动作哈希和结果摘要。
- 升级审批与 `accepted` 同事务。过期时仅提交 `expired`，不发布启动事件。standing 命令在放行事务内受理。启动恢复将已放行但无可靠结果的调用逐项标为 `unknown`，保留未放行意图和已提交结果。取消时仍有未决调用则中断 Run。对账保留原结果，所有明细和其他未知事实结清前禁止 Retry。
- 首次 Shell 升级审批在共享 worker 内查询既有审批，复核 `action_hash` 或校验冻结上下文并创建审批。写单元成功返回审批 ID 后，Agent 才在事件循环触发中断。等待期间取消会等到事务落定再传播，取消或写入失败均不触发中断。
- Retry 和显式 Resume 在准入前等待独立停止任务、终态对账与事件发布。旧回调复核 Attempt 后才能清理草稿与工具状态。Retry 在准入前等待旧任务退出时，调用方取消会阻止新 Attempt 启动，单独取消旧任务仍允许重试。`ask_expert` 在准入提交、准备请求或消费子流时收到取消，先结算 Invocation 并发布一次 `invocation.cancelled`，再传播取消。重复取消不会打断结算，有未完成工具时保留 `interrupted` 和未知副作用标志。
- EventJournal 按 Run 串行提交与广播，durable 事件只在提交后按 Run.seq 发布，提交到发布的 inflight 过渡不计为 delta_gap；写锁等待期间其他 Run 的心跳与已提交 backlog 仍可读取。
- 执行循环的终态、用量、消息、A2UI、Artifact、Approval 与事件写入携带固定 Attempt 身份；迟到结果须匹配原调用身份，只能为 `unknown` 原行补充结果摘要与证据引用。重复证据不分配序号，冲突结果被拒绝，终态与人工结论不变。重启时开放主子调用进入 `interrupted`，未结束子调用的未知影响归原 Attempt。普通工具缺结果时沿用 Attempt 汇总对账。
- Agent 配置变更只在相关 Agent 空闲时重建。
- 0021 起持久 Attempt 是执行关联事实源；SSE、Approval、Artifact 与 Invocation 必须带真实 `attempt_id`，不能用 `run_id` 冒充。
- 后端启动时将历史非终态 Run 与当前 Attempt 标记为 `interrupted`（`backend_restart`），不自动续跑；恢复必须显式创建新 Attempt。
- `RunAdmission` 持有会话与运行身份锁，复核当前组合、配置与工具链。`WorkbenchStore` 在写事务内复查最新中断、主子调用、事件水位及逐项副作用。只有尚未放行的当前审批或未回答的问题可重新签发。`CheckpointStore` 只读取最新根图的单一 HITL 暂停，绑定实际 thread、namespace、checkpoint ID、图和运行时版本及中断摘要。新批准到达后再次读取，并用新 Attempt 配置和指定断点续图。
- 保持 `exit` durability。缺失或不一致的断点、并行任务、已领取响应、无法安全还原的结果都停止续图。Retry 和 Resume 均不传 Replay 确认。文件与 Shell 放行事务比较跨 Attempt 动作摘要，原调用缺少可比证据时拒绝。恢复分级见[执行模型](../../specs/local-harness/execution-model.md#33-恢复能力等级)。

## 8. 失败与安全边界

- 本地后端默认仅绑定 loopback，并限制可信 Web Origin；无登录体系不等于可以监听公开网络。
- backend 必须显式设置文件工具 `root_dir`，不能依赖可访问整机的默认配置。
- 工具白名单、HITL 工具和敏感路径由 `domain/policy.py` 单源定义；`security_policy.py` 只做 Octop 适配，公共 `security_snapshot` 字段保持既有内容。
- 内置文件工具默认拒绝 `/.octop/**` 与敏感环境文件；runtime 自身的私有读写不经过该工具通道。
- `SandboxPolicy` 值对象只允许从上层权限收窄；相对/父级跳转/越界 root 与 mode、network、env、limits 扩权在领域层拒绝。`policy_hash` 进入 RuntimeRequest.config_hash 与审批 action_hash，只覆盖结构字段与 env allowlist 名称，不包含环境变量值；`ExecutionRequest.env` 必须是 scope.policy.env_allowlist 子集，越界键明确失败；H1 未把 Shell 加入工具白名单。
- H1 只定义执行值对象、application port 与 Fake，不新增 Host ExecutionBackend；Fake 不调用宿主进程 API，输出受 policy `output_bytes` 与内部硬上限约束，取消宽限期后仍未退出才强制回收并显式标记未知副作用。
- H3 已采用宿主路径镜像、standing sandbox 内自主 Shell、精确升级审批、显式 ToolchainGrant、8/16 MiB spool 和分级 ChangeSet；非 Git 执行必须 complete=false。生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放，网络与 danger_full_access 未开放。
- H3-S1 已在 Fake/port 契约中分离 preview 与 spool 预算，提供 head/tail、omitted、spool 统计、终止原因、事件关联 ID 和幂等 close；这只是后续真实 adapter 的契约基线，不代表 bwrap、Artifact 持久化或生产 Shell 已开放。
- H3-S2 已提供 Linux `BwrapExecutionBackend`，复用 S1 port，验证宿主路径镜像、网络/环境/敏感文件隔离、只读 `.git` 和无 Host fallback；gitfile/嵌套 Git 工作树 fail closed。H3-S3 已把显式 ToolchainGrant 接入 bwrap 与 Snapshot；这些切片结论已纳入 H3 最终集成验收。
- H3-S6 阶段 A 只开放模型输入与审批 seam：模型只能提供 command、description、相对 workdir、timeout_ms、sandbox_permissions 与 justification；`shell_approvals` 以一次性状态绑定 command/cwd/scope/snapshot/policy/toolchain/run/attempt/tool_call/TTL，claim 与 spawn 前复核。network/danger 不可升级，`git_write` 需显式策略和逐次审批。
- H3-S6 B1 新增 HostShellExecutor：standing 命令从冻结 Context 构造 ExecutionRequest 并走 execute_tool + BwrapExecutionBackend(require_toolchain=True)；backend 工厂必须匹配冻结 grant hash。approve/reject 仅来自真实人类 UI/HTTP 决策且绑定同一 request/context/action_hash；execute 只消费 claimed 审批。git_write 只把 working_root/.git 纳入单次有效策略，普通 .git 只读，gitfile fail closed。B2 的 Agent shell 工具已经真实编码与生产装配复验；生产 Shell 仅按有效冻结 ToolchainGrant 开放，bash/execute 仍禁用。见 [H3-S6 B1](../../work/h3/s6-b1-host-shell.md)、[B2](../../work/h3/s6-b2-agent-tool.md)。
- [H3-S4](../../work/h3/s4-process-lifecycle.md) 的 `started.identity` 记录启动器的 PID/PGID、启动时钟和 boot ID，不暴露 pidfd。Host 关闭、删除和配置变更共用 backend `close(*, grace_seconds=0.1)`，取消、超时和输出终止共用同一回收路径。缺少 pidfd/procfs 直接拒绝启动；身份失配不使用裸 PID，强杀或未确认回收标记未知副作用，不自动重放。
- `danger_full_access` 只是显式无隔离风险模式，不是更高级沙箱；模型与执行 adapter 都不能从更窄策略自行提升，H1/H3 默认不开放。
- 默认专家的文件工具根是用户 Workspace；受管专家默认只能访问自己的 Agent Home/受管 Workspace。
- 沙箱权限由独立 `SandboxPolicy` 表达，默认 `workspace_only`；追加目录或 host 级权限属于后续能力，不能靠修改 Workspace 字符串绕过。
- Provider key、MCP secret 和配置中的敏感 header 不进入 Web、A2UI 或日志。
- 自定义 Provider 的模型发现必须由后端发起，限制协议、重定向、超时和响应大小，并脱敏错误；发现请求固定直连上游，不继承 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`，避免用户级 SOCKS 配置导致 500。
- 新建工作区的目录选择器只允许回环请求触发，等待用户交互的请求不套用普通 API 的 60 秒超时；取消选择不创建任何 Workspace 或目录。
- OpenAI 兼容协议在 Base URL 路径为空时自动补 `/v1`；已有路径、Anthropic 协议和自定义网关路径不猜测；模型列表返回 HTML 时提示检查 API 根路径。上游不返回 token 元数据时默认上下文 512K、最大输出 128K，并允许手工修正。
- A2UI renderer 只接受受信 Catalog，非法消息返回可见错误并降级为文本，不执行任意 HTML/JavaScript。
- SQLite 写 worker 准入已满时提交返回 HTTP 503 `sqlite_write_worker_busy`，worker 关闭后提交返回 HTTP 503 `sqlite_write_worker_closed`；这是提交被拒绝的明确业务错误语义，不进入无界队列。
- 工具错误和模型错误进入 Run 失败语义；不向浏览器泄露 provider secret、内部堆栈或完整 graph state。
- 当前无多用户授权模型，不能将本地 HTTP 接口暴露给不受信网络或其他用户。

## 9. 可观测性与配置

- 中断与取消复用 Host JSONL。`run.interrupt_requested` 和 `run.cancel_requested` 使用独立操作 ID 并关联原 Run 与 Attempt，终态日志沿用执行请求上下文。审批回答与工具参数不进入停止日志。
- [会话控制输入](../../contracts/README.md#会话控制输入)复用 Host JSONL。POST 关联操作、请求、调用链、会话及目标 Run/Attempt。自动投递的 `queue.consumed` 在父执行上下文中记录新 Run ID，`queue.promotion_failed` 只附异常类型，省略输入正文和 SQL 参数。
- 所有者备份和恢复复用 Host 日志，`owner_backup` 和 `owner_restore` 记录完成或失败，沿用调用方关联标识。失败只记录错误码或异常类型，不输出源路径、清单、凭据或正文。

- 显式 Resume 复用 Host 请求日志关联 Run 与会话，成功后关联新 Attempt。`runtime.checkpoint_unavailable` 只记录 Conversation、Run、Attempt 和异常类型，不记录图内容、断点位置、命令、审批正文或异常原文；普通 HITL 清除上一次命名 checkpoint，不重复执行旧文件动作。
- Host 的 `run.approval_decided` 取已领取审批的 `attempt_id`，沿用审批请求的 `request_id` 和 `trace_id`，不记录回答或文件正文。
- 对账接口复用 Host 请求日志。列表关联 Run 和会话，单项对账按归属补充该行的 Attempt 和 Invocation。优先保留有效请求操作 ID，缺省时沿用 Run 的操作 ID。对账人、备注与正文不进入日志。进程输出仍由受管 Artifact 和既有事件持有。
- Linux bwrap 通过 `syncore.workbench.execution` 写入 Host JSONL：终态关联 operation/run/attempt，`context` 白名单保留 execution/tool call、策略摘要、退出码与未知副作用标志，不记录命令、环境值或输出。
- 创建 Run 时接受并验证 `operation_id`，同一用户操作的重试保持不变；HTTP 请求使用独立 `request_id`。
- backend 将 `operation_id`、`request_id`、`trace_id` 与 `run_id`、`conversation_id` 关联，日志不记录 secret 或完整敏感 payload。
- backend 在数据根 `logs/workbench.jsonl` 写结构化 JSONL（10 MB 轮转、权限 `0600`），字段遵循 `packages/contracts/logging/log-event.schema.json`；HTTP 请求传播 `x-request-id` 与 `x-trace-id`，Run 日志携带 `run_id`、`conversation_id` 和 `operation_id`。
- [日志格式化器](../../../app/backend/src/logging_setup.py)只保留允许的顶层诊断元数据，包括审批决定、配置摘要和异常类型。过滤后为空时省略 `context`。
- 上述 `0600`/`0700` 为 POSIX 权限位，在 Linux 生效；Windows 上由 NTFS ACL 决定，代码仍调用 `os.chmod` 但不承诺该权限位，平台差异在测试中显式标注。
- octop 使用宿主日志配置（`file_logging=False`），不再另建 `~/.octop-harness/logs`，其日志与 backend 共用 JSONL 文件。
- 本地观测为 JSONL + 默认关闭的 Langfuse + 可选 OTel，见 ADR-0022；Langfuse 已复用 Octop callback 实现 Run metadata、flush 和故障隔离，默认零上报，OTel 与指标/告警不提前承诺。
- 语言与依赖基线见[工具链版本治理](../../architecture/toolchain-versioning.md)；A2UI 包版本与协议版本分别管理。
- ACP 不启用；云端配置、用户体系和生产桌面安装不属于当前配置范围。
- 配置入口包括 Provider 预设、模型发现、手工模型元数据、密钥引用和会话级模型选择；Linux Secret Service 与 Windows 原生钥匙串已验收，测试和显式回退场景使用权限受限的文件 SecretStore。

## 10. 验证与操作

验证按影响面分层，不以文档存在或空接口判定能力：

- Fake runtime 覆盖 Run 状态机、取消、HITL 与恢复，不依赖真实模型或外部网络。
- Octop 集成测试覆盖 manager 生命周期、事件映射、资源释放与 checkpoint。
- 契约测试覆盖 SSE 顺序、重连、快照降级、敏感字段过滤和 A2UI Catalog。
- repository 集成测试固定事务归属、事件序号、审批一次性领取、消息归档与 Artifact 元数据。
- 浏览器验收覆盖 Workspace/Conversation/Run 主链路、专家双作用域、恢复与响应式关键路径。
