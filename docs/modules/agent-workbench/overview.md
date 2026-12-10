# Agent 工作台总览

> 模块 ID：`agent-workbench`
> 代码路径：`app/frontend`（前端 `src/`）、`app/backend`（后端 `src/`）、`app/scripts`
> 状态：可用；M1 本地工作台已通过 Linux/Windows 核心与浏览器验收，真实外部行为和平台能力仍按路线图验收
> 维护责任：暂未指定
> 最后核对：2026-12-10
> 目标决策：产品根 `app/`；执行组合与记忆边界见 ADR-0028，H2 Expert 命名与身份迁移见 ADR-0030，能力依赖见 ADR-0029；模块与阶段 spec 见[本地 Harness 正式 spec](../../specs/local-harness/README.md)；H2 已实现 0016 expand、0017 历史 Run 身份重写、04 运行数据复制、05 普通 Workspace runtime-config 写路径切换、06 迁移后备份白名单、07 Expert API/DTO 硬切、08 Profile→Expert 命名收敛、09 受控出口，以及 0019 Expert CRUD/专家直属多 Conversation、0020 WorkspaceExpert 生命周期、0021 RunAttempt/ExecutionSnapshot/AgentInvocation 基础与执行关联、0022 ConversationParticipant 与 next_composition 草稿、F05 受控 ask_expert 子调用、0024 MemoryCommit 长期记忆写入/审查/撤销、0025 参与者/记忆分支合并；受控 0015 数据集 + 真实 Provider 的 Host/浏览器 E4 已通过，真实生产根已于 2026-12-10 从 0018 升级到 0028；内部运行、HTTP DTO 与 Artifact 均按 Workspace/Expert 所有权解析，`/profiles` 已删除；参与者与 next_composition 已由 0022 实现，WorkspaceExpert、Run 两层事实、ask_expert 调用树、WorkspaceExpert 直接主执行者切换、请求级 RunComposition 与长期记忆闭环已可用；F08 已完成前端最终整合与 11 条隔离数据根 Playwright 验收，覆盖组合冻结、多 Workspace 真实 checkpoint、config sync、删除清理、活动 Run 409、MemoryCommit owner 隔离与 390px/记忆深链；H2 功能层完成；团队编排不属于 H2；真实外部 Provider 已于 2026-12-10 在当前 0028 上补跑通过（隔离数据根，Workspace/Expert 真实 Run、HITL、Artifact、checkpoint 与 Snapshot prompt/hash 均通过），Windows/macOS 仍未验证

## 1. 功能与目标

Agent 工作台是 syncore-ylx 当前优先实现的本地产品模块。产品方向是先稳定类似 Codex/DSH 的 Workspace/Conversation/Run 主链路；专家、ACP、用户体系与平台能力后置。当前以单本地用户为前提，不把云端服务或桌面打包作为运行条件。

本地 Harness 同时保留普通 Workspace 对话与专家双作用域：专家直属 Conversation 以 Expert 为主 Agent；Workspace Conversation 可通过 RunComposition 在普通主 Agent、单专家与团队之间按轮次切换，也可在 Run 内发起受控子调用。Workspace 内只有共享长期记忆，WorkspaceExpert 不拥有私有长期记忆。普通无专家对话继续保留，专家团和平台能力后置。M1 已实现的界面范围包括可拖拽三栏、左侧 Workspace/Conversation 导航、主对话阅读与输入区、右侧运行检查器、全屏设置页；H2 已在设置页提供最小 Expert 列表/创建/编辑/归档/恢复、直属多会话入口、当前 Workspace 的专家实例添加/同步/归档入口，以及按 Expert/Workspace 的长期记忆列表/提交/审查/撤销入口，仍不包含完整设计系统页面。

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

当前明确缺口（下一批）：

- Provider 配置已接通 GUI，三种协议已在 Provider/Runtime、HTTP/SSE 和真实浏览器 UI 主链路通过验证，Linux/Windows 系统凭据库已验收；异常服务形态仍未完整覆盖。
- 专家执行组合与记忆目标已由 ADR-0028 确定，H2 命名与身份迁移由 ADR-0030 确定，统一能力依赖由 ADR-0029 确定；Expert CRUD 与直属多 Conversation 已由 0019 实现，WorkspaceExpert 生命周期已由 0020 实现，RunAttempt/ExecutionSnapshot/AgentInvocation 基础已由 0021 实现，ConversationParticipant 与 next_composition 草稿已由 0022 实现，F05 已提供 Workspace 主 Agent 的受控 ask_expert 子调用与最小调用树展示，MemoryCommit 已由 0024 实现并由 0025 与参与者分支合并，F06/0026 已实现 WorkspaceExpert 直接担任下一 Attempt 主执行者，F09/0027 已冻结请求级 RunComposition、Snapshot 参与者投影并发出切换事件，F10/0028 冻结完整 Snapshot prompt、补齐 WorkspaceExpert 活动 Run 更新/归档守卫与 Expert 永久删除；团队编排仍待实施。0016 已增量建立 `experts`、`workspace_runtime_configs` 与 Conversation/Artifact 所有权列；0017 已把 Expert 历史 Run 改到新 ID，并让内部 Run/Artifact 从 WRC/Expert 解析 Home；04 已把旧 checkpoint、memory、Artifact 与必要运行状态复制到 `experts/<expert-id>` 和 `workspaces/<workspace-id>/runtime`，并完成表级 namespace 映射；05 已把普通 Workspace 的提示词、Provider/模型、thinking/reasoning 与 revision 切到 `GET/PATCH /workspaces/{id}/runtime-config`；06 已把备份必需表与 runtime Home 校验切到 WRC/Expert 新结构；07 已上线 `/experts` 列表/读取/更新，删除 `/profiles`（所有方法 404）；08 已完成代码命名收敛；09 已完成受控 contract 与旧 Home 清理；0019 新增 Expert 创建/归档/恢复、直属 Conversation 创建与 0018 后功能迁移启动策略；0020 新增 WorkspaceExpert 实例、受控 runtime/checkpoint、配置覆盖、显式同步、归档与删除；0021 新增 RunAttempt/ExecutionSnapshot/AgentInvocation、历史回填与执行事实关联；0022 新增 ConversationParticipant、Conversation.next_composition 草稿、参与者/组合快照摘要与活动 Run 冲突；F05 复用 0021 的 Invocation 表，不新增迁移；0024 新增 MemoryCommit 表、来源链、审查/撤销/软删除与显式跨作用域复制；0025 以 0022+0024 双父 merge 补跑缺失分支；F06 新增 0026 放宽 `runs.scope_kind` 以固化 WorkspaceExpert 主执行者；F09 新增 0027，为 Run 与 ExecutionSnapshot 增加 `composition_json` 并回填 legacy 组合；F10 新增 0028，为 ExecutionSnapshot 增加 `system_prompt/prompt_hash` 并放宽 Expert 来源约束，当前唯一 head 为 0028。普通启动在 0017 及更早仍停在 contract 闸门；已处于 0018 的库会正常升级到功能 head（当前 0028）。0018 仍只能由显式命令校验 0017 pre-contract 快照、E4 验收、恢复演练及当前稳定旧表与快照的一致性后应用；真实 Host/E4 与真实外部 Provider 证据已于 2026-12-10 在受控副本和隔离数据根分别通过；真实生产数据根上的真实模型 Run 仍未执行，不能据此宣称生产出口完成。
- 09 提供受控删除：`agent_profiles`、`legacy_profile_expert_map`、旧 `agents/<profile-id>` 与迁移期旧列只在显式 contract 命令通过 0017 pre-contract 快照/E4/恢复演练闸门后删除；0017 及更早的普通启动不会应用 0018 或删除，直接 Alembic head 仍被拒绝；已处于 0018 的库可由普通启动继续应用 0019+ 功能迁移（当前 head 0028），不能据此回退 0018。旧库升级后只能依赖迁移前备份恢复，不能降级回旧结构。`/api/workbench/profiles` 已在 07 删除。
- Skills/MCP 管理与完整记忆编辑器尚未开始；设置页已有最小长期记忆提交/审查/撤销入口；完整能力地图已建立，Web Search/Fetch/Browser、附件/Office/本地知识、自动化、Headless 与本地专家团均按 H5–H8 实施，不把上游功能登记为已实现。
- 上下文用量依赖 runtime 返回；不可用时界面明确显示未知，不做 token 估算。
- 设置页、供应商与运行轨迹的待实现规格见 [frontend-settings-provider-spec](frontend-settings-provider-spec.md)；专家团后置，普通 Workspace 对话不强制存在参与者，专家直属与 Workspace 参与是两类 Conversation 所有权。

