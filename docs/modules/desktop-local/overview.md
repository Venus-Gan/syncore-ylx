# 桌面本地壳总览

> 模块 ID：`desktop-local`
> 代码路径：`apps/desktop/src-tauri`、`app/scripts/run_desktop_host.py`
> 状态：开发中
> 维护责任：个人
> 最后核对：2026-12-11
> 目标 spec：无独立 spec；架构边界遵循 [ADR-0021](../../adr/0021-desktop-shell-python-sidecar.md) 与[总体架构](../../architecture/overview.md)。
> 设计规范：[模块设计、目录与 spec 闭环规范](../../architecture/module-design.md)

## 1. 功能与目标

桌面壳复用 `app/frontend` 构建产物和 Python Host，不实现第二套业务或数据层。当前只交付 D0 Linux 开发态 PoC。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| Tauri 2 原生窗口 | 已实现 | 默认 1200×800、最小 1024×640，加载同源回环 Host 页面 |
| Python Host 生命周期 | 已实现 | 动态回环端口、45 秒健康检查、同一 Child handle 幂等回收 |
| HTTP/SSE 业务复用 | 已实现 | 现有 token、bootstrap、Run 与 SSE，无桌面专属 IPC |
| Linux X11 D0 验收 | 已实现 | 真实窗口非空白、fake Run/SSE、窗口关闭与 SIGTERM 回收 |
| 生产安装与跨平台交付 | 规划 | Windows/macOS、打包 Python sidecar、原生权限、升级与签名未验证 |

## 2. 边界

- **负责**：原生窗口、WebKit 本地代理策略、Host 子进程启停、回环端口和开发态 PoC 启动/验收。
- **不负责**：Conversation/Run/Provider/HITL 业务、SQLite 与迁移、第二套前端页面、远程 runtime 和生产发布。
- **代码归属**：Rust 壳位于 `apps/desktop/src-tauri`；Host 启动入口位于 `app/scripts/run_desktop_host.py`；操作脚本位于 `apps/desktop/scripts`。

D0 要求调用方提供**全新绝对数据目录**。壳不会自动读写默认生产数据根 `~/.syncore-ylx`；空库只经既有 `h2_contract_apply.py --initialize-empty` 初始化。D0 固定使用隔离 fake runtime 和文件 SecretStore，不连接外部 Provider，不读取真实密钥。

## 3. 图形视图

### 3.1 模块上下文图（必需）

```mermaid
flowchart LR
    User["本地用户"] -->|"窗口操作"| Shell["Tauri Desktop Shell"]
    Shell -->|"启动 / 停止 / 回收"| Host["Python Host sidecar"]
    Shell -->|"HTTP / SSE（回环）"| Host
    Host -->|"既有业务与 SQLite"| Workbench["Agent 工作台"]
    Host -->|"隔离 fake runtime"| Fake["Fake runtime（仅 D0）"]
```

### 3.2 内部结构图（按需）

```mermaid
flowchart LR
    Main["lib.rs / main.rs"] --> CLI["启动参数与隔离目录校验"]
    Main --> Host["HostProcess 生命周期"]
    Main --> Window["Tauri 窗口与 CSP"]
    Window --> Linux["Linux WebKit NoProxy"]
    Host --> Unix["signal-hook 退出监听"]
```

### 3.3 状态机图（有持久状态或复杂生命周期时必需）

```mermaid
stateDiagram-v2
    [*] --> Starting
    Starting --> Ready: Host 健康检查通过
    Starting --> Failed: 参数、初始化、端口或超时失败
    Ready --> Stopping: 关闭窗口或收到 SIGTERM/SIGINT
    Stopping --> [*]: Host 退出；必要时超时强制终止
    Failed --> [*]: 已创建的 Host 由同一 handle 回收
```

### 3.4 时序图（按需）

```mermaid
sequenceDiagram
    participant S as Desktop Shell
    participant H as Python Host
    participant W as WebView
    S->>S: 选择动态回环端口
    S->>H: 传入隔离数据根和端口并启动
    S->>H: GET /api/health
    H-->>S: 200 OK
    S->>W: 导航至同源 Host 页面
    W->>H: token、bootstrap、Run/SSE
    S->>H: 窗口关闭或终止信号
    H-->>S: 子进程退出
```

## 4. 上下文与依赖

### 4.1 直接依赖

| 模块/外部系统 | 方向与类型 | 用途 | 接口/契约 | 必需性 |
| --- | --- | --- | --- | --- |
| `app/frontend` | 本模块 → 前端构建产物；构建时 | 复用工作台 UI | `app/frontend/dist` 及 Host 静态路由 | 必需 |
| Python Host | 本模块 → Host；运行时 | 全部业务与数据 | 既有 HTTP/SSE；无新增 IPC | 必需 |
| Tauri 2 / WebKitGTK | 本模块 → 原生运行时 | 窗口与 Linux WebView | Tauri 配置、`webkit2gtk` | Linux 必需 |
| fake runtime | Host → runtime adapter；仅 D0 | 不访问真实模型的 Run/SSE 验收 | 现有 runtime 配置 | D0 必需 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 本地用户 | 原生桌面工作台 | 窗口与 Host HTTP/SSE | 生命周期或 Origin 变化直接影响桌面启动 |
| D0 验收脚本 | 真实窗口与 Host 回收 | CLI 参数、日志、HTTP/SSE | 入口或端口输出变化须同步脚本和 Runbook |

