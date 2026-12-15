# syncore-ylx

syncore-ylx 是一个 Agent 工作台，当前以本地 Web + FastAPI 后端为优先交付形态，使用 octop-harness 作为 Agent runtime，并通过 A2UI 提供表格等富内容输出能力。专家、技能、连接器市场与用户体系属于后续平台能力。

项目已完成本地 Harness 的 H1 存量治理、公共内核与 H2 专家双作用域。当前阶段、FUNCTIONAL_HEAD、生产 revision、已验证/未验证边界和活动工作统一见[项目当前状态](docs/status.md)。既有工作台已覆盖 Agent 配置、会话执行、HITL、A2UI、本地产物和三栏阅读体验；Desktop D0 与便携 staging 分别面向 Linux 开发和重定位验收。云端、ACP、多用户及生产桌面打包不在当前阶段内。本文件是项目入口，用于统一项目范围、技术栈、目录职责和公共契约。

## 项目目标

- 实现单本地用户的 Agent 工作台；普通 Conversation 属于 Workspace，专家直属 Conversation 属于 Expert，Workspace 内专家通过 WorkspaceExpert 参与，并通过 RunComposition 在 Run 边界切换执行者，支持取消、HITL 和本地恢复。目标所有权与执行模型见 ADR-0028，当前实现范围见[项目当前状态](docs/status.md)。
- 在 FastAPI 进程内嵌入 octop-harness，通过受信 Catalog 和 A2UI 渲染富内容。
- 区分应用读模型与 runtime checkpoint、memory、session 等私有状态，所有运行态数据不进入 Git。
- 为后续浏览器和桌面客户端保留一致的业务能力与明确契约；当前只做 Linux staging 技术验证，不进入生产安装包。
- 将专家、技能和连接器市场组织为一个市场/资产中心服务，并在内部保持明确的领域边界。
- 统一 API、IPC、事件、日志和错误响应契约，支持跨端联调与问题追踪。
- 在保留拆分能力的同时，避免过早增加微服务和公共库数量。

## 技术栈

| 范围 | 选型 |
| --- | --- |
| Web 与客户端前端 | React + TypeScript |
| 桌面客户端后端 | Tauri 2 + Rust |
| 服务端 | Python + FastAPI |
| Agent runtime | octop-harness；嵌入本地 FastAPI 进程 |
| Agent 富 UI | A2UI v1.0 + 受信 Catalog + React renderer |
| 客户端存储 | SQLite |
| 服务端主存储 | PostgreSQL |
| 缓存与短期状态 | Redis |
| 异步消息 | Kafka |
| 日志与观测 | 本地结构化 JSONL；Langfuse 可选；OTel 可选；ELK 仅作未来平台 sink |

## 总体结构

![syncore-ylx 目标总体架构](docs/assets/architecture-overview.svg)

图中平台层是目标架构，仍处于规划状态；当前本地工作台链路 `app/frontend/src → app/backend → 进程内 octop-harness` 已实现。浏览器端与 Desktop Shell 复用 Host HTTP/SSE；只有未来确需独立原生能力时才单独定义 IPC 契约。平台层规划包含网关、缓存、消息和可观测性，具体部署形态及引入顺序以架构文档和后续架构决策为准。

阅读说明和可编辑图源见[架构与模块图示规范](docs/diagrams.md)。

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `app` | 当前本地 Agent 工作台产品根，包含 `frontend`、`backend`、`scripts`；已完成独立迁移，禁止与旧路径双写 |
| `apps/cli` | 项目专属 `ylx` 命令行应用 |
| `apps/desktop/src-tauri` | Tauri 原生壳与 Python Host sidecar 生命周期；D0 面向 Linux 开发态，SQLite 仍归 Host |
| `apps/desktop/packaging` | Linux staging 的运行时锁、便携启动引导与依赖验收 |
| `services/api` | 未来平台层 FastAPI 主服务；不承载当前本地工作台 |
| `services/marketplace` | 专家、技能、连接器市场及共享资产能力 |
| `services/worker` | 异步任务与 Kafka 消费者 |
| `packages/contracts` | API、IPC、事件、日志、错误与版本契约 |
| `packages/typescript` | 生成的 TypeScript 类型、API Client 与公共配置 |
| `packages/python` | 稳定的跨服务 Python 公共能力 |
| `infra` | 本地依赖、ELK Stack 与部署配置 |
| `docs` | 文档总地图、当前状态、模块地图、阶段材料、模块历史、架构、决策、契约和排障文档 |
| `scripts` | 项目级生成、检查、启动与发布脚本 |