移动端适配不属于本轮范围：Web 左栏以桌面三栏布局为运行前提，不提供移动端或窄窗折叠适配。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 本地运行信息 | 已实现 | 左栏只展示 Workspace 路径与当前模型，不暴露 Agent Home、默认专家或运行目录 |
| 普通 Workspace 运行配置 | 已实现 | 设置页通过 `GET/PATCH /workspaces/{id}/runtime-config` 编辑提示词、Provider/模型、thinking、reasoning 与 `runtime_revision`；default 配置不进入专家列表，旧 `/profiles` 不能修改；活动 Run 阻止 material change，归档 Workspace 拒绝读写 |
| 专家配置 | 可用（最小范围） | `GET/POST /api/workbench/experts`、`GET/PATCH/DELETE /api/workbench/experts/{id}`、archive/unarchive 与 `POST /experts/{id}/conversations`；default WRC 不进入列表；创建落 `source_workspace_id/working_root` 与 `experts/<id>` Home；活动 Run 同时阻止执行配置 material change 与归档，删除要求已归档、confirm、无活动 Run 且无 WorkspaceExpert 引用；名称不唯一，以 ID 标识；next_composition 与参与者关系已由 0022 开放，F06 已把 WorkspaceExpert 接入下一 Attempt 主执行者，F09/0027 冻结请求级组合，F10/0028 冻结完整 prompt 并清理 Expert 直属状态 |
| WorkspaceExpert 生命周期 | 可用（最小范围） | `GET/POST /api/workbench/workspace-experts`、`GET/PATCH /workspace-experts/{id}`、sync/archive/delete；实例固定 `expert_revision`，typed `config_overrides`，runtime 为 `workspaces/<id>/runtime/participants/<instance-id>`（0700），不建私有长期 memory；Workspace 活动 Run 阻止变更；归档后退出活跃列表但历史可读，删除需确认且先隔离 runtime、提交后清理；归档实例不能加入新 Conversation；参与者与 next_composition 由 0022 管理，F06 允许活跃实例担任下一 Attempt 主执行者并使用自身 runtime_home 与 Workspace 共享 memory |
| Provider 与模型配置 | 已实现 | 全局 Provider/模型表、凭据只写、模型发现和模型目录已落地；预设与自定义在同一创建视图选择模板；本地图标、Reasoning 档位、逐字段来源、发现默认值、保存反馈和会话级选档已接入；off/low/high 已通过真实矩阵，其他档位由模型声明与协议映射支持 |
| 工作区与左栏 | 已实现 | Workspace 创建/切换/重命名/归档/恢复、真实搜索、空态、长标题和折叠持久化已接入；新建工作区通过宿主系统目录选择器选定目录后立即创建并按目录名命名，取消不产生记录；工作区范围下拉（当前/全部）、7 个状态 chips（全部/进行中/待确认/待回答/已完成/失败/已取消）、时间/工作区/状态/不分组与最近更新/标题排序；左栏独立“已归档”入口提供恢复与永久删除；最后一个活跃工作区和活动 Run 由后端与界面共同保护 |
| 会话级模型/思考 | 已实现 | 输入区选择器通过 `PATCH /conversations/{id}/model` 保存到当前会话；切换会话不串模型，活动 Run 返回 409；空值回退当前 Workspace 的 runtime config；8 档 Reasoning 选择待运行时 gate |
| 运行轨迹与顶栏状态 | 已实现 | 顶栏只显示当前 Run 状态；LIVE 呼吸底条与终态过程均默认折叠，运行中吸底、终态汇总上移；答复下显示真实用量；历史 trace 通过 `GET /runs/{id}/trace` 读取；F05 的 trace 额外返回 `invocations` 调用事实并渲染最小专家调用树；F06 在过程详情显示历史 Attempt 的 scope/runtime/model 执行者摘要；失败/中断显示 `run.error` 和 Provider 配置入口；reasoning 原文只保留当前页面会话 |
| 上下文用量 | 已实现 | 读取 `GET /conversations/{id}/context-usage`，显示 used/max、输入/输出/推理 token 与 source；unknown 显示未知，不伪造 |
| 三栏布局 | 已实现 | 左/右栏拖拽、方向键调整、双击复位、一键收起/展开和 localStorage 持久化；中心阅读区保留最小宽度 |
| 检查器四页签 | 已实现 | 运行状态卡常驻，其下为产物 / 文件 / 运行 / 计划四个页签；「文件」只汇总快照产物路径与当前审批涉及的路径，「计划」显示真实参与者摘要、主执行者与可展开选择器 |
| 待处理提醒 | 已实现 | 顶栏铃铛汇总待确认/待回答会话并可一键跳转；只做提醒入口，不做通知中心，不自动弹出 |
| 审批卡接管输入区 | 已实现 | 出现待确认/待回答时审批卡占据输入框位置，不能用 Esc 跳过，也不提供「始终允许」 |
| 主题与玻璃分层 | 已实现 | 默认明亮主题（主色 `#4176E6`、近黑主按钮），深色仍可切换；输入框/审批卡/错误提示强玻璃，运行卡/设置行/供应商卡轻玻璃 |
| 弹窗与设置层 | 部分实现 | Dialog 仍用于确认/输入；Provider、Workspace 运行配置与外观已提升为全屏 `#/settings/*` 路由，旧抽屉组件保留兼容测试 |
| 对话阅读 | 已实现 | 未选择专家时按普通 Harness 对话呈现：用户轻量短气泡、助手无卡片正文；同角色消息分组；时间、复制、Markdown/代码块、默认折叠 reasoning 面板和未知/错误态 |
| 专家管理 | Expert CRUD、直属多会话、WorkspaceExpert 生命周期、参与者、请求级 RunComposition 与直接主执行者切换已实现；团队后置 | ADR-0028 已确定专家直属、WorkspaceExpert 与执行组合；ADR-0030 已确定 Expert 命名、新 ID、旧表删除与运行数据迁移；0016 建立新表/所有权列，0017 重写 Expert Run 身份并接通 WRC/Expert 解析，04 建立受控 Home 复制与 memory namespace 映射，05 完成普通 Workspace runtime-config 读写切片，07 完成 Expert API 与 DTO 硬切并删除 `/profiles`，08 完成命名收敛，09 完成受控出口，0019 完成 Expert 创建/编辑/归档/恢复、直属多 Conversation 与功能迁移启动策略，0020 完成 WorkspaceExpert 加入/配置/同步/归档/删除与实例 runtime；0021 完成 RunAttempt/ExecutionSnapshot/AgentInvocation 基础与执行关联；F05 完成 Workspace 主 Agent 的受控 ask_expert 子调用、取消整树结算与最小调用树展示；F06 完成 WorkspaceExpert 直接主执行者切换与 0026，F09 完成请求级 RunComposition 与 0027；F08 完成设置页/检查器最终整合与 11 条 H2 Playwright 验收（auto fixture 统一断言无 `/profiles`/console error），团队仍未实施 |
| Conversation 与历史 | 已实现 | 创建、列表、快照、行内重命名、归档/恢复、归档后永久删除与空工作区播种已接通；归档会话隐藏且禁止创建新 Run，恢复后才能继续；手动标题不被首次 Run 覆盖 |
| Run 执行与流式消息 | 已实现 | 支持有序事件、取消和失败状态；RunCoordinator 保留兼容 facade，准入、执行循环与事件日志/SSE 订阅已分属独立组件；Run/Attempt 两层与 attempt_id 关联已接通；下一 Run 可消费 next_composition 的 WorkspaceExpert 主执行者，切换不改变历史 Snapshot |
| Execution port 与 Fake | 骨架 | `application/runs` 拥有 `ExecutionBackend/ExecutionHandle`；domain 定义 `RuntimeScope/ExecutionSnapshot/ProcessEvent/ProcessResult`；Fake 覆盖启动、stdout/stderr、退出、取消、超时、未知副作用、截断与资源结算；真实 Shell/bwrap 未接入 |
| HITL | 已实现 | 真实文件工具审批与 ask-user respond 已验证；`kind=approval`（待确认）与 `kind=question`（待回答）在会话列表与铃铛中分开统计；外部网络/浏览器工具仍按安全策略禁用 |
| A2UI 富内容 | 已实现 | 首个切片验证文本、基础容器和表格 |
| Artifact | 已实现 | 元数据、真实 runtime Workspace 投影、root_kind/hash、授权下载与路径逃逸防护已验证；外部网络/浏览器工具仍按安全策略禁用 |
| 本地恢复 | 已实现 | 刷新恢复读模型；后端重启后标记未完成 Run |
| 用户体系与云端同步 | 不在当前范围 | 后续独立设计 |
| ACP、AG-UI、A2A | 不在当前范围 | 当前使用自定义 HTTP + SSE |
| Tauri 打包与发布 | 不在当前范围 | 核心能力完成后再评估 |

## 2. 边界

