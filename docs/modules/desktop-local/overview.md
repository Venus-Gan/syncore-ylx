# 桌面本地壳总览

> 模块 ID：`desktop-local`
> 代码路径：`apps/desktop/src-tauri`、`app/scripts/run_desktop_host.py`
> 状态：开发中；Linux X11 D0 已验证
> 维护责任：个人
> 最后核对：2026-12-11
> 架构边界：[ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md)
> 设计规范：[模块设计规范](../../architecture/module-design.md)

## 1. 功能与目标

Desktop Shell 复用 `app/frontend` 构建产物和 Python Host，不实现第二套业务或数据层。当前交付仅为 D0 Linux 开发态 PoC。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| Tauri 2 原生窗口 | 已实现 | 默认 1200×800、最小 1024×640，加载同源回环 Host 页面 |
| Python Host 生命周期 | 已实现 | 动态回环端口、健康检查、同一 Child handle 幂等回收 |
| HTTP/SSE 业务复用 | 已实现 | 现有 token、bootstrap、Run 与 SSE，无桌面专属 IPC |
| Linux X11 D0 验收 | 已实现 | 真实窗口、fake Run/SSE、窗口关闭与 SIGTERM 回收 |
| 跨平台与生产交付 | 未验证 | Windows/macOS 因环境不具备顺延；打包、权限、签名与更新未实施 |

D0 要求调用方显式提供**绝对隔离数据目录**，不自动使用 `~/.syncore-ylx`；一键验收必须使用全新空目录。空库经既有 `h2_contract_apply.py --initialize-empty` 初始化；固定 fake runtime 和文件 SecretStore，不连接外部 Provider，不读取真实密钥。

## 2. 边界

- **负责**：原生窗口、WebKit 本地代理策略、Host 子进程启停、回环端口和开发态启动/验收。
- **不负责**：Conversation/Run/Provider/HITL 业务、SQLite 与迁移、第二套前端、远程 runtime 和生产发布。
- **代码归属**：Rust 壳位于 `apps/desktop/src-tauri`；Host 启动入口位于 `app/scripts/run_desktop_host.py`；操作脚本位于 `apps/desktop/scripts`。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    User["本地用户"] -->|"窗口操作"| Shell["Tauri Desktop Shell"]
    Shell -->|"启动 / 停止 / 回收"| Host["Python Host sidecar"]
    Shell -->|"HTTP / SSE（回环）"| Host
    Host -->|"既有业务与 SQLite"| Workbench["Agent 工作台"]
    Host -->|"隔离 fake runtime（仅 D0）"| Fake["Fake runtime"]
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
| fake runtime | Host → runtime adapter；仅 D0 | 不访问真实模型的 Run/SSE | 现有 runtime 配置 | D0 必需 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 本地用户 | 原生桌面工作台 | 窗口与 Host HTTP/SSE | 生命周期或 Origin 变化影响桌面启动 |
| D0 验收脚本 | 真实窗口与 Host 回收 | CLI 参数、日志、HTTP/SSE | 入口变化须同步脚本和 Runbook |

## 5. 对外接口

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| `yunlingxi-desktop` | CLI | D0 | 开发者 / Desktop Shell | [Runbook](../../runbooks/desktop-d0-linux.md) |
| Host HTTP/SSE | HTTP/SSE | v1 | Host / WebView 与验收脚本 | [工作台 OpenAPI](../../../packages/contracts/openapi/workbench-openapi.json) |
| Desktop Host 启动环境 | 进程环境注入 | D0 | Desktop Shell / Host 启动入口 | `app/scripts/run_desktop_host.py` |

### 5.1 进程内 interface 与 seam

`HostProcess` 是唯一进程资源所有者。健康检查成功后才导航窗口；停止时通过同一 `Child` handle 先发送 SIGTERM，最多等待 5 秒后 kill 并 wait，不按进程名清理其他实例。Unix 的 SIGTERM/SIGINT 通过 `signal-hook` 通知普通线程，信号处理器不执行阻塞等待。

D0 不定义公开 IPC、空 DTO 或第二套 API。Windows 进程组与 Job Object、生产 sidecar 资源闭包必须单独验收。

## 6. 数据结构与存储

| 逻辑模型 | 权威来源 | 存储位置 | 保留与敏感级别 |
| --- | --- | --- | --- |
| 工作台业务数据 | Python Host | 调用方指定的全新 D0 数据根 | D0 临时数据；迁移与恢复归 Host |
| Host token | Python Host | D0 数据根 `local-api-token`，POSIX 0600 | 不进入 URL、日志、命令行或报告 |
| Host 标准错误 | Desktop Shell | D0 数据根 `logs/desktop-host-stderr.log` | 仅启动与异常日志，不记录 token |

## 7. 内部结构与状态流转

### 7.1 内部组成

- `cli.rs`：校验仓库、绝对数据根、Workspace 与 Python 路径。
- `host.rs`：Host 创建、健康检查、日志和幂等停止。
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

Host 继续使用既有 JSONL 日志与 `operation_id/request_id/trace_id`。Rust 壳只输出脱敏启动结果；Host stderr 写入隔离数据根，避免管道阻塞。动态端口由 Shell 注入，URL 不包含 token。配置与排障见[Runbook](../../runbooks/desktop-d0-linux.md)。

## 10. 验证与操作

- Rust：`cargo fmt --check`、`cargo test`（5 项）、`cargo clippy --all-targets -- -D warnings`、`cargo build`。
- 窗口验收：`apps/desktop/scripts/verify_linux_poc.sh`。
- 信号验收：`CLOSE_MODE=signal apps/desktop/scripts/verify_linux_poc.sh`。
- 操作步骤见[Desktop D0 Linux PoC 手册](../../runbooks/desktop-d0-linux.md)。
- 未验证：Wayland、Windows/macOS、生产 sidecar、强杀/崩溃回收、原生权限、安装包、签名和 Updater。

## 11. 设计闭环核对

进程所有权、失败安全、数据根、日志和契约边界见 §5–§9；HTTP/SSE 继续由 Host 与公共契约拥有。后续跨平台或生产打包分别补接口、恢复与真实环境验证。

## 12. 历史

参见[模块历史](../../history/desktop-local/README.md)。