## 目录树与落地状态

图例：

- **[目录]**：磁盘上已经创建的目录，不代表其中工程或功能已实现。
- **[文件]**：磁盘上已经存在且有内容的文件。
- **[规划]**：尚未创建，仅表示目前约定的归属位置；初始化时可按实际技术方案调整。
- **[本地]**：公开约定位置和用途，但内容由个人或本地工具维护，Git 不跟踪、不提交，实际存在状态可因人而异。

| 范围 | 当前落地状态 |
| --- | --- |
| 产品 `app` 与 Desktop Shell | React 前端与 FastAPI 工作台已通过核心/浏览器验收；Linux D0 与便携 staging 分别验收，未进入生产打包 |
| 服务端 `services` | 目录骨架已建，FastAPI、Worker 和迁移均未实现 |
| 共享包 `packages` | 技术 Envelope、工作台 SSE 与受信 A2UI Catalog 已实现；OpenAPI/JSON Schema 到 TypeScript 的生成流程已建立 |
| 基础设施 `infra` | 目录骨架已建，运行与部署配置尚未编写 |
| 文档 `docs` | 总地图、当前状态、模块索引、阶段工作区、模块历史、模板、测试策略和变更记录已建立；CLI/contracts 地图及 Agent 工作台目标设计已建立 |
| Git | 已初始化 `main` 分支；忽略、换行、协作及 PR 规范已创建，具体提交与远程状态以 Git 为准 |
| CLI `apps/cli` | `--version`、`--help`、`doctor`、`setup`、`dev`、`generate contracts`、`test` 已实现；`logs`、`db` 规划 |
| CI | 文档、CLI、公共契约、内部 AST 门禁、工作台后端、Web 构建测试、生成物一致性、浏览器 E2E 与 Gitleaks 已建立 |
| 版本治理 | 本地工作台初始开发基线已选定；完整安装、构建、运行及生产验证仍待完成 |
| 本地路径 | `.local` 已创建；`agent.local` 按需创建；`.archify` 由图示工具使用；三者均不进入 Git |