- **负责**：本地 Web 工作台、应用层 Agent/Conversation/Run 模型、Run 协调、Web 事件契约、A2UI 投影、应用读模型和 Artifact 元数据。
- **不负责**：登录与租户、云端同步、多实例调度、外部 Agent 协议互操作、octop 内部 memory/checkpoint 实现、桌面安装包。
- **代码归属**：`app/frontend/src` 承载 React 与 A2UI renderer；`app/backend/src` 承载应用服务、RunCoordinator、应用存储和 `OctopRuntimeAdapter`。后端已按领域、应用与适配分层：`domain/` 承载 Run 状态、安全/沙箱策略与执行作用域，只依赖 domain 自身，不导入 shared/config 或任何 adapter；`application/` 按 Workspace、Provider、Conversation、Run、Expert、Artifact 用例拆分，拥有调用方 ports 与显式 views DTO，不导入 store/persistence/db_models、runtime/provider/approval/artifacts/system_open 具体 adapter 或 FastAPI/API schemas；`api/` 是 HTTP/SSE 入口包，`api/routes/` 按资源拆分并只依赖应用用例集合。`composition/` 是唯一外层 facade，把 Store、ProviderService、Runtime 与 Artifact resolver 适配为 application ports；`main.py` 仍是唯一 composition root。`execution/` 只放 Fake/真实 adapter 实现，`runtime/octop/` 承载 Provider/Model 装配、AgentFactory、Stream 投影、Checkpoint 删除与私有属性 adapter，`runtime_adapter.py` 和 `runtime_port.py` 只作迁移兼容重导出。其他子包随真实职责增加；不在公共包提前放置本地应用专属装配。
- **本轮不负责**：移动端适配、窄窗折叠和移动专用交互；Web 运行前提是桌面三栏布局。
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

`main.py` 是唯一 composition root，显式创建并注入 Store、ProviderService、SecretStore、observability 和 runtime。`RunCoordinator` 只依赖 `application/runs/ports.py`；`OctopRuntime` 是可替换的兼容 facade，只消费注入的 ProviderService 与观测协作者，构造时不再迁移数据库或创建 Store/SecretStore。内部装配、Agent 生命周期、流事件投影和 checkpoint 删除分别由 `runtime/octop/` 的实现模块承担；`runtime_port` 与 `runtime_adapter` 只保留迁移兼容导出。`create_runtime` 保留为 runtime 选择与装配工厂。Routes 和 Web 仍只使用工作台模型与事件。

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

`succeeded`、`failed`、`cancelled` 和 `interrupted` 是当前终态。重试通过新的 Run 或明确的后续恢复操作表达，不把终态直接改回 `running`。状态集合、默认状态与合法迁移的唯一事实源是 `domain/execution.py`；`WorkbenchStore` 只执行条件迁移，`store` 的常量导出仅作迁移兼容。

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
| `persistence/repositories` | WorkbenchStore → 内部持久化；进程内 | 按 Workspace/Conversation/Run/Approval/Event/Artifact 聚合承载查询与写入 | 调用方持有的 SQLAlchemy Session；repository 不自行提交 | 必需 |
| `contracts` | 双方 → 公共契约；构建时 | 跨端事件和关联 ID | 当前技术 Envelope；工作台 Schema 待定义 | 必需 |

后端内部依赖方向：`api/routes/` 只通过 `api.dependencies` 取得按资源拆分的应用用例，不直接读取 Store、ArtifactRecord、effective_expert、coordinator.runtime 或持久化 Session；`application/` 只依赖 domain、调用方 ports、显式 views DTO、共享错误与标准库，不导入 store/persistence/db_models、runtime/provider/approval/artifacts/system_open 具体 adapter、FastAPI/Starlette 或 API schemas。`composition/` 是唯一外层 facade，具体 Store/ProviderService/Runtime/Artifact resolver 只在此适配并注入；`main.py` 是唯一 composition root。该方向由 `app/backend/architecture-policy.yaml`、`architecture-baseline.yaml` 与 `scripts/check_internal_architecture.py` 持续检查：共享 `boundary_ast.py` 解析绝对/相对/别名/深层 import；application→具体 adapter（含 artifacts/system_open）、api→records/session、runtime→persistence、domain→shared/config、shared→domain 等反向依赖和重复 port 为 hard deny，不可进入基线；G1–G5 存量只按 source + 归一化 target + 语句数逐项登记，新增同 source+target、同 target 的 source rekey 或计数增长都会失败；删除/下调允许收缩。当前基线为 16 条 edge，实际数量以基线文件为准。`ylx test` 与 CI 都执行当前扫描，CI 另按 PR base / push before 对 (source,target) 逐项拒绝新增与增长。`RunCoordinator` 直接依赖 application/runs 拥有的 `RuntimeAdapter` port，不导入具体 Octop adapter；`runtime_port` 仅作兼容入口。`OctopRuntime` facade 的 `ProviderService` 与 observability 由 `main.py` 显式注入，构造缺少协作者时明确失败，且不触发数据库迁移或凭据存储创建。执行 port 同样由 `application/runs` 拥有，`execution/` 只实现 adapter；`RuntimeScope` 与执行快照位于 domain，execution 不反查 Conversation 或 Host records。`RunCoordinator` 只保留 facade；`RunAdmission`、`ExecutionLoop` 与 `EventJournal` 同属 application/runs，分别通过调用方拥有的 `AdmissionStore`、`ExecutionLoopStore`、`JournalStore` 最小 Protocol 使用持久化能力，`WorkbenchStore` 以结构化实现注入而不被显式继承。application 不导入 store、persistence、db_models、runtime implementation、approval_actions、FastAPI/StreamingResponse 或 API schemas；`WorkbenchError` 从 errors 导入，HITL 重放规范化由 coordinator 以 Callable 注入。draft 与执行任务归 ExecutionLoop，durable 事件由 Store 事务写入、live buffer 与 SSE 订阅归 EventJournal。Octop 1.0.14 的 `_file_capture` / `_workspace` 私有访问只允许出现在 `runtime/octop/private_access.py`，升级重证范围不扩散。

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
| 会话模型选择 | `PATCH /api/workbench/conversations/{id}/model` | v1 | backend / Web | 会话级覆盖当前 Workspace runtime config，活动 Run 禁止切换 |
| 上下文用量 | `GET /api/workbench/conversations/{id}/context-usage` | v1 | backend / Web | 来自 octop context usage；不可用时返回 available=false |
| 打开工作区目录 | `POST /api/workbench/workspaces/{id}/reveal` | v1 | backend / Web | 仅本机、仅 Workspace 记录路径，使用系统 opener，不执行 shell |
| 创建 Run | `POST /api/workbench/conversations/{conversation_id}/runs` | v1 | Web / backend | 以 `operation_id` 幂等 |
| Run 事件 | `GET /api/workbench/runs/{run_id}/events?after=<seq>` | envelope v1 | backend / Web | SSE；[RunEvent Schema](../../../packages/contracts/workbench/run-event.schema.json) |
| 取消 Run | `POST /api/workbench/runs/{run_id}/cancel` | v1 | Web / backend | OpenAPI 快照 |
| HITL decision | `POST /api/workbench/runs/{run_id}/approval` | v1 | Web / backend | OpenAPI 快照 |
| A2UI action | `POST /api/workbench/conversations/{conversation_id}/actions` | A2UI v1.0 | Web / backend | A2UI 消息 + 工作台信封 |
| Artifact 读取 | `GET /api/workbench/artifacts/{artifact_id}` | v1 | backend / Web | DTO 以 `workspace_id|expert_owner_id` 表达归属，不返回 `profile_id`；下载仍按 Run 持久运行身份解析 |

Run 事件外层至少包含 `version`、`run_id`、`conversation_id`、`operation_id`、`seq`、`type` 和 `payload`。首版事件类型为：

