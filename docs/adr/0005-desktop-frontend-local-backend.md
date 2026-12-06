# ADR-0005：桌面前后端分离并通过 Tauri 统一打包

> ID：ADR-0005  
> 状态：superseded
> 范围：desktop  
> 日期：2026-12-03  
> Supersedes：无  
> Superseded by：[ADR-0021](0021-desktop-shell-python-sidecar.md)

## 背景与问题

桌面客户端同时需要 React 页面和本地系统能力。前后端混合会增加维护与测试难度，部署为两个网络服务又违背桌面应用的交付方式。

## 决策

使用 `apps/desktop/frontend` 承载 React + TypeScript，使用 `apps/desktop/src-tauri` 承载 Tauri 2 + Rust、本地 SQLite 和系统权限。两端通过公共 IPC 契约交互，分别开发和测试，最终统一打包为一个安装产物。

## 备选方案

仅使用 Web 技术无法完整覆盖本地系统边界；让两端分别作为网络服务运行会增加不必要的部署与安全复杂度。

## 后果

需要维护 IPC 契约、Tauri 权限、本地数据库迁移及联合构建流程。前后端分离是源码和测试边界，不代表运行时必须拆成两个网络服务。

## 当前架构落点

见[总体架构的桌面客户端](../architecture/overview.md)及 `apps/desktop` 目录。

## 验证与复审

首个 IPC 命令实现时同时验证参数、返回值、权限和错误结构，并通过桌面安装产物验证联合构建。
