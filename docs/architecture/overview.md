# syncore-ylx 总体架构

> 文档性质：目标架构与项目级技术约定  
> 当前阶段：本地 Harness；平台能力暂停
> 适用范围：客户端、服务端、公共契约与基础设施

## 1. 文档目的

本文记录当前已经确定的系统边界和技术选型，统一后续设计与开发所依据的总体结构。

本文描述的是目标架构，不代表所有组件已经实现或部署。具体业务模块内部设计、详细部署方案和重大技术变更分别通过专题文档或 ADR 补充。

## 2. 当前状态入口

本文只维护目标架构，不复制持续变化的完成清单：

- 目录和工程状态见根目录 [README.md](../../README.md)。
- 模块状态见[模块地图索引](../modules/README.md)。
- 当前缺口与阶段推进见[路线图](../roadmap.md)，完整本地能力见[能力地图](local-harness-capabilities.md)。
- 已完成的模块变化进入对应模块 history，跨模块变化进入项目 changelog。

## 3. 系统组成

![syncore-ylx 目标总体架构](../assets/architecture-overview.svg)

阅读顺序为“客户端 → API 接入/网关 → FastAPI 主服务或市场服务 → 数据与异步基础设施”。当前本地工作台采用 `app/frontend/src → app/backend → 进程内 octop-harness` 的链路；目录迁移已完成并通过等价验证，禁止与旧路径双写。桌面端复用同一前端构建产物与 Python Host sidecar。

图中平台层运行能力均为规划状态。本地工作台的详细进程与数据关系见[Agent 工作台总览](../modules/agent-workbench/overview.md)。桌面由 Tauri 提供窗口、原生权限和进程生命周期，业务与 SQLite 仍由 Python Host 负责；Linux X11 开发态 D0 和便携 staging 的验证边界见[项目当前状态](../status.md)。可编辑图源及模块图示要求见[架构与模块图示规范](../diagrams.md)。

## 4. 客户端与本地工作台架构

### 4.1 浏览器端

当前 `app/frontend` 承载浏览器端 React + TypeScript 应用。前端通过本地 FastAPI 的 HTTP 命令与 SSE 事件使用 Agent 能力，并按 Surface/Workspace 条件使用 A2UI React/Web Core 渲染受信 Catalog。

### 4.2 桌面客户端

`app/frontend` 是浏览器和桌面共用的 React 工程。Python Host 提供静态页面和业务接口。`apps/desktop` 只维护以下部分。

| 部分 | 职责 |
| --- | --- |
| `src-tauri` | Tauri 窗口、WebKit 本地策略、D0 Host 启停和探活 |
| `packaging` | Linux 便携 Python 运行时锁、启动适配器和依赖检查 |
| `scripts` | D0 开发启动与窗口验收、Linux staging 构建和重定位验收 |

[Desktop Shell](../modules/desktop-local/overview.md) 在 D0 启动开发态 Host。[Linux staging](../adr/0031-portable-python-staging.md) 单独验证可重定位的 Host 与 Web 资源，不启动 Tauri。安装包和生产 sidecar 留待后续交付。

桌面窗口约束为默认 `1200×800`、最小 `1024×640`：三栏布局在 `1024` 以下没有可用形态，不做移动端或窄窗折叠。该约束已写入 `apps/desktop/src-tauri/tauri.conf.json`。当前 D0 直接加载同源回环 Host 页面与静态构建产物，复用现有 token、HTTP/SSE，未新增 IPC。

### 4.3 本地 Agent 工作台

当前运行形态为单本地用户、单 FastAPI 后端进程与浏览器 Web：

```text
app/frontend/src → HTTP 命令 / SSE 事件 → app/backend
                                      └─ 进程内 HarnessAgentManager → octop-harness
```