- `run.started`、`run.completed`、`run.failed`、`run.cancelled`、`run.interrupted`。
- `message.delta`、`message.completed`。
- `tool.started`、`tool.completed`、`tool.failed`。
- `approval.required`。
- `a2ui.message`。
- `artifact.available`。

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
| Conversation | 工作台 | 应用 SQLite | 初始迁移；0003 增加 `title_source`，0005 增加 `provider_id/model/thinking` 覆盖，0014 增加 `archived_at`，0015 增加 `reasoning_level`；0016 增加 `workspace_id`、`expert_owner_id`，0017 起两列是所有权事实源；0018 删除 `profile_id` 并增加“恰好一个所有者”检查约束；0019 增加 Expert 直属会话的部分复合索引 | 必须恰好归属一个 Workspace 或一个 Expert；可能包含用户内容；归档不等于删除，永久删除清除消息、Run 与应用读模型 |
| Run | 工作台 | 应用 SQLite | 初始迁移已落地；0015 增加不可变 `reasoning_level` 快照；0021 增加 Attempt 汇总（cancelling 为资源结算宽限期）与两层读取，旧模型/scope 列仍保留为兼容投影 | 用户意图、operation_id 幂等、整体状态与兼容字段；新执行事实以 Attempt/Snapshot 为准 |
| RunAttempt | 工作台 | 应用 SQLite `run_attempts` | 0021 新增；`(run_id, attempt_no)` 唯一、`execution_snapshot_id` 唯一，部分唯一索引保证每个 Run 只有一个活动 Attempt；历史 Run 回填第 1 个 Attempt | 一次实际执行的状态、错误、usage、unknown_side_effects 与时间；取消/恢复/重试创建新 Attempt |
| ExecutionSnapshot | 工作台 | 应用 SQLite `execution_snapshots` | 0021 新增；不可变，保存 scope、模型、policy/policy_hash、capabilities、runtime_revision、config_hash、working_root/runtime_home 与 memory namespace | 模型、scope、policy、runtime_revision、config_hash 的唯一执行事实源；历史 Snapshot 不就地修改 |
| AgentInvocation | 工作台 | 应用 SQLite `agent_invocations` | 0021 新增；关联 run_id/attempt_id/parent_invocation_id/workspace_expert_id/invocation_thread_id，带状态、usage、error 与时间；F05 起由 ask_expert 实际写入并随父 Run 结算 | 父 Run 内受控专家子调用事实；不生成侧栏 Conversation，不冒充 Conversation 主键；首版 parent_invocation_id 为 null，保留未来树形扩展 |
| MemoryCommit | 工作台 | 应用 SQLite `memory_commits` | 0024 新增；owner 仅 Expert/Workspace；来源 Conversation/Run/Attempt、actor、SHA-256、owner 内 revision、review_status、supersedes/copied_from、撤销/软删除与幂等键 | 显式长期记忆审计；WorkspaceExpert 与 checkpoint 不能成为 owner，也不自动入库 |
| Web 消息读模型 | 工作台 | 应用 SQLite | 最终文本；token delta 不入库 | 可能包含敏感对话内容 |
| A2UI 消息 | 工作台 | 应用 SQLite | 仅保存已校验消息 | 用于刷新后重建 Surface |
| Artifact 元数据 | 工作台 | 应用 SQLite | 0010 增加 `root_kind/content_hash`；0016 增加 `workspace_id`、`expert_owner_id`；0017 重建表并保留旧 `profile_id` 值，但允许新行该列为空，所有权继承所属 Conversation；0018 删除 `profile_id`；0021 增加可空 `attempt_id` 并回填历史；下载按 Run 的 WRC/Expert 身份解析 Home | 文件可能包含敏感内容；下载校验路径逃逸与符号链接；文件本体由 04 复制到新 Home |
| checkpoint / graph state | octop-harness | Agent Home 的 runtime SQLite | octop 自有迁移与兼容规则 | 执行恢复；不直接作为 Web 读模型 |
| memory | octop-harness | Agent Home | octop-memory 自有规则 | 长期记忆，按敏感数据处理 |
| session JSONL | octop-harness | Agent Home | octop 自有格式 | 诊断/导出，不作为前端历史事实源 |

当前内部运行关系为：一个 Conversation 恰好归属一个 Workspace 或一个 Expert，并拥有多个 Run；每个 Run 有一个或多个 RunAttempt，每个 Attempt 唯一引用一个不可变 ExecutionSnapshot；default Run 保留 runtime_id 并由 WorkspaceRuntimeConfig 解析，用户 Expert Run 使用 `experts.id`，WorkspaceExpert 主执行 Run 使用 `workspace_experts.id` 与实例 runtime Home；一个 Run 产生有序工作台事件和 A2UI 消息，事件、审批与 Artifact 均显式关联 Attempt；F05 起 Workspace 主 Agent 可创建一个或多个受控 AgentInvocation，调用使用实例 runtime Home、独立 invocation thread 与 Workspace 共享 memory namespace，并随父 Run 取消或未知副作用结算。Artifact 继承所属 Conversation 所有权，下载按 Run 的 WRC/Expert 身份解析 Home。09 后旧 HTTP DTO、旧 application Profile 模块、旧 `profile_id` 与旧映射均已删除；RuntimeIdentity 使用 Expert 的稳定来源字段。目标关系继续为：Workspace 通过 WorkspaceExpert 与 Expert 建立多对多实例关系，ConversationParticipant 表达 0..N 个参与者，next_composition 选择下一次执行者，RunAttempt/Snapshot 固化每次实际执行。专家直属记忆归 Expert，Workspace 内只有 Workspace 共享长期记忆，统一 Host SQLite 不按专家拆库；完整目标与迁移约束见 ADR-0028。

0021/0024 起备份必需表按 revision 条件扩展：0017/0018 基线与旧备份不要求新表，revision≥0021 时必须包含 `execution_snapshots`、`run_attempts`、`agent_invocations`；0022 与 0025 要求 `conversation_participants`，0024 与 0025 要求 `memory_commits`，旧 0024 不会被误判为已含参与者表。备份所有权摘要按 owner 记录记忆数量、审查状态、撤销/删除与来源链孤儿检查。H2 E0 迁移前基线由 01/04 版本的 `backup.py` 生成 manifest v2，记录旧 Profile/旧 Home 关系。06 起 `backup.py` 只创建和校验 manifest v3：必需表切到 `workspace_runtime_configs`、`experts`、Conversation/Run/Artifact 等新表，所有权摘要按 WRC/Expert 运行身份记录，运行 Home 只记录文件数/大小/hash；v2 以 `legacy_backup_incompatible` 明确拒绝。09 后必需表不再包含旧映射，备份数据库也不应出现旧表。备份仍不包含 octop memory、Artifact 文件或 Agent Home 文件本体；操作和失败停止见[H2 迁移 Runbook](../../runbooks/h2-expert-migration.md)。

0016 expand 完成 E1 的结构与身份映射；0017 完成历史身份重写；05–08 完成运行配置、备份、API 与命名切换；09 提供受控出口：显式 contract 命令在 0017 pre-contract 快照、E4 验收无 P0/P1、恢复演练与当前 Home hash 全部通过后，才应用 0018；Expert 来源 Workspace/受管工作根已在 0017 落稳定字段，0018 负责删除旧表、旧列、旧映射与登记旧 Home；0019 提供 Expert CRUD/直属会话所需约束、索引与启动后功能迁移；0020 提供 WorkspaceExpert 生命周期、活跃唯一与实例 runtime 路径；0021 提供 RunAttempt/ExecutionSnapshot/AgentInvocation 与历史回填；0022 提供 ConversationParticipant 与 next_composition 草稿；F05 复用 0021 表结构，不新增迁移；0024 提供 MemoryCommit 与长期记忆审查/撤销；0025 合并 0022/0024 分支并让旧 0024 库补跑 participants/next_composition；0026 放宽 `runs.scope_kind` 以允许 WorkspaceExpert 主执行者，并在降级前拒绝含该历史的库；0027 增加 Run/Snapshot 组合投影并回填 legacy composition；0028 增加 Snapshot prompt/prompt_hash 回填并允许 Workspace 删除后保留独立 Expert 工作根。0017 及更早的普通启动仍停在 contract 闸门，空库走显式初始化命令；已处于 0018 的库由普通启动继续升级到功能 head（当前 0028）。0018 失败整批回滚且不可降级，恢复只能使用迁移前备份。

04 采用受控迁移步骤而不是 Alembic 文件操作：0017 及更早的默认 Host 只升到 0017 并停止；操作者先运行 contract 命令的 `--prepare` 执行 `migrate_runtime_data`，创建 0017 pre-contract 快照和验收证据后，再用 `--apply` 应用 0018、采集并清理旧 Home；0018 已应用后，普通启动继续执行 0019+ 功能迁移。白名单为顶部 `AGENTS.md/BOOTSTRAP.md/MEMORY.md/USER.md/PROACTIVE.md`、`.octop/*.sqlite`、`.octop/agents/**`、`.octop/sessions/**` 与 Host 登记为 `agent_home` 的 Artifact 文件；排除 `.octop/_builtin_skills`、数据库 WAL/SHM 和未登记目录。default 保留原 runtime_id 与 namespace；Expert 把 `syncore_<sha24(old-profile-id)>` 的 memory 表、FTS 影子表、索引和 trigger 整体映射到新 Expert namespace，并把 checkpoint metadata 的 `agent_id`/`lc_agent_name` 回填为新 ID。复制使用 SQLite backup、staging 与 SHA-256/行摘要/完整性/FTS 校验，全部通过后才更新 WRC/Expert Home；journal 位于 `.h2-runtime-migration/journal.json`。目标已存在但无 journal 时必须与源复制结果逐文件一致才允许接管，否则失败关闭；有历史 Run 的作用域缺少旧 Home、memory.sqlite 或可解析 checkpoint 时也失败。复制完成后 0018 才删除旧 Home、旧表与旧映射。

WorkspaceRuntimeConfig 的模型是普通 Workspace 的默认值，由环境变量在缺失时播种；启动不再创建或覆盖旧 Profile。M1 的模型选择保存到 Conversation，避免切换会话时串用模型。Provider/模型配置见 ADR-0014。

### 6.2 本地目录原则