```text
syncore-ylx/                                      [目录] 项目根目录
├── app/                                          [目录] 本地 Agent 工作台产品根；核心链路已迁移
│   ├── frontend/                                 [目录] React 前端工程
│   │   ├── src/                                  [目录] React 前端源码
│   │   │   ├── api/                              [目录] 本地后端 API 调用与适配
│   │   │   ├── app/                              [目录] 应用入口、路由与全局 Provider
│   │   │   ├── components/                       [目录] 通用 UI 组件
│   │   │   ├── features/                         [目录] 业务页面与功能
│   │   │   └── observability/                    [目录] 前端日志、指标与全链路 ID
│   │   ├── tests/                                [目录] 前端测试
│   │   └── package.json                          [文件] 前端依赖与脚本
│   ├── backend/                                  [目录] 本地 FastAPI 后端
│   │   ├── src/                                  [目录] 应用模块、domain/ 领域与 api/ HTTP/SSE 入口
│   │   ├── tests/                                [目录] 后端单元、集成与恢复测试
│   │   ├── architecture-policy.yaml              [文件] 后端内部 layer、允许方向与 hard deny
│   │   ├── architecture-baseline.yaml            [文件] 逐项可收缩的 legacy 依赖基线
│   │   ├── pyproject.toml                        [文件] 后端依赖与 Python 版本条件
│   │   └── uv.lock                               [文件] 后端固定依赖版本
│   └── scripts/                                  [目录] 联合开发、构建与未来打包入口
├── apps/                                         [目录] 客户端与项目工具应用集合
│   ├── cli/                                      [目录] `ylx` CLI；基础入口已实现
│   │   ├── src/syncore_ylx_cli/                  [目录] CLI 包源码
│   │   │   ├── main.py                           [文件] 全局选项与命令注册
│   │   │   ├── __main__.py                       [文件] Python 模块启动入口
│   │   │   └── commands/                         [目录] 子命令实现
│   │   │       └── doctor.py                     [文件] 开发环境诊断
│   │   ├── tests/                                [目录] CLI 单元与接口测试
│   │   ├── pyproject.toml                        [文件] 包元数据与 `ylx` 命令注册
│   │   └── uv.lock                               [文件] CLI 固定依赖版本
│   └── desktop/                                  [目录] 桌面客户端及统一打包边界
│       ├── packaging/                            [目录] Linux staging 运行时锁与便携入口
│       ├── src-tauri/                            [目录] Desktop Shell；D0 工程已初始化
│       │   ├── capabilities/                     [目录] Tauri 权限声明
│       │   ├── migrations/                       [目录] 预留；SQLite 迁移仍归 Python Host
│       │   ├── src/                              [目录] 窗口、Host 生命周期与 WebKit 本地策略
│       │   ├── Cargo.toml                        [文件] Rust 依赖配置
│       │   └── tauri.conf.json                   [文件] Tauri 窗口与 CSP 配置
│       └── scripts/                              [目录] 开发验收与 Linux staging 构建/验证
├── services/                                     [目录] Python 服务端运行单元
│   ├── api/                                      [目录] 未来平台层 FastAPI 主服务；尚未初始化
│   │   ├── app/                                  [目录] 主服务代码包
│   │   │   ├── api/                              [目录] HTTP 路由与请求处理入口
│   │   │   ├── core/                             [目录] 配置、日志、异常与中间件
│   │   │   ├── modules/users/                    [目录] 后续平台用户体系领域模块
│   │   │   ├── schemas/                          [目录] 主服务公共请求/响应模型
│   │   │   └── main.py                           [规划] FastAPI 应用入口
│   │   ├── migrations/                           [目录] 主服务数据迁移
│   │   └── tests/                                [目录] 主服务测试
│   ├── marketplace/                              [目录] 市场/资产中心；尚未初始化
│   │   ├── app/                                  [目录] 市场服务代码包
│   │   │   ├── api/                              [目录] 市场服务 HTTP 路由
│   │   │   ├── core/                             [目录] 市场服务运行横切能力
│   │   │   ├── modules/                          [目录] 市场服务领域模块集合
│   │   │   │   ├── assets/                       [目录] 共享资产、版本与发布能力
│   │   │   │   ├── connectors/                   [目录] 连接器市场领域规则
│   │   │   │   ├── experts/                      [目录] 专家市场领域规则
│   │   │   │   └── skills/                       [目录] 技能市场领域规则
│   │   │   └── main.py                           [规划] 市场 FastAPI 应用入口
│   │   ├── migrations/                           [目录] 市场服务 PostgreSQL 迁移
│   │   └── tests/                                [目录] 市场服务测试
│   └── worker/                                   [目录] 异步运行单元；工程未初始化
│       ├── app/                                  [目录] Worker 代码包
│       │   ├── consumers/                        [目录] Kafka 消费者入口
│       │   ├── core/                             [目录] Worker 配置、日志与重试
│       │   └── tasks/                            [目录] 后台任务实现
│       └── tests/                                [目录] Worker 与事件处理测试
├── packages/                                     [目录] 跨端契约与共享包
│   ├── contracts/                                [目录] 技术 Envelope 草案已实现，业务契约未设计
│   │   ├── correlation/                          [目录] 全链路 ID 与传播契约
│   │   │   ├── id.schema.json                    [文件] 共享 ID 格式事实源
│   │   │   ├── context.schema.json               [文件] 跨端上下文结构
│   │   │   └── README.md                         [文件] 生命周期与 HTTP/IPC/Kafka 传播
│   │   ├── errors/                               [目录] 错误响应契约
│   │   │   ├── error-response.schema.json        [文件] HTTP 错误 Envelope 草案
│   │   │   └── README.md                         [文件] 错误语义与业务边界
│   │   ├── events/                               [目录] Kafka 事件及版本契约；待业务设计
│   │   ├── ipc/                                  [目录] 桌面前端与 src-tauri 的 IPC 契约；待实现
│   │   ├── logging/                              [目录] 日志 Envelope 契约
│   │   │   ├── log-event.schema.json             [文件] 结构化日志草案
│   │   │   └── README.md                         [文件] 字段语义与脱敏边界
│   │   ├── openapi/                              [目录] FastAPI 导出的 OpenAPI 快照
│   │   │   └── workbench-openapi.json            [文件] P0 工作台 API 快照
│   │   ├── versioning/                           [目录] 兼容、废弃和升级规则；待补
│   │   ├── tests/                                [目录] Schema 与合法/非法实例校验
│   │   ├── README.md                             [文件] 公共契约索引与校验入口
│   │   ├── pyproject.toml                        [文件] 契约测试依赖配置
│   │   └── uv.lock                               [文件] 契约测试固定依赖版本
│   ├── python/                                   [目录] 跨服务 Python 包；尚未初始化
│   │   ├── errors/                               [目录] 公共异常与错误码实现
│   │   ├── events/                               [目录] 事件模型与序列化实现
│   │   └── observability/                        [目录] 日志与全链路 ID 传播实现
│   └── typescript/                               [目录] 前端共享包；尚未初始化
│       ├── api-client/                           [目录] OpenAPI 生成的客户端
│       ├── config/                               [目录] TSConfig、Lint 等共享配置
│       └── types/                                [目录] 公共 Schema 生成的 TS 类型
├── infra/                                        [目录] 基础设施；配置尚未编写
│   ├── compose/                                  [目录] 本地依赖服务编排
│   ├── deployment/                               [目录] 部署与环境配置
│   └── elk-stack/                                [目录] ELK Stack 采集与索引配置
├── docs/                                         [目录] 项目文档与地图
│   ├── README.md                                 [文件] 文档总地图与维护规则
│   ├── status.md                                 [文件] 当前阶段、功能 head、生产 revision 与验证边界
│   ├── roadmap.md                                [文件] 当前缺口与阶段推进路线
│   ├── glossary.md                               [文件] 统一项目术语
│   ├── style-guide.md                            [文件] 中文注释与文档风格
│   ├── diagrams.md                               [文件] 总体图与模块图示规范
│   ├── assets/                                   [目录] 可编辑图源与导出图片
│   │   ├── architecture-overview.json            [文件] 总体架构可编辑源
│   │   └── architecture-overview.svg             [文件] 总体架构图
│   ├── architecture/                             [目录] 系统目标架构与技术治理
│   │   ├── overview.md                           [文件] 系统目标架构与边界
│   │   ├── local-harness.md                      [文件] 本地 Harness 模块、执行作用域与沙箱
│   │   ├── local-harness-capabilities.md         [文件] 完整本地能力地图与阶段验收
│   │   ├── module-design.md                      [文件] 模块 interface、目录与 spec 闭环规范
│   │   ├── marketplace-capability-distribution.md [文件] 市场分发目标设计（平台暂停）
│   │   └── toolchain-versioning.md               [文件] 全工具链版本角色与升级规则
│   ├── specs/                                    [目录] 正式目标 spec
│   │   ├── local-harness/                        [目录] H1–H8、执行模型、交付计划与需求追踪
│   │   └── agent-workbench/                      [目录] 工作台稳定功能 spec
│   │       └── frontend-settings.md               [文件] 前端设置、供应商与运行轨迹 spec
│   ├── modules/                                  [目录] 模块分地图
│   │   ├── README.md                             [文件] 模块 ID、路径、状态与索引
│   │   ├── agent-workbench/                      [目录] 本地 Agent 工作台目标模块地图
│   │   │   ├── overview.md                       [文件] 稳定设计、图、数据、接口与验证入口
│   │   │   └── history.md                        [文件] 兼容旧链接的指针；正式历史在 docs/history/
│   │   ├── cli/                                  [目录] ylx CLI 正式模块地图
│   │   │   ├── overview.md                       [文件] 命令、边界、依赖与验证
│   │   │   └── history.md                        [文件] 兼容旧链接的指针；正式历史在 docs/history/
│   │   ├── contracts/                            [目录] 公共契约正式模块地图
│   │   │   ├── overview.md                       [文件] 技术 Envelope、边界与验证
│   │   │   └── history.md                        [文件] 兼容旧链接的指针；正式历史在 docs/history/
│   │   ├── desktop-local/                        [目录] 桌面壳、Host 生命周期与便携 staging 边界
│   │   └── <module-id>/                          [规划] 其他具体模块的地图
│   │       └── overview.md                       [规划] 功能、图、数据、接口与依赖
│   ├── history/                                  [目录] 按模块、按月归档的模块历史
│   │   ├── README.md                             [文件] 模块历史索引与维护规则
│   │   ├── agent-workbench/                      [目录] 工作台历史与月度条目
│   │   ├── cli/                                  [目录] CLI 历史与月度条目
│   │   ├── contracts/                            [目录] 契约历史与月度条目
│   │   └── desktop-local/                        [目录] 桌面开发与便携验收历史
│   ├── work/                                     [目录] 阶段执行材料
│   │   └── h2/                                   [目录] H2 专家双作用域工作区
│   │       ├── index.md                          [文件] H2 范围、退出标准、票与证据入口
│   │       ├── tickets/                          [目录] H2 正式拆票
│   │       ├── evidence/README.md                [文件] 冷迁移、备份、Playwright 与终审证据索引
│   │       └── closeout.md                       [文件] H2 交付结论、数字与未验证边界
│   ├── templates/                                [目录] 文档模板
│   │   ├── module-overview.md                    [文件] 含上下文图/状态图的模块模板
│   │   ├── module-history.md                     [文件] 按月的模块历史条目模板
│   │   ├── stage.md                              [文件] 阶段工作区模板
│   │   ├── ticket.md                             [文件] 阶段拆票模板
│   │   ├── evidence.md                           [文件] 证据索引模板
│   │   ├── closeout.md                           [文件] 阶段收尾模板
│   │   ├── adr.md                                [文件] 架构决策与替代关系模板
│   │   ├── runbook.md                            [文件] 操作、验证和恢复手册模板
│   │   └── migration-plan.md                     [文件] 数据库迁移计划模板
│   ├── testing/README.md                         [文件] 测试分层与按影响选测规范
│   ├── changelog.md                              [文件] 跨模块与版本发布历史
│   ├── adr/                                      [目录] 重要架构决策与替代历史
│   │   └── README.md                             [文件] 当前有效/被替代决策索引
│   ├── contracts/                                [目录] 契约使用、迁移与兼容说明
│   │   └── README.md                             [文件] 当前技术草案与采用流程
│   └── runbooks/                                 [目录] 启动、发布、排障与恢复手册
│       ├── README.md                             [文件] Runbook 索引与验证状态规则
│       ├── cli.md                                [文件] ylx 安装、验证与排障
│       ├── desktop-d0-linux.md                   [文件] Linux X11 窗口与进程回收验收
│       ├── desktop-linux-staging.md              [文件] Linux x86_64 便携构建与重定位验收
│       └── database-migrations.md                [文件] 数据库迁移与恢复框架（verified）
├── scripts/                                      [目录] 项目级生成、检查与启动脚本
│   ├── boundary_ast.py                           [文件] 共享 Python import AST 解析与归一化
│   ├── check_docs.py                             [文件] 文档、状态、历史索引、目录、ADR 与 Runbook 检查
│   ├── check_boundaries.py                       [文件] 交付根 import 依赖方向与公开入口检查
│   └── check_internal_architecture.py            [文件] 后端内部 layer、hard deny 与 legacy 基线检查
├── .github/                                      [目录] GitHub 协作配置
│   ├── PULL_REQUEST_TEMPLATE.md                  [文件] PR 影响与验证检查清单
│   └── workflows/                                [目录] CI 工作流
│       └── checks.yml                            [文件] 文档检查、Schema/CLI/内部 AST 测试与密钥历史扫描
├── package.json                                  [文件] TypeScript 工作区根配置与 pnpm 版本
├── pnpm-workspace.yaml                           [文件] pnpm 包发现范围
├── pnpm-lock.yaml                                [文件] TypeScript 工作区固定依赖版本
├── architecture-policy.yaml                     [文件] app/apps/services/packages 依赖方向与公开入口
├── mise.toml                                     [文件] Python、Node.js、Rust、uv 与 pnpm 开发版本
├── .editorconfig                                 [规划] 跨编辑器基础格式
├── .local/                                       [本地] 已创建；个人调研、spec 草稿、拆票与执行记录，内部结构自定
├── .archify/                                     [本地] 本地架构渲染、浏览器检查与截图证据
├── agent.local                                   [本地] 按需创建；个人 AI 工作流与偏好约束
├── .gitattributes                                [文件] LF 换行与二进制处理
├── .gitignore                                    [文件] 本地、缓存、密钥与构建产物排除
├── CONTRIBUTING.md                               [文件] 分支、提交、评审与合并规范
├── AGENTS.md                                     [文件] AI 辅助开发约束
└── README.md                                     [文件] 项目入口与全局说明
```