当前 `app/` 是联合交付的完整本地产品根。后端目标在同一应用内划分 domain、application、persistence、runtime、execution、api 等模块，并拥有应用读模型和条件化 A2UI 投影，见[本地 Harness 架构](local-harness.md)。普通 Conversation 属于 Workspace，专家直属 Conversation 属于 Expert（H2 后使用 `experts`，旧 `agent_profiles` 仅存在于历史迁移），Workspace 专家通过 WorkspaceExpert 参与；每个 Conversation 同时最多一个活动 Run，HITL 延续原 Run。ACP、AG-UI、A2A、云端用户体系和日常独立 runtime sidecar 当前不启用。

应用 SQLite 与 octop 自有 checkpoint、memory、session JSONL 分离。本地数据根固定为 `~/.syncore-ylx`，专家直属状态与 Workspace runtime 按所有权分目录，见 [ADR-0028](../adr/0028-workspace-run-composition-and-memory.md)；Provider 权威配置目标进入 Host SQLite，见 [ADR-0019](../adr/0019-provider-sqlite-secret-reference.md)。完整目标结构、状态机和失败语义见[Agent 工作台总览](../modules/agent-workbench/overview.md)，应用与传输取舍见[ADR-0016](../adr/0016-app-product-root.md)和[ADR-0020](../adr/0020-conditional-a2ui-hybrid-events.md)。`services/api` 只承担未来平台层服务，不属于当前工作台链路。

## 5. 服务端边界

| 运行单元 | 当前职责 |
| --- | --- |
| `services/api` | 未来平台层 FastAPI 主服务，承载用户体系及其他尚未拆分的业务域；不承载当前本地工作台 |
| `services/marketplace` | 市场专家、技能、连接器市场及共享资产能力 |
| `services/worker` | Kafka 消费、异步任务及后台处理 |

服务间优先通过明确的 API 或事件契约协作，禁止直接 import 另一个服务的实现。`app`/`apps` 只能通过 HTTP、IPC 或契约调用服务；`packages` 不反向依赖应用和服务。目录边界不代表必须立即采用大量独立部署单元，实际部署拓扑另行决策。完整规则见 [ADR-0023](../adr/0023-app-services-packages-boundaries.md)。

## 6. 市场/资产中心

市场服务采用“单服务、多领域模块”：

```text
marketplace
├── experts       市场专家规则与资源
├── skills        技能市场规则与资源
├── connectors    连接器市场规则与资源
└── assets        共享资产、版本、发布等领域能力
```

三个市场可以共享通用资产能力，但各自保留独立的业务规则、Schema 和数据访问边界。对外 API 可以继续按 `/experts`、`/skills`、`/connectors` 区分资源。专家包、依赖锁、离线下载 bundle、来源与授权仅形成[平台暂停目标设计](marketplace-capability-distribution.md)，当前不创建市场 API 或实现。

未来出现独立的负载、团队、发布节奏或数据隔离需求时，优先沿现有领域边界评估拆分。

## 7. 公共契约架构

`packages/contracts` 统一管理跨端契约：

| 契约 | 位置 | 基本规则 |
| --- | --- | --- |
| HTTP API | `openapi` | FastAPI 为事实源，导出 OpenAPI 快照并生成 TS 类型与 Client |
| 客户端 IPC | `ipc` | 统一桌面前端与 src-tauri 的命令、参数和返回结构 |
| Kafka 事件 | `events` | 统一事件名称、payload、版本和全链路字段 |
| 全链路上下文 | `correlation` | [ID 与传播草案](../../packages/contracts/correlation/README.md) |
| 日志 | `logging` | [结构化日志 Envelope 草案](../../packages/contracts/logging/log-event.schema.json) |
| 错误响应 | `errors` | [HTTP 错误 Envelope 草案](../../packages/contracts/errors/error-response.schema.json) |
| 版本兼容 | `versioning` | 记录兼容、废弃和升级规则 |

生成物位于 `packages/typescript` 等目标包中，由事实源生成，不形成第二份手工维护的接口定义。

## 8. 数据架构

| 存储 | 定位 |
| --- | --- |
| 客户端 SQLite | 本地状态、缓存及本地资产 |
| PostgreSQL | 云端权威业务数据 |
| Redis | 缓存、会话、限流或短期状态 |
| Kafka | 异步事件与任务传递 |