数据根为 `~/.syncore-ylx`，详细布局、权限和迁移见 ADR-0028。默认用户 Workspace 为 `~/syncore-workspace`，由启动播种创建。Expert Home 位于 `experts/<expert-id>/`，Workspace runtime 位于 `workspaces/<workspace-id>/runtime/`，WorkspaceExpert 实例位于 `workspaces/<workspace-id>/runtime/participants/<instance-id>/`；均由受控步骤创建为 `0700`，拒绝 symlink 与路径逃逸。0018 contract 成功应用后，登记旧 `agents/<profile-id>/` 会被清理，仅历史备份可能保留；在真实 E4 与 contract 执行前它仍是冻结证据。Workspace 共享与参与实例状态位于 runtime 子目录，默认不写入用户项目目录。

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
| RunAdmission | 运行身份临界区、归档/幂等校验、RuntimeRequest 装配与 Run 持久化；只依赖 AdmissionStore Protocol |
| ExecutionLoop | 后台任务、runtime 流消费、draft、pending tool、取消/HITL 恢复、终态结算与 Host 关闭；只依赖 ExecutionLoopStore Protocol，重放规范化由 coordinator 注入 Callable |
| EventJournal | durable event 写入边界、有界 live buffer、SSE 订阅者、QueueFull 断开、heartbeat、run.reset 与终态 replay；只依赖 JournalStore Protocol |
| domain/execution.py | RunStatus、ACTIVE/TERMINAL、默认状态与合法迁移；ExecutionSnapshot/ExecutionRequest/ProcessEvent/ProcessResult 执行值对象 |
| domain/run_attempts.py | AttemptStatus、ACTIVE/TERMINAL、合法迁移、Run 重开来源与按 Attempt 汇总 Run 状态；不依赖持久化或 runtime |
| domain/ownership.py | RuntimeScope 的 Workspace/WorkspaceExpert/Expert 稳定身份、受控路径与 memory namespace |
| domain/policy.py | Host 工具安全底线、公共安全快照、SandboxPolicy 收窄与 policy_hash |
| application/runs/execution.py | 调用方拥有的 ExecutionBackend/ExecutionHandle port；不依赖 FastAPI、Octop 或具体 adapter |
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
| Topbar / Sidebar / ComposerDock / InspectorPanel / ConversationComposition / PendingBell | 顶栏、侧栏、输入区 dock（含审批卡接管）、检查器四页签与待处理提醒；`App.tsx` 只保留状态与装配 |

### 7.2 执行不变量

- 一个 FastAPI 进程只拥有一个 manager，并在应用关闭时释放。
- 一个 Conversation 同时最多一个活动 Run；不同 Conversation 可以并行。
- 创建 Run 使用 `operation_id` 幂等，网络重试不得重复执行同一用户操作。
- 浏览器断开不自动取消 Run；SSE 是订阅通道，不是执行本体。
- `cancel` 先进入 `cancelling`，等待上游停止后进入 `cancelled`。
- HITL resume 延续原 Run、原 Attempt、原 ExecutionSnapshot 和事件序号；从终态重试、恢复或替换执行配置必须创建新 Attempt 与新 Snapshot。重启恢复读取持久 tool 事件，未结算调用先置 unknown_side_effects，人工结算后才允许 retry。
- 一个 Run 同时最多一个活动 Attempt；Attempt 终态由自身 Run 状态同步结算，未知副作用显式记录并阻止自动重放。
- Agent 配置变更只在相关 Agent 空闲时重建。
- 0021 起持久 Attempt 是执行关联事实源；SSE、Approval、Artifact 与 Invocation 必须带真实 `attempt_id`，不能用 `run_id` 冒充。
- 后端启动时将历史非终态 Run 与当前 Attempt 标记为 `interrupted`（`backend_restart`），不自动续跑；恢复必须显式创建新 Attempt。

## 8. 失败与安全边界

