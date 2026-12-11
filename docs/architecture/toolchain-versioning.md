# 工具链版本治理

> 当前状态：本地工作台核心组合、Windows/Linux、Provider/Runtime 与 HTTP/SSE 三协议真实矩阵、Linux Secret Service 和本地 Langfuse 成功/失败/HITL/取消上报已验证；真实外部网络/浏览器工具仍待验收。
> 决策依据：[ADR-0008](../adr/0008-toolchain-version-governance.md)

## 1. 版本角色

同一技术在不同位置出现的版本可能承担不同角色，必须明确标注：

| 角色 | 含义 |
| --- | --- |
| 最低支持版本 | 项目明确承诺能够运行的最低版本；doctor 只有读取到该正式约定后才强制校验 |
| 推荐开发版本 | 新开发环境建议使用的版本 |
| CI 已验证版本 | CI 实际运行过的版本，不自动等于最低支持或生产版本 |
| 生产验证版本 | 已完成部署、迁移和关键业务验证的版本 |

“本机正在使用”“某工程能够安装”“CI 当前通过”都不能单独扩展成全局支持承诺。本文中的“已选定开发基线”表示开发与初始集成采用该组合；只有完成对应验证后，才能登记为 CI 已验证组合或生产验证版本。

## 2. 治理范围

| 类别 | 示例 | 当前状态 | 事实源 |
| --- | --- | --- | --- |
| 语言运行时 | Python、Node.js、Rust | Python/Node/Rust 开发基线已选定 | 版本管理器或工程配置 |
| 框架与库 | FastAPI、React、octop-harness、A2UI | 本地工作台初始组合已选定，完整验证待完成 | 各工程 manifest 与锁文件 |
| 包管理器 | uv、pnpm、Cargo、npm | uv/pnpm 开发版本已选定；Cargo 随 Rust 工具链 | 版本管理器、根 `package.json` 与 CI |
| 数据与中间件 | SQLite、PostgreSQL、Redis、Kafka、ELK Stack | 当前使用本地 SQLite；服务与镜像版本未定 | 工程配置、Compose/部署配置及兼容测试 |
| 构建与生成器 | OpenAPI/Schema 生成工具 | 未选型 | 生成配置与锁文件 |
| CI 工具 | Actions、扫描器、测试运行器 | 只在 CI 声明实际使用版本 | `.github/workflows` |
| 操作系统与架构 | Linux、Windows、x86_64 | 支持矩阵未定 | 发布配置与平台 Smoke |

## 3. 本地工作台初始开发基线

### 3.1 语言与包管理器

| 技术 | 推荐开发版本 | 锁定方式 | 当前验证状态 |
| --- | --- | --- | --- |
| Python | `3.13` | minor 固定，允许 patch 更新 | Windows 本机后端安装、导入和 16 项测试通过；Linux CI 待运行 |
| uv | `0.13.9` | 开发与 CI 固定具体版本 | 项目内安装与冻结同步通过；CI 待运行 |
| Node.js | `26` LTS | minor 固定，允许 patch 更新 | TypeScript、Vite 构建和 Chrome E2E 通过；CI 待运行 |
| pnpm | `12.21.0` | `mise.toml` 与根 `packageManager` 一致性固定 | 冻结安装、构建与测试通过；CI 待运行 |
| Rust | `stable`（当前 1.100 基线；工程最低 `1.90`，允许 patch/minor 兼容更新） | `mise.toml` 使用 stable channel；`Cargo.toml` 声明最低版本与 lockfile | Linux D0 构建、测试与窗口验收通过 |

`app/backend` 初始化时使用 `requires-python = ">=3.13"` 声明最低实现条件，开发环境和 CI 选择 `3.13`。Desktop Shell 的 `rust-version = "1.90"` 是该工程最低实现条件，不是全项目其他 Rust 工具的统一承诺。现有 `apps/cli` 与 `packages/contracts` 的 `>=3.11` 仍是各自包的实现条件，不自动抬高为全项目最低支持版本。

### 3.2 Python 依赖

