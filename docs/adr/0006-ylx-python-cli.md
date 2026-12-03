# ADR-0006：使用 Python + Typer 提供 ylx 项目命令

> ID：ADR-0006  
> 状态：accepted  
> 范围：cli  
> 日期：2026-12-03  
> Supersedes：无  
> Superseded by：无

## 背景与问题

项目需要统一的项目启动、诊断、生成和测试入口，并希望直接使用 `ylx xxx`。通用任务运行器只能提供工具自己的命令名，无法形成项目专属 CLI 合约。

## 决策

在 `apps/cli` 建立 Python + Typer 应用，通过 `[project.scripts]` 注册 `ylx`。CLI 负责参数、环境检查、帮助和原生工具编排，不承载业务逻辑。首版只实现版本、帮助和 doctor；目标能力不存在时不注册空命令。

## 备选方案

`justfile` 实现任务编排较轻，但命令形式是 `just xxx`。Node CLI 与 DSH 的做法一致，但项目后端已有 Python 基线，引入 Python Typer 更直接。Shell 脚本不利于跨平台和参数测试。

## 后果

CLI 成为需要独立测试、版本和文档维护的模块。新增命令必须同步帮助、模块地图、运行手册和退出码测试；CI 在 `ylx test` 尚未实现前使用各工程原生测试命令。

## 当前架构落点

见[CLI 模块总览](../modules/cli/overview.md)、[使用手册](../runbooks/cli.md)及 `apps/cli/pyproject.toml`。

## 验证与复审

通过单元测试、隔离安装和命令 Smoke 验证。未来若命令需要独立分发或嵌入桌面端，再复审打包与安装方式。