- 本地后端默认仅绑定 loopback，并限制可信 Web Origin；无登录体系不等于可以监听公开网络。
- backend 必须显式设置文件工具 `root_dir`，不能依赖可访问整机的默认配置。
- 工具白名单、HITL 工具和敏感路径由 `domain/policy.py` 单源定义；`security_policy.py` 只做 Octop 适配，公共 `security_snapshot` 字段保持既有内容。
- 内置文件工具默认拒绝 `/.octop/**` 与敏感环境文件；runtime 自身的私有读写不经过该工具通道。
- `SandboxPolicy` 值对象只允许从上层权限收窄；相对/父级跳转/越界 root 与 mode、network、env、limits 扩权在领域层拒绝。`policy_hash` 进入 RuntimeRequest.config_hash 与审批 action_hash，只覆盖结构字段与 env allowlist 名称，不包含环境变量值；`ExecutionRequest.env` 必须是 scope.policy.env_allowlist 子集，越界键明确失败；H1 未把 Shell 加入工具白名单。
- H1 只定义执行值对象、application port 与 Fake，不新增 Host ExecutionBackend；Fake 不调用宿主进程 API，输出受 policy `output_bytes` 与内部硬上限约束，取消宽限期后仍未退出才强制回收并显式标记未知副作用。
- `danger_full_access` 只是显式无隔离风险模式，不是更高级沙箱；模型与执行 adapter 都不能从更窄策略自行提升，H1/H3 默认不开放。
- 默认专家的文件工具根是用户 Workspace；受管专家默认只能访问自己的 Agent Home/受管 Workspace。
- 沙箱权限由独立 `SandboxPolicy` 表达，默认 `workspace_only`；追加目录或 host 级权限属于后续能力，不能靠修改 Workspace 字符串绕过。
- Provider key、MCP secret 和配置中的敏感 header 不进入 Web、A2UI 或日志。
- 自定义 Provider 的模型发现必须由后端发起，限制协议、重定向、超时和响应大小，并脱敏错误；发现请求固定直连上游，不继承 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`，避免用户级 SOCKS 配置导致 500。
- 新建工作区的目录选择器只允许回环请求触发，等待用户交互的请求不套用普通 API 的 60 秒超时；取消选择不创建任何 Workspace 或目录。
- OpenAI 兼容协议在 Base URL 路径为空时自动补 `/v1`；已有路径、Anthropic 协议和自定义网关路径不猜测；模型列表返回 HTML 时提示检查 API 根路径。上游不返回 token 元数据时默认上下文 512K、最大输出 128K，并允许手工修正。
- A2UI renderer 只接受受信 Catalog，非法消息返回可见错误并降级为文本，不执行任意 HTML/JavaScript。
- 工具错误和模型错误进入 Run 失败语义；不向浏览器泄露 provider secret、内部堆栈或完整 graph state。
- 当前无多用户授权模型，不能将本地 HTTP 接口暴露给不受信网络或其他用户。

## 9. 可观测性与配置

- 创建 Run 时接受并验证 `operation_id`，同一用户操作的重试保持不变；HTTP 请求使用独立 `request_id`。
- backend 将 `operation_id`、`request_id`、`trace_id` 与 `run_id`、`conversation_id` 关联，日志不记录 secret 或完整敏感 payload。
- backend 在数据根 `logs/workbench.jsonl` 写结构化 JSONL（10 MB 轮转、权限 `0600`），字段遵循 `packages/contracts/logging/log-event.schema.json`；HTTP 请求传播 `x-request-id` 与 `x-trace-id`，Run 日志携带 `run_id`、`conversation_id` 和 `operation_id`。
- 上述 `0600`/`0700` 为 POSIX 权限位，在 Linux 生效；Windows 上由 NTFS ACL 决定，代码仍调用 `os.chmod` 但不承诺该权限位，平台差异在测试中显式标注。
- octop 使用宿主日志配置（`file_logging=False`），不再另建 `~/.octop-harness/logs`，其日志与 backend 共用 JSONL 文件。
- 本地观测为 JSONL + 默认关闭的 Langfuse + 可选 OTel，见 ADR-0022；Langfuse 已复用 Octop callback 实现 Run metadata、flush 和故障隔离，默认零上报，OTel 与指标/告警不提前承诺。
- 内部依赖门禁通过 `uv run --directory apps/cli --extra dev python ../../scripts/check_internal_architecture.py` 执行：加载 `app/backend/architecture-policy.yaml` 与逐项基线，输出 hard deny、未分类/未解析 import、重复 port、新增与基线过期；`ylx test` 与 CI 使用同一入口。CI 在 PR base / push before 可用时追加 `--baseline-base-ref`，按 (source,target) 逐项新增/增长拒绝扩张基线；本地无 base 时仍执行当前扫描。检查器只使用 CLI 开发环境的 PyYAML，不进入 backend 运行时依赖。
- 语言与依赖基线见[工具链版本治理](../../architecture/toolchain-versioning.md)；A2UI 包版本与协议版本分别管理。
- ACP 不启用，云端配置、用户体系和桌面安装路径均不在当前配置范围内。
- 配置入口包括 Provider 预设、模型发现、手工模型元数据、密钥引用和会话级模型选择；Linux Secret Service 与 Windows 原生钥匙串已验收，测试和显式回退场景使用权限受限的文件 SecretStore。

## 10. 验证与操作

工作台 M1 已通过 fake runtime、本地 mock Octop 和 Linux/Windows 浏览器验收；真实 Provider 已完成 Provider/Runtime 与 HTTP/SSE 三协议矩阵，真实文件工具 HITL、进程崩溃、多进程竞争和本地 Langfuse 成功/失败/HITL/取消 trace 已验证。浏览器 UI 三协议、外部网络/浏览器工具和平台观测能力仍按[项目路线图](../../roadmap.md)验收，启动、配置和恢复见[Agent 工作台使用手册](../../runbooks/agent-workbench.md)。

G0–G4 的本地实施与集成验收已完成：Runtime 隔离/执行快照、真实 Octop + 本地 mock Provider 的 HITL/tool/usage/Artifact、事件单事务/SSE reset、条件状态机/取消/删除、Provider SQLite/SecretStore、Eval/备份/AST 边界和默认关闭的 Langfuse 均已落地。真实外部行为、平台差异和未验证项以[模块历史](history.md)与[项目路线图](../../roadmap.md)为准。

H1-G1 composition root 验证（2026-12-09，Linux）：后端全量 241 项通过；新增回归覆盖 OctopRuntime 缺少 ProviderService/observability 时明确失败、构造不触发迁移/Store/SecretStore、`create_runtime` 必需显式协作者，以及 coordinator 不导入具体 runtime adapter；Ruff、AST 边界和 `pnpm generate:contracts` 重跑无差异通过。真实本地 mock Provider 的 Octop HITL/tool/checkpoint 用例包含在全量套件中。

H1-G3 Store facade 验证（2026-12-09，Linux）：公开 45 个方法签名与 96b1beaa 基线逐一比对无差异；Workspace、Conversation、Run+Event、Approval、Artifact 的持久化迁入 `persistence/repositories`，facade 保留原有事务边界与返回语义，不新增 application God Store port。新增仓储回归覆盖调用方事务回滚、事件序号无洞、Run 条件迁移、审批一次性领取、消息归档可见性与 Artifact 元数据；迁移、并发、快照、审批、事件序号与删除由既有专项和全量套件共同验证。

M1 界面范围包括 body portal 弹窗、可拖拽/收起三栏、会话级模型与思考、上下文用量、对话阅读重做和系统目录打开；HITL、A2UI、取消与主题回归通过。数据根与 Workspace/默认专家已按 ADR-0012/0013 迁移，Provider/模型配置按 ADR-0014 落地。

首个垂直切片的验收范围：

1. 创建默认运行身份和 Conversation，发送消息并接收流式文本。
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
- 使用 repository 集成测试固定调用方事务归属、事件序号回滚、Run 条件迁移、审批一次性领取、消息归档可见性与 Artifact 元数据。
- 使用 Python 3.13 与 Node 26 的安装、导入、构建和首个真实模型 smoke 验证版本基线。
- 使用表驱动 AST 解析正反例、hard deny 方向例、baseline 新增/收缩/stale 与 base-ref 净增长用例验证内部门禁；真实仓库扫描同时断言 NEW=0、STALE=0。

H2 ticket 01 基线门禁验证（2026-12-09，Linux）：新增 4 项备份基线回归，覆盖 schema/表计数、Profile kind、Conversation/Run/Artifact/消息/A2UI 关系、runtime_id 映射、Agent Home 文件 hash、显式 checkpoint 覆盖、临时恢复历史可读，以及缺表、缺 runtime_id 映射、伪造 manifest、Agent Home 变更、缺 Home 和活动 Run 的失败关闭；`test_backup.py` 全量通过，未在真实用户数据根执行迁移或恢复演练。

H2 ticket 03 运行身份验证（2026-12-09，Linux）：新增 4 项 Host application boundary 回归，覆盖 default Run 从 WRC 的 `runtime_home` 读取、单/多 Workspace 与 Expert 历史消息/Run/Artifact、用户 Expert Run 重写为新 ID、新 Expert 会话 Run 执行完成，以及缺失映射/所有权不一致/活动 Run 的整批回滚与 0017 降级重升级。后端全量 324 项、Ruff check/format、交付边界和内部架构（16 legacy / 0 NEW / 0 STALE）通过；文件复制由 04 接续。

H2 ticket 04 运行数据复制验证（2026-12-09，Linux）：新增 22 项 Host application boundary/文件系统回归，覆盖 default 与单/多 Expert、多 Workspace 的新 Home、白名单复制、Artifact 下载、旧 Home 原样保留、表级 namespace 映射与 FTS 查询、checkpoint metadata 回填、LangGraph SqliteSaver 真实解析、跨 scope 隔离、空/部分目标无 journal、复制中/复制后目标损坏、旧 Home 缺失、必要 memory/checkpoint 缺失、checkpoint_ns 旧值、memory 无 checkpoint 加独立 checkpoint 库、workspaces/journal 父级 symlink、目标内 symlink、journal 并发注册与新建 Workspace 失败补偿、重复启动幂等与 fresh Workspace 真实 checkpoint。后端全量 346 项通过；Ruff、交付边界和内部架构检查见提交验证记录。

H2 ticket 09 出口验收（2026-12-09，Linux）：新增 13 项 Host application boundary/文件系统/CLI 回归，覆盖默认启动停在 0017、CLI `--prepare` 直接调用、缺证据/无效 manifest/P0 报告在 DDL 前失败、E0 后新增 Message 或删除映射触发当前库绑定失败、有效证据才升级并清理、cleanup pending 无闸门不重试、0018 表重建后注入 DDL 失败整批回滚、0015 旧库升级到 post-09、Workspace 与 Expert 历史消息/Run/Artifact、新 Home checkpoint/memory、旧 Home 安全删除、WRC 编辑、Expert 直属 Run 快照、`/profiles` 404、post-09 备份/临时恢复与缺表/坏路径/尾斜杠/symlink/缺失旧 Home 失败关闭；另将 0016/0017 迁移专项固定到 pre-contract 版本。后端全量、Ruff、前端 tsc/Vitest/build、Playwright、契约与文档检查见提交记录；真实外部模型未在本票运行，验收使用 Fake/受控 Provider。

H2 E4 Artifact 可空修复验证（2026-12-10，Linux）：新增 3 项 Host 边界/迁移回归，先在旧 0017 schema 稳定复现真实 E4 的 `NOT NULL constraint failed: artifacts.profile_id`，修复后验证旧行 `profile_id`/四个索引/四个外键保留、当前 `ArtifactRepository` 的 Workspace/Expert 新行 `profile_id=NULL`、0017 降级到 0016 时回填新行旧 Profile 并恢复 NOT NULL、重新升级后保留；0017→0016→0015 降级与 0015→0017→0018 受控 contract 均通过。后端全量 404 项、contracts 26 项、Ruff check/format、文档链接、交付边界与内部架构（16 legacy / 0 NEW / 0 STALE）通过；未重跑真实模型 E4、未操作真实用户数据根、未应用 0018。

H2-F02 WorkspaceExpert 生命周期验证（2026-12-10，Linux）：新增 7 项迁移/生命周期回归，覆盖 0018→0020 升级与活跃 `(workspace_id, expert_id)` 部分唯一、实例固定 revision、typed config_overrides 与稳定错误码、0700 `participants/<id>` runtime、Expert 更新不自动同步、显式 sync、Workspace 活动 Run 阻止更新/同步/归档、归档历史可读与释放唯一键、多 Workspace 隔离、删除隔离与事务失败恢复。后端全量、Ruff check/format、前端 tsc/134 项 Vitest/build、Expert+WorkspaceExpert Playwright、OpenAPI/TS、契约、边界、内部架构与文档检查通过。参与者、RunComposition、ask_expert 与 MemoryCommit 未实现；RunAttempt 由 F04 接续，归档后禁止加入新 Conversation 由 F03 承接。

H2-F03 ConversationParticipant 与 next_composition 验证（后端/前端，Linux）：新增 5 项后端迁移/API 回归，覆盖 0021→0022 升级与降级、唯一约束/外键、attach/detach 幂等、活动 Run 冲突、同 Workspace/未归档校验、next_composition 规范化与主执行者约束、快照参与者摘要、实例归档/删除与 Conversation/Workspace 删除清理。后端 439 项、Ruff check/format、前端 tsc/137 项 Vitest/build、Playwright 31 passed/1 skipped、OpenAPI/TS、contracts 27 项、迁移、边界、内部架构与文档检查通过。合并集成分支 7b17343 后，F03/F05/F07 联合验证为后端 455 项、前端 139 项 Vitest、contracts 28 项与同一组静态/迁移检查通过；ask_expert 与 MemoryCommit 由集成切片提供，F03 本身不实现直接切换主执行者或 RunComposition。

H2-F01 Expert CRUD 与直属 Conversation 验证（2026-12-10，Linux）：新增 4 项迁移/启动回归和 9 项 Host application boundary/异步/权限回归，覆盖 0018 生产型库正常升级到 0019、0017 仍停在 contract 闸门、0019 kind/source-root 检查与直属会话部分索引、Expert 创建 Home/来源工作根、名称不唯一、Provider 绑定、展示字段不递增 revision、活动 Run 只阻止 material change、归档阻止新建直属会话与新 Run 但历史可读、直属多会话按 owner 过滤、Run 执行/HITL/Artifact/取消、Expert Home 与 memory namespace 隔离。后端全量、Ruff check/format、前端 tsc/129 项 Vitest/build、Expert CRUD Playwright、OpenAPI/TS 生成、契约、边界与内部架构检查通过。WorkspaceExpert、参与者、RunAttempt 与 MemoryCommit 未实现。

H2-F04 RunAttempt/ExecutionSnapshot/AgentInvocation 验证（2026-12-10，Linux）：新增 10 项领域/迁移/执行/API 回归，覆盖 Attempt 状态机与 Run 汇总、准入创建唯一 Snapshot、HITL 留在同一 Attempt、事件/审批/Artifact/Invocation 关联 attempt_id、事件 seq 跨 Attempt 单调、取消结算、持久 `tool.started` 未完成经重启置 unknown、retry 拒绝、人工结算后 retry 允许且新 Attempt 不重放旧工具、0020→0021 历史 Run/审批/产物/事件回填与降级重升级，以及 Run/Attempt 两层 API/快照投影。0021 独占迁移，FUNCTIONAL_HEAD 升到 0021；0017 pre-contract 只读快照与历史 schema 保持兼容；0017 历史仓储用例只补可空 `attempt_id` 列以兼容新 ORM，不改变所有权断言。后端全量 434 项、Ruff check/format、前端 tsc/134 项 Vitest/build、Playwright 30 passed/1 skipped、OpenAPI/TS 生成、契约、备份/恢复、边界与内部架构检查通过。WorkspaceExpert、参与者、RunComposition 与 MemoryCommit 未实现。F04 的 Snapshot prompt 冻结后续项由 F10/0028 补齐。

H2-F07 MemoryCommit 长期记忆验证（2026-12-10，Linux）：新增 16 项 API/迁移/备份/runtime 排除回归与 2 项前端 MemorySettings 组件回归，覆盖 owner 仅 Expert/Workspace、来源 Conversation/Run/Attempt 补齐与归属校验、SHA-256、owner 内 revision/supersedes、幂等键重放与并发回读冲突、作用域外读取/撤销/删除 404、runtime 候选事实必须带来源、审查/撤销/软删除、跨作用域复制必须源已审查且副本重新待审、唯一 head 0025、0021→0022→0025 与 0021→0024→0025 双分支升级、旧 0024 补 participants/next_composition、0022/0024/0025 分支感知备份必需表、ORM/迁移索引命名一致、Workspace 永久删除同事务清理 owner 记忆后的备份/恢复、runtime/execution/checkpoint 代码路径不引用 `memory_commits` 且普通 Run 不自动产生提交。最终后端全量 462 项、前端 140 项、Playwright 31 passed/1 skipped、contracts 28 项、Ruff 与 OpenAPI/TS 通过；参与者/RunComposition 未在本票实现。

H2-F05 受控 ask_expert 子调用验证（2026-12-10，Linux）：新增 8 项 F05 回归，覆盖 Workspace 主 Agent 成功回传、单条 Invocation 与父 Attempt 关联、实例 runtime Home/独立 invocation thread/Workspace memory 继承、无侧栏 Conversation、嵌套/未登记/跨 Workspace/归档实例/归档 Expert 拒绝、真实 Octop 工具只挂载到 Workspace 主请求且参数仅 target/task、父 Run 取消整树结算、超时、子工具异常/子流正常结束但未结算的未知副作用、trace invocations 与日志 run/attempt/invocation 关联。为 F05 有意变化更新 2 项 ChatRequest configurable 断言与安全快照 hash。同步集成分支 21b3a2e 后后端全量 456 项、前端 tsc/139 项 Vitest/build、契约 28 项、Ruff、OpenAPI/TS、文档/边界/内部架构检查通过。无新增迁移；直接主执行者切换、参与者/RunComposition 未实现。

H2-F10 最终 P1 加固验证（2026-12-10，Linux）：新增 13 项 F10 后端回归，覆盖 Snapshot 完整 prompt/prompt_hash 冻结与 hash 不符失败、默认 Run API 仅返回 hash 不暴露完整 prompt、HITL 恢复忽略 live Expert、空 prompt 失败关闭（loop/RuntimeRequest/Fake）、Workspace/WorkspaceExpert/Expert 三 scope 的当前 A2UI snippet 回填、删来源 Workspace 后 Expert 直属 Run 202 且 Snapshot.working_root 保留、workspace_expert 活动 Run 下 PATCH/archive 409、准入锁同时覆盖实例与所属 Expert、update_next_composition/attach/detach 与准入串行化及等待期间 Workspace→WorkspaceExpert 切换、Expert 删除确认/归档/引用/直属状态清理与 Home 保留边界、Workspace 删除解除来源但保留 Expert 定义/Home、0027→0028 单 head。后端全量 493 项、contracts 28 项、CLI 86 项、前端 tsc/145 项 Vitest/Vite build、Playwright 42 passed/1 skipped（H2 11 条）、Ruff check/format、OpenAPI/TS 零漂移、文档/UI/交付边界/内部架构（16 legacy / 0 NEW / 0 STALE）通过；0018 空库与真实生产库只读副本升级 0028（integrity ok、外键 0、prompt 已回填），0028 备份恢复 integrity ok、外键 0。后端全量与 Playwright 串行执行；此前并行时一次 `expert_runtime_init_failed` 未在串行矩阵复现，保留为环境并发风险。真实外部 Provider、Windows/macOS 与团队编排未在本轮验证。

H2-F09 请求级 RunComposition 与 Snapshot 参与者投影验证（2026-12-10，Linux）：新增 9 项 F09 后端回归，覆盖 RunComposition hash/参与者和 revision 严格校验、普通 Workspace 组合、参与者 roster、F06 WorkspaceExpert 主执行者切换、ask_expert 父 Run、草稿变更不影响旧 Run、RunDTO/Snapshot 投影、`run.composition_selected` 事件、0026→0027 legacy 回填与升降级、单 head 0027、已归档 Expert 的同 operation_id 幂等重放、损坏组合不回退 legacy、retry/cancel 后 Run/Attempt 组合不变；同步更新 F04/F06/F07 head 断言与事件序号测试，以计入创建 Run 时的组合事件。新增 1 项前端 RunTrace 组合摘要回归。后端全量 480 项、Ruff check/format、前端 tsc/144 项 Vitest/build、contracts 28 项、Playwright 31 passed/1 skipped、OpenAPI/TS 零漂移、迁移/备份、边界（16 legacy / 0 NEW / 0 STALE）与文档检查通过；团队、SetupRequest、依赖解析、真实外部模型与跨平台矩阵不在本票范围。

H2-F08 前端最终整合与验收矩阵修订（2026-12-10，Linux）：11 条隔离数据根 Playwright 用例使用 auto fixture 统一断言无 `/profiles` 与 console/page error，覆盖普通 Workspace、Expert 直属多会话真实 checkpoint、参与/主执行者切换与组合 hash 冻结、多 Workspace 各自执行并比对 Snapshot/memory/checkpoint、归档后 Run/Attempt/Snapshot 回读、MemoryCommit API/DB owner 隔离、活动 Run 409、config_overrides/显式 sync、实例永久删除清理、390px 与 `#/settings/memory` 深链刷新。后端全量、Ruff、前端 tsc/144 项 Vitest/build、Playwright 全量 42 passed/1 skipped、contracts、备份/迁移、文档/边界/内部架构通过；0018 空库与真实生产库副本升级 0027、单 head、旧 0022/0024 补表与恢复通过。真实外部 Provider、Windows/macOS 与团队编排未在本轮验证。