## 5. 对外接口

| 名称 | 类型 | 版本 | 生产者/消费者 | 契约位置 |
| --- | --- | --- | --- | --- |
| `yunlingxi-desktop` | CLI | D0 | 开发者 / Desktop Shell | [Runbook](../../runbooks/desktop-d0-linux.md) |
| Host HTTP/SSE | HTTP/SSE | v1 | Host / WebView 与验收脚本 | [工作台 OpenAPI](../../../packages/contracts/openapi/workbench-openapi.json) |
| `SYNCore_DESKTOP_PORT` 等启动环境 | 进程内环境注入 | D0 | Desktop Shell / Host 启动入口 | `app/scripts/run_desktop_host.py` |

### 5.1 进程内 interface 与 seam

`HostProcess` 是唯一进程资源所有者。启动时先绑定回环地址端口 `0`，再释放并交给 Host；窗口导航只在健康检查成功后执行。关闭时通过同一 `Child` handle 先发送 SIGTERM，最多等待 5 秒后 kill 并 wait；不按进程名清理其他实例。Linux 的 SIGTERM/SIGINT 通过 `signal-hook` 通知普通线程，处理器不执行阻塞等待。

D0 不定义公开 IPC、空 DTO 或第二套 API。Windows 进程组与 Job Object、生产 sidecar 资源闭包属于新的验收工作包，不由当前 Linux 结果推导。

## 6. 数据结构与存储

| 逻辑模型 | 权威来源 | 存储位置 | Schema/迁移 | 保留与敏感级别 |
| --- | --- | --- | --- | --- |
| 工作台业务数据 | Python Host | 调用方指定的全新 D0 数据根 | Host 既有迁移；空库显式初始化 | D0 临时数据；不得默认指向生产根 |
| Host token | Python Host | D0 数据根 `local-api-token`，权限 0600 | 既有 Host 安全实现 | 不进入 URL、日志、命令行或验收报告 |
| Desktop Host 标准错误 | Desktop Shell | D0 数据根 `logs/desktop-host-stderr.log` | 非业务 Schema | 仅启动与异常日志，不记录 token |

## 7. 内部结构与状态流转

### 7.1 内部组成

- `cli.rs`：校验仓库、绝对隔离数据根、Workspace 与 Python 路径。
- `host.rs`：Host 进程创建、健康检查、日志和幂等停止。
- `lib.rs`：窗口装配、同源导航和退出事件。
- `linux_webview.rs`：只对 WebKit 本地窗口设置 `NoProxy`，避免系统代理拦截回环请求。
- `unix_signals.rs`：通过 signal-hook 在普通线程执行退出回收。

### 7.2 状态流转

失败必须在窗口可用前暴露；健康检查超时或 Host 提前退出均返回错误。停止操作幂等，重复窗口/信号事件不重复终止新进程。D0 无自身持久状态机，工作台业务状态仍归 Host。

## 8. 失败与安全边界

- Host 提前退出、45 秒健康检查超时、空库初始化失败均使启动失败，不显示伪成功窗口。
- WebKit 在导航前设置 `NoProxy`，页面、API 和 SSE 仅连接同一回环 Host；该策略不改变系统代理或 Provider 的网络配置。
- Linux 窗口 CSP 限制默认资源与连接至 `self`，禁 object、base URI 外部化和 frame ancestor；开发态验证覆盖 React 工作台和 SSE。
- D0 不是安全 Shell，不开放任意命令执行；fake runtime 结果只证明桌面传输链路，不证明真实 Provider、真实工具或生产打包。
- `SIGKILL`、宿主崩溃与断电后的孤儿回收未验收，不能以 Drop/SIGTERM 测试替代。

## 9. 可观测性与配置

Host 继续使用既有 JSONL 日志与 `operation_id/request_id/trace_id`。Rust 壳只在控制台输出启动结果和脱敏错误；Host stderr 写入隔离数据根，避免管道阻塞。动态端口由 Shell 注入，URL 不包含 token。配置入口与故障排查见[Runbook](../../runbooks/desktop-d0-linux.md)。

## 10. 验证与操作

- Rust：`cargo fmt --check`、`cargo test`（5 项）、`cargo clippy --all-targets -- -D warnings`、`cargo build`。
- 真实验收：`apps/desktop/scripts/verify_linux_poc.sh`，覆盖真实 1200×800 窗口非空白、HTTP/token/bootstrap、Run/SSE 和窗口关闭回收。
- 信号验收：`CLOSE_MODE=signal apps/desktop/scripts/verify_linux_poc.sh`，覆盖 SIGTERM 后 Host 退出。
- 操作步骤与依赖见[Desktop D0 Linux PoC 手册](../../runbooks/desktop-d0-linux.md)。
- 未验证：Wayland、Windows、macOS、生产 Python sidecar、安装包、强杀/崩溃回收、原生权限、Updater 与签名。真实 Provider 不在 D0 范围。

## 11. 设计闭环核对

所有权、进程生命周期、失败安全、数据根与日志边界见 §5–§9；HTTP/SSE 继续由 Host 与公共契约拥有。后续跨平台或生产打包必须分别补接口、恢复与真实环境验证，不能仅复用 Linux 成功结论。

## 12. 历史

参见[模块历史](../../history/desktop-local/README.md)的月度索引。
