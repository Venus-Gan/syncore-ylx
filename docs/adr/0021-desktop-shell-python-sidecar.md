# ADR-0021：桌面壳复用前端与 Python sidecar

> ID：ADR-0021
> 状态：accepted
> 范围：desktop
> 日期：2026-12-06
> Supersedes：ADR-0005
> Superseded by：无

## 背景与问题

ADR-0005 让 Tauri/Rust 承担本地 SQLite 与业务后端，会在已有 Python Host 外形成第二套业务和数据层。桌面能力当前后置，但未来交付必须维持唯一业务事实源。

## 决策

1. 桌面阶段复用 app/frontend 构建产物，并将同一 Python Host 打为 sidecar。
2. Tauri 只负责窗口、原生权限、进程生命周期、安全 token 注入、崩溃回收和安装集成，不实现第二套业务或数据层。
3. Host 继续拥有 SQLite、Provider、Conversation/Run、HITL、事件与 Artifact 语义；桌面通过既有 HTTP/SSE 使用业务能力。
4. 2026-12-11 进入 Desktop D0：只初始化开发态壳与真实验收，不定义空 IPC 契约、不实施生产打包。

## 备选方案

- Rust 重写业务与数据层：原生集成直接，但迁移、双写和一致性成本最高。
- Electron 内嵌 Node 业务：可复用页面，却引入另一套 Host 技术栈。
- 独立远程 runtime：部署、认证和状态协调不符合本地单用户目标。

## 后果

- 未来需验证 Python 可执行资源闭包、Keychain 身份、sidecar 权限和跨平台签名。
- token 通过安全启动通道注入，不进入 URL、日志或事件。
- 桌面壳不复制前端业务页面，复用是构建产物级而非提前创建公共 UI 包。

## 当前架构落点

`apps/desktop/src-tauri` 已建立 D0 工程；前端复用 `app/frontend/dist`，Host 启动入口为 `app/scripts/run_desktop_host.py`。Linux X11 开发态已完成窗口、HTTP/SSE 与正常/信号退出验收；边界和复现入口见[desktop-local 总览](../modules/desktop-local/overview.md)与[D0 手册](../runbooks/desktop-d0-linux.md)。

## 验证与复审

Linux D0 已验证开发态 Host 启动/关闭、token 与 SSE。崩溃强杀回收、原生权限、生产 sidecar、升级、签名和 Windows/macOS 仍须分别验证。只有出现独立桌面业务需求时才复审边界。