H2-F06 WorkspaceExpert 主执行者切换验证（2026-12-10，Linux）：新增 8 项 F06 后端回归，覆盖普通 Workspace 无参与者运行、切换后 Fake Runtime 的 workspace_expert scope/runtime_home/config_overrides prompt/model、prepared 与 Snapshot 的共享 memory/config_hash 一致、Expert 直属 memory 隔离、历史 Snapshot 不变、API 活动 Run 409、归档 Expert/跨 Workspace 拒绝、取消/HITL 恢复/重试、0025→0026 历史数据升级和降级保护；新增 3 项前端 Vitest，覆盖切换主执行者保留参与者与历史执行者展示。后端全量 471 项、前端 tsc/143 项 Vitest/build、contracts 28 项、Playwright 31 passed/1 skipped、Ruff check/format、OpenAPI/TS 零漂移、文档/交付边界/内部架构（16 legacy / 0 NEW / 0 STALE）检查通过。完整 RunComposition 由 F09/0027 接续；团队与真实外部模型未在本票验证。

H2 ticket 06 备份白名单验证（2026-12-09，Linux）：`test_backup.py` 改为通过 WRC/新所有权夹具建立 Host，旧 Profile Home 故意不创建；18 项覆盖 manifest v3、新表必需计数、WRC/Expert runtime_id 映射、Workspace/Expert 双所有权恢复、显式 checkpoint 复制、v2 明确拒绝、缺新表、外键违规、运行 Home hash 篡改、活动 Run 与恢复后所有者一致性。后端全量 349 项、Ruff、文档、交付边界与内部架构检查通过；备份仍不包含 memory、Artifact 文件或运行 Home 文件本体。