本地工作台的应用 SQLite 统一保存 Workspace、Expert、Conversation、Run、Provider 配置和 Web 读模型；octop-harness 自有 SQLite 与文件按所有权保存 checkpoint、memory 和 session JSONL。应用数据根为 `~/.syncore-ylx`，用户 Workspace 是外部目录，Expert Home 与 Workspace runtime 是应用管理的私有目录。两类存储分别演进，关键事实持久化、live token delta 使用有界缓冲，缺口以 reset 快照恢复；runtime checkpoint 不直接作为 Web 历史接口。

客户端与云端资源的 ID 对应、同步方向、离线支持和 Schema 升级策略，在对应功能开发前形成明确约定。数据库结构演进遵循[ADR-0007](../adr/0007-database-schema-evolution.md)的版本化迁移与 Expand/Contract，执行步骤见[数据库迁移与恢复手册](../runbooks/database-migrations.md)。

## 9. 日志与调用链

所有客户端和服务端运行单元采用结构化 JSON 日志。本地默认写入 JSONL，Langfuse 默认关闭，OTel 可选；ELK Stack 仅作为未来平台或明确需求下的 sink，见 [ADR-0022](../adr/0022-local-jsonl-langfuse-otel.md)。

核心关联标识：

- `operation_id`：一次用户操作，可以覆盖多个请求和重试。
- `request_id`：单次 HTTP 请求。
- `trace_id`：一次跨服务或异步调用链。

客户端发起操作时生成并传播 `operation_id`；每个 HTTP 请求保留独立 `request_id`；服务端、Worker 和 Kafka 事件继续传播 `trace_id` 等关联字段。

统一字段还包括 `timestamp`、`level`、`environment`、`service`、`service_version`，以及适用时的 `client_id`、`user_id`、`event` 和 `error_code`。时间统一采用 UTC 和 ISO 8601 / RFC 3339 格式。

本地 JSONL 负责审计日志；Langfuse 只承担可选 Agent trace，指标、告警与其他平台 sink 不与日志选型混为一项既定事实。

日志所有权与运行时接入：

- 每个运行单元只能有一个日志所有者。宿主负责日志级别、目标、轮转、权限和关联字段；第三方运行时或库不得另建独立日志文件，必须关闭自带文件日志或显式接入宿主 sink。
- 接入第三方运行时、SDK 或库前，先确认其日志开关、默认输出、字段格式和敏感信息行为；日志所有权未确认时不得进入实现验收。
- 本地或嵌入式宿主默认使用 JSONL 文件 sink，字段、关联 ID、脱敏、轮转和权限遵循公共契约；只有显式配置的平台部署才增加 ELK 或其他 sink。
- 新增功能或修改运行时，日志设计属于功能设计的一部分，必须与接口、数据模型和测试同一批完成，不能作为上线前补项。