| 依赖 | manifest 约束 | 本次解析版本 | 说明 |
| --- | --- | --- | --- |
| FastAPI | `>=0.165,<0.166` | 0.165.0 | minor 限定，lockfile 精确 |
| Pydantic | `>=2.14,<2.15` | 2.14.4 | minor 限定，lockfile 精确 |
| pydantic-settings | `>=2.16,<2.17` | 2.16.3 | minor 限定，lockfile 精确 |
| Uvicorn | `>=0.55,<0.56` | 0.55.0 | SSE 不额外引入 `sse-starlette` |
| SQLAlchemy | `>=2,<2.1` | 2.0.58 | 应用 SQLite 访问 |
| Alembic | `>=1.20,<1.21` | 1.20.1 | 应用 SQLite 版本化迁移 |
| aiosqlite | `>=0.22,<0.23` | 0.22.1 | 仅直接使用时声明 |
| octop-harness | `==1.0.14` | 1.0.14 | 核心 runtime；不启用 `acp`、`cli`、`all` extras |
| a2ui-core | `==0.8.0` | 0.8.0 | 精确锁定 |
| a2ui-agent-sdk | `==0.13.0` | 0.13.0 | 精确锁定 |

上述组合已在 Python 3.13 下完成一次仅解析、不安装的依赖求解，共解出 103 个包，没有发现版本冲突。该结果不是安装、导入、CI 或真实模型验证。DeepAgents、LangChain、LangGraph、Starlette 等传递依赖由 `uv.lock` 固定，不在 manifest 重复钉死；代码直接 import 的包必须显式声明为直接依赖。

### 3.3 TypeScript 与 A2UI Web 依赖

| 依赖 | manifest 约束 | 说明 |
| --- | --- | --- |
| React / react-dom | `19.2.7` | 两者保持相同精确版本 |
| `@a2ui/web_core` | `0.17.0` | 精确锁定 |
| `@a2ui/react` | `0.17.0` | 精确锁定 |
| `@a2ui/markdown-it` | `0.2.5` | 仅直接使用时声明 |
| TypeScript | `6.0.3` | 开发依赖，lockfile 固定 |
| Vite | `^8.0.16` | 开发依赖，lockfile 固定 |
| `@vitejs/plugin-react` | `^6.0.2` | 开发依赖，lockfile 固定 |
| A2UI protocol | `v1.0` | 独立协议版本，不等于任何 npm/PyPI 包版本 |
| syncore-ylx Catalog | 独立版本 | 随受信组件契约演进，不随包号推断 |

A2UI 官方 React renderer 声明支持 React 17–19，官方示例使用 React 19.2、TypeScript 6 和 Vite 8。上述版本是当前选型，Node 26 安装、前端构建及 A2UI 端到端验证尚未完成。

### 3.4 哪些版本允许范围，哪些必须精确

- Python/Node 语言 runtime 固定 minor；Rust 跟随 stable channel、由工程声明最低版本和 lockfile 固定实际解析；包管理器固定具体版本。
- octop-harness、A2UI 包、React/react-dom 使用精确版本。
- FastAPI、Pydantic、Uvicorn 限定 minor；成熟依赖可以使用有边界的兼容范围。
- 所有应用的直接和传递依赖最终由 lockfile 精确固定。
- 对外发布的公共库使用兼容范围，不能用应用 lockfile 限制其消费者。
- Docker 镜像在生产部署时固定版本，重要交付固定 digest；当前不提前选择。
- 模型 ID、provider preset 属于运行配置，不作为工具链版本锁定。

## 4. 当前实现条件与未验证事项

- CLI 与 contracts 校验包的 `requires-python >=3.11` 是当前包实现条件。
- CI 使用 Python 3.13 执行当前检查；它是当前 CI 已验证版本，也是已选推荐开发版本，但不是生产验证版本。
- CLI 的 Typer 等依赖以下限和 `apps/cli/uv.lock` 记录；contracts 测试依赖由 `packages/contracts/uv.lock` 固定。
- 后端内部 AST 门禁 `scripts/check_internal_architecture.py` 复用 CLI 开发环境已有的 PyYAML，只在 `ylx test` 和 CI 的 CLI 作业执行，不向 `app/backend` 增加运行时依赖。
- CI 的内部边界步骤使用 `fetch-depth: 0`，在 PR 使用 base SHA、push 使用 before SHA 做 baseline 净增长比较；`workflow_dispatch` 或无可用 before 时只执行当前扫描，不把“无 base”当作全局放行。
- `app/backend`、根 TypeScript 工作区及其 manifest/lockfile 已初始化并完成本机安装构建；真实模型验证尚未完成。
- workbench CI 在 Ubuntu 与 Windows 两个平台执行，matrix 使用 `fail-fast: false`，一个平台失败不会取消另一个平台；跨平台路径与 runtime Home SQLite 句柄由 `scripts/check_cross_platform_paths.py` 在测试入口检查（Windows 上 `with sqlite3.connect` 不关闭连接，会触发 `WinError 32`）。
- Docker、Git、部署镜像和生产版本仍未决策；Windows 本机验证不自动扩展为完整操作系统支持矩阵，`ylx doctor` 只按正式事实源校验。