目录随着对应功能进入开发阶段逐步补全。新建文件或完成工程初始化后，应同步更新本节的标识和状态表。为让 Git 保留共享的空目录，当前空叶子目录使用 `.gitkeep` 占位，树中不逐项展开；本地路径不放置占位文件。

`.local` 只保存个人过程材料，内部目录结构不由仓库规定。调研结论一旦成为团队共识、正式 spec、架构决策或公共契约，应提炼到 `docs`、`docs/adr` 或 `packages/contracts`，避免唯一事实源留在未跟踪目录。`agent.local` 只补充个人工作流偏好，不覆盖项目共享规范。

## 核心架构约定

- 本地工作台采用单 FastAPI 进程内嵌 octop-harness；Web 通过 HTTP + SSE 使用 Agent 能力，A2UI 使用受信 Catalog 并按 Surface/Workspace 条件启用，当前不启用 ACP。
- 工作台应用 SQLite 与 octop checkpoint、memory、session 等 runtime 状态分离；专家与 Workspace 的执行作用域见 ADR-0027，详细设计见[Agent 工作台总览](docs/modules/agent-workbench/overview.md)。
- Desktop Shell 复用工作台前端与 Python Host sidecar；Tauri 只承担原生壳和进程/权限边界。Linux D0 与便携 staging 的设计见[桌面模块总览](docs/modules/desktop-local/overview.md)。
- 市场服务采用“单服务、多领域模块”，专家、技能和连接器保持独立领域边界，共享资产能力放入 `assets`。
- `packages/contracts` 统一归属 API、IPC、事件、日志、错误与版本契约，生成物不形成第二份手工定义。
- SQLite、PostgreSQL、Redis、Kafka 和 ELK Stack 的职责及全链路 ID 语义由总体架构统一定义。