最近验证（2026-12-08，Linux）：后端 235 项、前端 119 项、浏览器 E2E 23 项通过（1 项按设计跳过）、生产构建、Ruff、TypeScript、文档一致性和 AST 边界检查通过；清空 `HTTP(S)_PROXY/ALL_PROXY/NO_PROXY` 后后端全量通过。真实网关下三协议 Provider/Runtime 与 HTTP/SSE 矩阵返回正文与 usage，真实 write_file HITL approve/reject 通过；环境 Provider 根路径补 `/v1` 后 `live_smoke.py` 返回正文、reasoning 和 usage。此前 2026-12-07 的 200 项、CLI 21 项保留为上一轮记录；Windows 已在 2026-12-06 完成同范围核心与浏览器验收。Linux Secret Service Keychain 往返已通过；真实 OS 进程崩溃、HITL 重启和多进程删除竞争已覆盖。本地 Docker Langfuse 4.94.0 已验证成功、失败、HITL、取消 trace/session/run metadata 与不可用隔离；成功和取消 smoke 均使用唯一 session 并断言观测已启用。真实用户 UI 已完成三种协议的 Provider 配置、模型发现/选择、成功对话和刷新恢复，并覆盖失败对话、取消恢复、HITL 和归档；401 错误详情、保存引导和配置跳转均已验证。Linux 原生目录选择器已由用户实机确认，macOS/Windows 分支仍待对应平台验证；真实外部网络/浏览器工具仍未覆盖；Reasoning adapter 已实现，off/low/high 真实矩阵与 high 档工具/UI 快照已通过，其他档位继续按模型补实测。

H1-G2 验证（2026-12-09，Linux）：后端全量 257 项通过；新增领域状态、迁移表、策略收窄、非法 root、policy_hash 与 sensitive preimage 测试，G2a/G2b/HITL/path/action_hash/Store 回归 86 项通过；Ruff、交付边界和文档检查通过；`pnpm generate:contracts` 重跑无差异。本票无前端、HTTP、SSE 或数据库语义变化，未重复浏览器 E2E。

H1-Execution 验证（2026-12-09，Linux）：后端全量 275 项通过；新增 RuntimeScope 三类 namespace/路径约束、ExecutionSnapshot/Request 单一 policy 来源、ProcessEvent/Result 值对象和 Fake adapter 共享契约测试，覆盖启动、stdout/stderr、退出、取消、超时、未知副作用、截断与资源释放；Ruff、交付边界、文档检查和 `pnpm generate:contracts` 重跑无差异通过。全仓 `ruff format --check` 仍命中既有 `0015_reasoning_level.py`，非本票改动。本票无前端、HTTP、SSE、数据库或工具白名单变化，未重复浏览器 E2E。

H1-G5 验证（2026-12-09，Linux）：依赖方向修正后后端全量 296 项通过；新增 3 项结构/应用层纯净性测试，固定 facade 对 RunAdmission、ExecutionLoop、EventJournal 的委托与状态所有权，验证 WorkbenchStore 结构化满足 AdmissionStore、ExecutionLoopStore、JournalStore，并禁止 application 导入 store、persistence、db_models、runtime implementation、FastAPI/StreamingResponse 与 API schemas。合并 Execution Fake integration tip `a3519872` 时后端全量 295 项通过。G3a 事件持久化、reset、慢订阅者/QueueFull、100k delta、断连、终态 replay、取消、HITL、崩溃恢复与并发专项通过；Ruff、交付根边界、文档检查和 `pnpm generate:contracts` 重跑无差异。本票无 HTTP/SSE 契约、数据库、前端或工具白名单变化，未重复浏览器 E2E、真实外部 Provider 或平台矩阵。

H1-G6a 验证（2026-12-09，Linux）：后端全量 303 项通过；新增 API routes 去 records、application 纯净性、OpenAPI 字节一致、artifact 授权视图、Expert/Provider 更新与 Run 准入回归；既有 API 集成、A2UI 开关、HITL、取消、恢复与 provider 密钥状态回归通过；Ruff、交付根边界、文档检查和 `pnpm generate:contracts` 连续两次生成一致。本票无数据库、前端、SSE payload 或 OpenAPI 字段变化。

H1-G6b 验证（2026-12-09，Linux）：后端全量 303 项、公共契约 26 项、前端 121 项、CLI 82 项通过；`ylx test` 完整通过 backend/contracts/frontend/typecheck/UI/文档/工具链/交付根/内部 AST。新增 20 项共享 AST 解析测试与 41 项内部策略/baseline 测试，覆盖绝对/相对/别名/`from pkg import submodule`/`__init__`/越级相对 import、hard deny、重复 port、baseline 新增/收缩/stale 与 base-ref 净增长；真实仓库扫描为 16 条 legacy edge、0 新增、0 过期。Ruff check、文档与 OpenAPI/TS 重新生成零 diff 通过；`ruff format --check` 仍只命中既有 `0015_reasoning_level.py`，非本票改动。未重复浏览器 E2E、真实外部 Provider 或平台矩阵，因为本票无 HTTP/SSE/DB/前端行为变化；最终浏览器/前端验收由 Lead 独立执行。

H1 review-fix 验证（2026-12-09，Linux）：Lead 已在 integration 运行前端 typecheck、Vitest 121、Vite build、Playwright 25 passed/1 skipped（设计跳过）；最终 `ylx test` 记录为后端 303、contracts 26、前端 121、CLI 85、AST 16 legacy/0 NEW/0 STALE。本分支新增策略哈希、敏感 env、准入并发、Fake 强制取消与 AST rekey 回归后，本地复跑后端 311、contracts 26、CLI 86、AST 16 legacy/0 NEW/0 STALE；真实外部 Provider 未在本票运行，不能据此宣称通过。

H1-G6b 策略收紧验证（2026-12-09，Linux）：domain 的 `may_import` 收缩为仅 domain，domain→shared/config 改为 hard deny；application 的 hard deny 增加 artifacts、system_open，保留 errors/config/reasoning 等纯 shared 辅助。新增 domain 内部正向用例、domain→config 负向用例和 application→artifacts/system_open 负向用例后，CLI 85 项通过、内部测试 44 项通过；真实仓库扫描仍为 16 条 legacy edge、0 新增、0 过期，交付根、文档与内部策略检查通过。未改业务代码，未重复后端全量、前端、浏览器或真实 Provider 矩阵。

H1-G4 验证（2026-12-09，Linux）：后端全量 264 项通过；runtime_request/adapter/backend、G1 隔离、G2a/G2b HITL 与工具、G3b checkpoint 删除和 Langfuse 取消结算的定向回归 100 项通过；Ruff check、交付根边界、文档检查和 `pnpm generate:contracts` 重跑无差异。新增回归覆盖 application 拥有 RuntimeAdapter port、显式 attempt_id 透传且缺省不伪造、三协议 Provider 映射、runtime 不导入 Host records，以及 Octop 私有 `_file_capture`/`_workspace` 访问只存在于单一 adapter。合并 G3 integration tip 后，后端全量 269 项与 runtime+G3 Store 专项 46 项通过。`ruff format --check` 仍受既有 `0015_reasoning_level.py` 基线格式差异影响，本票未改动该迁移。

前端改造验证（2026-12-07，Linux）：`app/frontend` typecheck 与 Vite 构建通过，vitest 12 个文件 111 项通过；后端全量 pytest 套件 200 项通过；`pnpm generate:contracts` 重跑后无新增差异。浏览器 E2E 22 项通过、1 项按设计跳过；样式改动未经人工视觉验收。

本轮验收结论：M1 本地工作台的界面、Workspace/Conversation/Run 主链路、恢复、HITL、A2UI、取消、Provider 配置和本地安全可用；生产候选仍需完成路线图中的真实外部行为验收。后续验收清单统一以[项目路线图](../../roadmap.md)为准，不在本总览重复维护。

## 11. 历史

参见[模块历史](history.md)。功能、接口、数据、状态或依赖变化时，同步更新本总览、相关 ADR 和图。

实现缺口与后续优先级统一见[项目路线图](../../roadmap.md)；历史验收证据见[模块历史](history.md)。