[会话控制输入](../contracts/README.md#会话控制输入)由 Python Host 写入同一 JSONL。请求关联会话、目标 Run/Attempt 和有效操作 ID。消费日志关联父执行和新 Run，失败只附异常类型，输入正文与 SQL 参数不得进入日志。

[Shell 逐项对账](../contracts/README.md#shell-逐项对账)沿用 Python Host 的请求日志。成功和失败均按账本归属关联 Run、会话、Attempt 和 Invocation，省略对账人及备注。

断点证据读取由 Host 统一记录 `runtime.checkpoint_unavailable`，`context` 只包含 Conversation、Run、Attempt 和异常类型；读取异常与超时均不记录图内容、审批答案或异常正文。显式 Resume 后的普通 HITL 继续使用同一 Attempt 身份，但不沿用上一次命名 checkpoint，避免从旧文件审批重复执行。

### 9.1 桌面开发与便携验收日志

两个进程各自遵循[日志 Envelope](../../packages/contracts/logging/README.md)。下列路径均相对本次隔离数据根，Linux 的日志目录权限为 `0700`，文件权限为 `0600`。

| 所有者 | 路径与保留策略 | 关联方式 |
| --- | --- | --- |
| Rust Shell（仅 D0） | `logs/desktop.jsonl`，取得独占锁后清空旧内容，只保留本次启动的生命周期事件 | 同一次启动共用 `operation_id` 与 `trace_id`。每次探活分配独立 `request_id`，`desktop.host.ready` 用这三个字段关联 Host 的成功探活，并在 `context.port` 记录动态端口 |
| Python Host（D0 和 staging） | `logs/workbench.jsonl`，按 10 MiB 轮转，最多保留 5 个备份 | HTTP 请求按请求与追踪标识定位。Run 事件再按 `operation_id`、`conversation_id`、`run_id`、`attempt_id` 关联，子调用适用时带 `invocation_id`。`run.approval_decided` 使用已领取审批的 Attempt，保留本次 HTTP 决策请求的关联标识 |

D0 壳的探活与两条桌面验收路径的共享 HTTP/SSE 客户端遵循[关联标识传播契约](../../packages/contracts/correlation/README.md)。`X-Operation-ID` 传递操作标识，W3C `traceparent` 传递追踪上下文，每次 HTTP 请求独立生成 `X-Request-ID`。验收按客户端实际发送的标识匹配 Host 日志，并核对方法、路径和状态码。

Shell 不另存 Host 标准错误。Host 统一管理运行时日志，`context` 只接收允许的顶层元数据，不从嵌套正文提取同名字段。凭据、正文和敏感异常不写入日志。取消事件的请求归属与退出后复扫规则见[桌面模块 §9](../modules/desktop-local/overview.md#9-可观测性与配置)。

## 10. 工程结构

完整目录树、目录职责及落地状态见根目录 [README.md](../../README.md)，全部文档从[文档总地图](../README.md)进入。

- `app` 是当前本地产品根；`apps` 存放其他用户入口及开发期 `ylx` CLI。`app/backend` 是应用内本地后端，不是独立服务。
- `services` 存放独立部署、独立数据和独立生命周期的 Python 服务端运行单元；服务之间不 import 实现。
- `packages` 存放公共契约和确有至少两个消费者的共享包；当前不创建 `packages/ui`。
- `infra` 存放本地依赖、ELK Stack 与部署配置。
- `docs/modules` 保存模块地图，记录功能、数据、边界、状态、接口和直接依赖。
- `docs/changelog.md` 记录跨模块变更、发布和全局兼容性变化。
- `docs/adr` 记录后续重要架构决策。
- [模块设计规范](module-design.md)统一 interface、目录和 spec 闭环；[本地 Harness 正式 spec](../specs/local-harness/README.md)记录阶段目标与需求追踪。
- [工具链版本治理](toolchain-versioning.md)统一语言、框架、基础设施、CI 与目标平台的版本角色。
- `docs/contracts` 记录契约使用与演进方式。
- `docs/runbooks` 记录开发、发布和排障流程。

## 11. 待决策事项

以下事项目前保留为后续架构决策，不视为已经实现：

1. 网关的具体选型、部署位置及与服务路由的关系。
2. 各运行单元的部署拓扑、环境划分和发布顺序。
3. 客户端离线能力、数据同步方向及冲突处理策略。
4. 具体 API、IPC、Kafka 事件和日志 Schema。
5. 指标、分布式链路追踪和告警技术栈。
6. 资产文件及安装包的存储与分发实施、平台上线和迁移节奏；目标边界见[市场能力分发设计](marketplace-capability-distribution.md)。
7. 本地工作台的发布形态：当前处于开发期，不实现打包；但后续发布产物应自带 Python 运行时与锁定依赖、内置已构建的 Web 静态资源，用户安装后无需自行安装 Python、uv 或 pnpm。数据根已由 [ADR-0028](../adr/0028-workspace-run-composition-and-memory.md) 固定为 `~/.syncore-ylx`，仍需决定安装器、静态资源注入和升级方式。

每项决策落地时，应同步更新相关架构文档、公共契约和目录职责；重要取舍在 `docs/adr` 留下记录。

## 12. 推进顺序

当前缺口、P0/P1/P2 优先级及完成状态统一维护在[项目路线图](../roadmap.md)，本文不复制阶段任务。