详细边界与数据、日志语义见[总体架构](docs/architecture/overview.md)，阶段任务见[项目路线图](docs/roadmap.md)。

## 快速开始

使用 mise 初始化锁定工具链并启动本地工作台：

```bash
mise install
mise exec -- uv run --directory apps/cli --extra dev ylx install-hooks
mise exec -- uv run --directory apps/cli --extra dev ylx setup
mise exec -- uv run --directory apps/cli --extra dev ylx dev
```

- Web：`http://127.0.0.1:5173`
- 后端：`http://127.0.0.1:8000/api/health`

`ylx install-hooks` 设置 `core.hooksPath=.githooks`，启用提交前的跨平台静态检查；该钩子不替代 `ylx test` 与 CI。

`mise exec` 只影响当前命令及其子进程，不做全局版本切换。Python/Node 固定 minor、Rust 使用 stable channel，具体规则见[工具链版本治理](docs/architecture/toolchain-versioning.md)；项目依赖分别由 `uv.lock` 与 `pnpm-lock.yaml` 固定。详细配置、测试和恢复见[Agent 工作台使用手册](docs/runbooks/agent-workbench.md)。

项目专属 CLI 使用 Python + Typer，当前提供版本查询和环境诊断：

```bash
# 在仓库根目录执行
mise exec -- uv run --directory apps/cli --extra dev ylx --version
mise exec -- uv run --directory apps/cli --extra dev ylx --help
mise exec -- uv run --directory apps/cli --extra dev ylx doctor
```

