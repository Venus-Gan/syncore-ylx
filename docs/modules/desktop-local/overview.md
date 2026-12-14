# 桌面本地壳总览

> 模块 ID：`desktop-local`
> 代码路径：`apps/desktop/src-tauri`、`apps/desktop/packaging`、`apps/desktop/scripts`、`app/scripts/run_desktop_host.py`
> 状态：开发中，验收范围见[项目当前状态](../../status.md)
> 维护责任：个人
> 最后核对：2026-12-14
> 架构边界：[ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md)
> 设计规范：[模块设计规范](../../architecture/module-design.md)

## 1. 功能与目标

Desktop Shell 复用 `app/frontend` 构建产物和 Python Host，不实现第二套业务或数据层。Linux X11 D0 验证窗口与进程生命周期，Linux x86_64 staging 单独验证便携 Host。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| Tauri 2 原生窗口 | 已实现 | 默认 1200×800、最小 1024×640，加载同源回环 Host 页面 |
| Python Host 生命周期 | 已实现 | 动态回环端口、健康检查、同一 Child handle 幂等回收 |
| HTTP/SSE 业务复用 | 已实现 | 现有 token、bootstrap、Run 与 SSE，无桌面专属 IPC |
| Linux X11 D0 验收 | 已实现 | 真实窗口、fake Run/SSE、窗口关闭与 SIGTERM 回收 |
| Linux staging spike | 开发中 | 便携 CPython、冻结依赖、重定位 Host、写入隔离和 fake Run/SSE |
| 跨平台与生产交付 | 未验证 | Windows/macOS 因环境不具备顺延；Tauri bundle、权限、签名与更新未实施。正式 sidecar 和清单验收目标见 [H8](../../specs/local-harness/h8-local-delivery.md) |

D0 要求调用方显式提供**绝对隔离数据目录**，不自动使用 `~/.syncore-ylx`；一键验收必须使用全新空目录。空库经既有 `h2_contract_apply.py --initialize-empty` 初始化；固定 fake runtime 和文件 SecretStore，不连接外部 Provider，不读取真实密钥。

## 2. 边界

- **负责**：原生窗口、WebKit 本地代理策略、Host 子进程启停、回环端口和开发态启动/验收。
- **不负责**：Conversation/Run/Provider/HITL 业务、SQLite 与迁移、第二套前端、远程 runtime 和生产发布。
- **代码归属**：Rust 壳位于 `apps/desktop/src-tauri`；D0 Host 启动入口位于 `app/scripts/run_desktop_host.py`；操作脚本位于 `apps/desktop/scripts`；Linux staging 锁与便携入口位于 `apps/desktop/packaging`。桌面前端只复用 `app/frontend` 构建产物，不保留独立空工程。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    User["本地用户"] -->|"窗口操作"| Shell["Tauri Desktop Shell"]
    Shell -->|"启动 / 停止 / 回收"| Host["Python Host sidecar"]
    Shell -->|"HTTP / SSE（回环）"| Host
    Host -->|"既有业务与 SQLite"| Workbench["Agent 工作台"]
    Launcher["Linux staging 便携入口"] -->|"重定位启动，不经 Tauri"| Host
    Host -->|"D0 与 staging 验收"| Fake["Fake runtime"]
```

### 3.2 状态机图

```mermaid
stateDiagram-v2
    [*] --> Starting
    Starting --> Ready: Host 健康检查通过
    Starting --> Failed: 参数、初始化或启动失败
    Ready --> Stopping: 关闭窗口或收到终止信号
    Stopping --> [*]: Host 退出；必要时超时强制终止
    Failed --> [*]: 已创建的 Host 由同一 handle 回收