## 5. 正式确定或升级一个版本时

1. 确认该技术所属模块、使用场景和版本角色。
2. 检查框架、包管理器、部署镜像、操作系统及其他依赖的兼容组合。
3. 更新实际事实源：manifest、锁文件、版本管理器、CI 或部署配置。
4. 更新模块地图、相关 Runbook 和必要的 ADR。
5. 运行受影响的构建、测试、迁移和安装验证。
6. 在模块 history 记录升级原因与验证结果；跨模块或破坏性升级进入项目 changelog。
7. 核心 runtime、数据库、框架或构建工具升级属于高风险变化，需要扩大回归范围；破坏性升级需要兼容、迁移和回滚说明。

octop-harness 或 A2UI 升级还必须验证 runtime 初始化、流式事件、checkpoint/memory、取消与 HITL、A2UI parser/renderer/Catalog 以及历史消息重放，不能只检查安装成功。

### 5.1 octop-harness 升级专项约束

- ModelConfig.thinking：Octop 1.0.14 的 thinking 不是任意 ChatRequest.configurable 私造字段。模型切换不重建，thinking 变化只局部重建目标 runtime；升级时先核验新的公开覆盖接口。
- _file_capture/_workspace：Artifact 捕获视图属于锁定版本内部实现，升级时必须重跑真实 manager + 本地 mock Provider 的文件产生、pop_file_changes、快照和下载链路。
- Workspace/Agent Home：workspace_dir、backend.root_dir 和 runtime 私有状态不得混用。Host backend 只读中转指定上下文，私有 Skills 不扫描，禁止通过扩大 root 规避路径错误。
- Memory namespace：使用稳定带前缀哈希，禁止把可能以数字开头或含连字符的 UUID 直接拼接为 SQLite 表名。
- HITL/chunk：必须覆盖 interrupt 排空、重复中断、脱敏动作快照、approve/reject/respond、tool_call_chunk 聚合和 usage 去重。
- SSE：采用慢订阅者断开 + run.reset 快照恢复，禁止 drop-oldest 后声称 seq 连续。

## 6. 版本管理器与锁文件

开发工具采用以下事实源分工：

- `mise.toml` 管理 Python、Node.js、Rust、uv 和 pnpm 的开发运行时；根 `packageManager` 声明同一份 pnpm 版本并做一致性检查。
- `mise.toml` 锁定各工具版本：Python `3.13`、Node `26` 固定 minor 并允许 patch 更新，Rust 使用 `stable` channel（当前基线 1.100，工程最低 1.90），包管理器 uv/pnpm 固定具体版本；初始化和 CI 使用 `mise install`，命令通过 `mise exec` 运行，不做全局版本切换。
- 依赖下载镜像由使用者按网络环境自行选择，项目在配置、脚本和文档中都不固定镜像源。任何镜像都只改变下载通道，不得改变锁定版本或 hash；切换镜像不需要修改仓库文件。
- `app/backend/pyproject.toml` 与 `app/backend/uv.lock` 管理本地后端依赖；`.venv` 在本机生成，不建立包含所有 Python 工具的巨型根环境。
- 根 `package.json`、`pnpm-workspace.yaml` 与 `pnpm-lock.yaml` 管理 Web 和 `packages/typescript` 的项目依赖；`node_modules` 在本机生成。
- mise、uv、pnpm、浏览器和测试缓存不属于事实源。共享脚本不得写入用户目录、盘符或机器路径；沙箱缓存覆盖只在当次进程中指定，可放入 `.local/cache`，不得复制为跨环境安装包。
- CI 与部署声明自己验证的环境，并通过一致性检查避免与上述事实源漂移。

开发和从源码使用时分别执行 `uv sync --frozen` 与 `pnpm install --frozen-lockfile`，不得在日常启动中自动升级依赖。将来的发布产物固定用户实际得到的后端依赖和已构建 Web 静态资源；用户不需要通过重新解析最新依赖来运行。

## 7. 升级与兼容

- 版本升级不默认运行无差别全量测试，按变更影响选择模块、直接调用方和关键链路。
- 安全 patch 可以更新 lockfile 后运行针对性检查；框架 minor、runtime 和协议升级需要独立评审。
- 使用有目标的升级命令，不在普通功能开发中执行全量 `uv sync --upgrade`、`pnpm update` 或自动安装最新版本。
- 数据库恢复遵循 Expand/Contract 与备份验证；发布前验证实际交付环境，而不只验证作者本机或单一 CI 版本。