`setup`、`dev`、`generate contracts` 和 `test` 已调用真实工程命令；`logs` 和 `db` 仍是规划命令，只有对应能力落地后才会注册。详见[CLI 模块地图](docs/modules/cli/overview.md)和[CLI 使用手册](docs/runbooks/cli.md)。

### 本地工作台常用命令

依赖已由 `ylx setup` 安装后，可直接使用以下基础命令；全部在仓库根目录执行，并经 `mise exec` 使用项目工具链。

| 用途 | 命令 |
| --- | --- |
| 联合启动前后端 | `mise exec -- uv run --directory apps/cli --extra dev ylx dev` |
| 仅启动前端（Vite，5173） | `mise exec -- pnpm --filter @syncore-ylx/web dev` |
| 仅启动后端（FastAPI，8000） | `mise exec -- uv run --directory app/backend --no-sync uvicorn main:app --app-dir src --host 127.0.0.1 --port 8000` |
| 前端构建 | `mise exec -- pnpm --filter @syncore-ylx/web build` |
| 重新安装锁定依赖 | `mise exec -- uv run --directory apps/cli --extra dev ylx setup` |
| 生成契约产物 | `mise exec -- uv run --directory apps/cli --extra dev ylx generate contracts` |
| 运行测试与检查 | `mise exec -- uv run --directory apps/cli --extra dev ylx test` |
| 环境诊断 | `mise exec -- uv run --directory apps/cli --extra dev ylx doctor` |