```

### 3.3 内部结构与时序图

本模块组件较少，§7 的组成和生命周期足以表达，不另画重复图。

## 4. 上下文与依赖

### 4.1 直接依赖

| 模块/外部系统 | 方向与类型 | 用途 | 接口/契约 | 必需性 |
| --- | --- | --- | --- | --- |
| `app/frontend` | 本模块 → 构建产物；构建时 | 复用工作台 UI | `app/frontend/dist` 与 Host 静态路由 | 必需 |
| Python Host | 本模块 → Host；运行时 | 全部业务与数据 | 既有 HTTP/SSE；无新增 IPC | 必需 |
| Tauri 2 / WebKitGTK | 本模块 → 原生运行时 | 窗口与 Linux WebView | Tauri 配置、`webkit2gtk` | Linux 必需 |
| fake runtime | Host → runtime adapter | 不访问真实模型的 Run/SSE | 现有 runtime 配置 | 两条验收路径均必需 |
| PBS CPython 与冻结依赖 | 便携入口 → 随包解释器与依赖 | 独立启动 Host | [运行时锁](../../../apps/desktop/packaging/runtime-lock.json) | staging 必需 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 本地用户 | 原生桌面工作台 | 窗口与 Host HTTP/SSE | 生命周期或 Origin 变化影响桌面启动 |
| D0 验收脚本 | 真实窗口与 Host 回收 | CLI 参数、日志、HTTP/SSE | 入口变化须同步脚本和 Runbook |
| staging 验收脚本 | 重定位启动和写入隔离 | 便携入口、日志、HTTP/SSE | 构建布局和启动参数变化须同步完整安装树验收 |

### 4.3 staging 资源边界

[重定位验收](../../../apps/desktop/scripts/verify_linux_staging.sh)在初始化前检查副本的[清单与构建输入](../../../apps/desktop/packaging/README.md#清单与安装树)，再对照同一副本的初始快照检查初始化和退出后的完整安装树。

源码树不重排为安装树。构建脚本将 Host `src`、迁移、独立 Host 入口、前端 dist 和便携 Python 映射为 `host/`、`web/`、`portable/` 三类资源。`Settings.web_dist` 允许 Host 从显式目录提供页面，开发态未配置时仍使用 `app/frontend/dist`。

空库初始化与正常启动共用 `portable/launch.sh`，首个解释器通过 `-I -X "pycache_prefix=$SYNCore_DATA_DIR/cache/pyc"` 隔离 Python 环境与字节码。`launch.py` 在隔离根内新建临时工作目录，显式指定 `workbench.db`，再通过 `site.addsitedir` 加载冻结依赖。调用目录或数据根的 `.env` 不参与 Host 配置。

[架构策略](../../../architecture-policy.yaml)仅授权 `launch.py` 导入 `contract_gate`、`staging_host.py` 导入 `main`。CLI 和深层导入不继承授权。生成目录按仓库相对路径排除，同名源码目录仍扫描。该布局的适用范围见 [ADR-0031](../../adr/0031-portable-python-staging.md)。

## 5. 对外接口

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| `yunlingxi-desktop` | CLI | D0 | 开发者 / Desktop Shell | [Runbook](../../runbooks/desktop-d0-linux.md) |
| Host HTTP/SSE | HTTP/SSE | v1 | Host / WebView 与验收脚本 | [工作台 OpenAPI](../../../packages/contracts/openapi/workbench-openapi.json) |
| `portable/launch.sh` | 进程入口 | Linux staging | 验收脚本 / 便携 Host | [打包说明](../../../apps/desktop/packaging/README.md) |
| Desktop Host 启动环境 | 进程环境注入 | D0 | Desktop Shell / Host 启动入口 | `app/scripts/run_desktop_host.py` |
| `SYNCore_WEB_DIST` | Host 配置 | 当前 | 调用方 / FastAPI 静态路由 | `app/backend/src/config.py`；可选，默认保持开发路径 |

### 5.1 进程内 interface 与 seam

D0 中的 `HostProcess` 独占 Host 子进程。健康检查成功后才导航窗口；停止时通过同一 `Child` handle 先发送 SIGTERM，最多等待 5 秒后 kill 并 wait，不按进程名清理其他实例。Unix 的 SIGTERM/SIGINT 通过 `signal-hook` 通知普通线程，信号处理器不执行阻塞等待。

D0 不定义公开 IPC、空 DTO 或第二套 API。Windows 进程组与 Job Object、生产 sidecar 资源闭包必须单独验收。

## 6. 数据结构与存储

| 逻辑模型 | 权威来源 | 存储位置 | 保留与敏感级别 |
| --- | --- | --- | --- |
| 工作台业务数据 | Python Host | 各自隔离根的 `workbench.db` | 验收临时数据，迁移与恢复归 Host |
| Host token | Python Host | 各自隔离根的 `local-api-token`，POSIX 0600 | 不进入 URL、日志、命令行或报告 |
| 壳生命周期 | Rust Shell | D0 隔离根 `logs/desktop.jsonl` | 仅本次启动，不另存 Host stderr |
| HTTP 与 Run 日志 | Python Host | 两条验收路径各自隔离根的 `logs/workbench.jsonl` | 10 MiB 轮转，最多 5 个备份 |

## 7. 内部结构与状态流转

### 7.1 内部组成

- `cli.rs`：校验仓库、绝对数据根、Workspace 与 Python 路径。
- `host.rs` 负责 Host 创建、健康检查和幂等停止。
- `desktop_log.rs` 负责生命周期事件、独占写入和启动关联标识。
- `lib.rs`：窗口装配、同源导航和退出事件。
- `linux_webview.rs`：只对 WebKit 本地窗口设置 `NoProxy`。
- `unix_signals.rs`：在普通线程执行退出回收。

### 7.2 状态流转

参数、初始化或健康检查失败均在窗口可用前暴露。停止操作幂等，重复窗口/信号事件不会误终止其他进程。D0 无自身持久状态，工作台状态仍归 Host。

## 8. 失败与安全边界

- Host 提前退出、45 秒健康检查超时或空库初始化失败均使启动失败。
- WebKit 在导航前设置 `NoProxy`，页面、API 和 SSE 仅连接同一回环 Host；不改变系统代理或 Provider 网络配置。
- Linux CSP 限制资源与连接至 `self`，禁 object、外部 base URI 和 frame ancestor；已覆盖 React 工作台和 SSE。
- D0 不是安全 Shell，不开放任意命令执行；fake runtime 不证明真实 Provider、工具执行或生产打包。
- SIGKILL、宿主崩溃与断电后的孤儿回收未验收。

## 9. 可观测性与配置

[总体架构 §9](../../architecture/overview.md#91-桌面开发与便携验收日志)规定日志所有者、权限与保留策略。D0 的 `desktop.host.ready` 在 `context.port` 中给出回环端口，通过 `operation_id`、`request_id`、`trace_id` 与 Host 探活记录关联。Shell 收到退出信号产生的 `desktop.host.cancelled` 与业务 Run 取消分开核对。staging 独立启动 Host，不产生 Shell 生命周期日志。

[共享验收脚本](../../../apps/desktop/scripts/check_host.mjs)通过 HTTP/SSE 触发成功、失败和取消。同一 Run 的创建、订阅、取消和回读共用 `operation_id` 和 `trace_id`，每个请求都有独立的 `request_id`。脚本在 SSE 收到 `run.started` 后才请求取消，持续读取至终态并回读 Run。

| Host 日志事件 | 请求归属 |
| --- | --- |
| `run.cancel_requested`、`run.cancel_timeout` | 关联取消请求。在宽限期内结束时无需超时事件，实际超时须有 `WARN` 告警 |
| `run.cancelled` | 关联原执行请求。等待审批时取消仍沿用进入审批的执行请求。找不到执行来源时省略 `request_id` 和 `trace_id`，保留可用的操作、会话、Run 和 Attempt 标识 |

[日志检查器](../../../apps/desktop/scripts/check_logs.py)先校验运行中的 Host，再在退出后用同一轮关联值和敏感标记复扫全部 JSONL，含轮转文件。检查 Envelope、请求与 Run 关联、文件权限、保留上限和脱敏，核对 `workbench.stopping` 恰好一次。D0 还核对 Shell 生命周期和探活，staging 拒绝 Shell 日志。两条路径均检查各自捕获的控制台输出，验收报告不保存 token 或正文标记。

## 10. 验证与操作

- 在 `apps/desktop/src-tauri` 通过 `mise exec --` 分别执行 `cargo fmt --check`、`cargo test`、`cargo clippy --all-targets -- -D warnings` 和 `cargo build`。
- [D0 Linux 手册](../../runbooks/desktop-d0-linux.md)覆盖窗口关闭与信号两条真实 X11 路径。[便携 staging 手册](../../runbooks/desktop-linux-staging.md)覆盖完整构建、重定位和包含字节码的安装树比较。
- 从仓库根执行下列回归，分别检查桌面日志验收、[Host 取消与审批关联](../../../app/backend/tests/test_host_logging.py)、[日志过滤与轮转](../../../app/backend/tests/test_logging.py)及打包清单与导入。后端的 `test_cancel_timeout_correlates_cancel_and_executor_requests` 使用阻塞 runtime 稳定触发超时。

```bash
mise exec uv@0.13.9 python@3.13 node@26 -- node --test apps/desktop/scripts/test_host_logs.mjs
mise exec uv@0.13.9 python@3.13 -- uv run --directory app/backend --no-sync --frozen pytest tests/test_host_logging.py tests/test_logging.py
mise exec uv@0.13.9 python@3.13 -- uv run --project app/backend --no-sync --frozen pytest apps/desktop/packaging
```

## 11. 设计闭环核对

进程所有权、失败安全、数据根、日志和契约边界见 §5–§9；HTTP/SSE 继续由 Host 与公共契约拥有。后续跨平台或生产打包分别补接口、恢复与真实环境验证。

## 12. 历史

参见[模块历史](../../history/desktop-local/README.md)。