单独启动后端时，`uv run --directory app/backend` 已把工作目录切到该目录，`--app-dir` 因此使用相对的 `src`。前端单独启动需要后端同时运行才能取到数据。

网络受限时可通过环境变量自行指定依赖镜像，项目不固定镜像源，详见[Agent 工作台使用手册](docs/runbooks/agent-workbench.md)。

## 开发协作

分支命名、Conventional Commits、变更集成、评审合并及 Git 文件管理见[开发与 Git 协作规范](CONTRIBUTING.md)。提交前应同时核对代码、契约、测试、模块地图和历史记录。

测试分层、单元与回归的使用时机、按影响选测和全量触发条件见[测试策略](docs/testing/README.md)。

## 文档

从[文档总地图](docs/README.md)进入全部项目文档。

- `docs/status.md`：当前阶段、FUNCTIONAL_HEAD、生产 revision、已验证/未验证边界和活动工作的唯一事实源。
- `docs/architecture`：总体架构与系统边界，当前见[总体架构](docs/architecture/overview.md)、[本地 Harness 架构](docs/architecture/local-harness.md)和[完整能力地图](docs/architecture/local-harness-capabilities.md)。
- `docs/roadmap.md`：当前基线、阶段优先级、未来方向及推进顺序。
- `docs/specs`：正式目标 spec；工作台稳定功能 spec 见 `docs/specs/agent-workbench/`。
- `docs/architecture/toolchain-versioning.md`：语言、框架、基础设施、CI 与目标平台的版本治理。
- `docs/glossary.md`：业务、架构和全链路标识的统一语义。
- `docs/style-guide.md`：中文注释、标识和文档表达规范。
- `docs/diagrams.md`：总体图、模块上下文图、状态机与时序图规范。
- `docs/modules`：模块索引与各模块稳定总览，见[模块地图索引](docs/modules/README.md)；本地工作台见[Agent 工作台总览](docs/modules/agent-workbench/overview.md)。
- `docs/history`：按模块、按月归档的模块历史，见[模块历史索引](docs/history/README.md)。
- `docs/work`：阶段范围、拆票、证据与收尾材料；H2 见[H2 工作区](docs/work/h2/index.md)。
- `docs/templates`：模块总览、历史条目、阶段、拆票、证据、收尾、ADR、Runbook 与数据库迁移计划模板。
- `docs/testing`：测试分层、影响分析、选测矩阵及全量触发条件。
- `docs/changelog.md`：跨模块变更、版本发布和全局兼容性记录。
- `docs/adr`：重要技术选型及架构决策，见[决策索引](docs/adr/README.md)。
- `docs/contracts`：契约使用、修改与兼容说明，见[公共契约文档](docs/contracts/README.md)。
- `docs/runbooks`：开发、发布和排障流程，见[Runbook 索引](docs/runbooks/README.md)。

本地工作台命令见上文“本地工作台常用命令”。桌面开发按[Linux X11 D0 手册](docs/runbooks/desktop-d0-linux.md)验证原生窗口与进程回收，便携 Host 按[Linux x86_64 staging 手册](docs/runbooks/desktop-linux-staging.md)构建并验收。
