# ylx CLI 总览

> 模块 ID：`cli`  
> 代码路径：`apps/cli`  
> 状态：开发中  
> 维护责任：暂未指定  
> 最后核对：2026-12-14

## 1. 功能与目标

`ylx` 是项目统一的开发、调试和运维命令入口。它负责命令解析、环境检查和原生工具编排，不承载业务逻辑。

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 命令注册与帮助 | 已实现 | `ylx`、`ylx --help` |
| 版本查询 | 已实现 | `ylx --version`，版本来自安装包元数据 |
| 环境诊断 | 已实现 | `ylx doctor` 检查项目位置、工具路径并采集实际版本；不强制未决策阈值 |
| 环境初始化 | 已实现 | `ylx setup` 安装前后端锁定依赖 |
| 应用与基础设施启动 | 已实现 | `ylx dev` 联合启动 FastAPI 与 Vite |
| 契约生成 | 已实现 | `ylx generate contracts` 生成 OpenAPI 与 TypeScript 产物 |
| P0 测试编排 | 已实现 | `ylx test` 执行工作台、直接调用方、契约、交付根与后端内部 AST 检查；`--changed` 仍属 P1 |
| 提交前检查安装 | 已实现 | `ylx install-hooks` 启用仓库 `.githooks`，提交前运行跨平台静态检查 |
| 日志查询 | 规划 | `ylx logs ...`，等待日志 Schema 和查询接口 |
| 数据库状态与迁移 | 规划 | `ylx db ...`，等待各模块迁移执行器和恢复验证 |

## 2. 边界

- **负责**：命令行接口、参数校验、环境检查、退出码、调用项目原生工具。
- **不负责**：业务规则、长期状态、服务进程内部逻辑、替代 pnpm/uv/Cargo/Docker Compose。
- **Host 依赖**：CLI 只能编排 Host 进程，不得导入后端实现或启动入口。[交付根策略](../../../architecture-policy.yaml)按文件授权 Desktop 便携启动适配器：[launch.py](../../../apps/desktop/packaging/assets/launch.py) 只可导入 `contract_gate`，[staging_host.py](../../../apps/desktop/packaging/assets/staging_host.py) 只可导入 `main`。授权不含子模块，也不扩展到同目录脚本。
- **代码归属**：`apps/cli/src/syncore_ylx_cli`；测试位于 `apps/cli/tests`。

## 3. 图形视图

### 3.1 模块上下文图

```mermaid
flowchart LR
    Developer["开发者 / CI"] -->|"ylx 命令"| CLI["apps/cli<br/>Python + Typer"]
    CLI -->|"当前：PATH 检查"| Tools["uv / Node.js / pnpm / Rust / Docker / Git"]
    CLI -. "规划：任务编排" .-> Native["各工程原生命令"]
    CLI -. "规划：按影响选测" .-> Tests["模块测试与契约检查"]
```

CLI 是开发期工具，不属于客户端或服务端的运行依赖，因此不进入运行时总体架构图。

### 3.2 内部结构

```mermaid
flowchart LR
    Entry["main.py<br/>全局选项与命令注册"] --> Doctor["commands/doctor.py<br/>环境诊断"]
    Entry -. "规划" .-> Dev["dev / setup / generate / test / logs"]
```

### 3.3 状态流转

本模块无持久化内部状态。每次命令都是一次独立进程调用；后续编排长任务时另行设计取消、子进程清理和失败恢复。

## 4. 上下文与依赖

### 4.1 直接依赖

| 模块/外部系统 | 方向与类型 | 用途 | 接口/契约 | 必需性 |
| --- | --- | --- | --- | --- |
| Python ≥ 3.11（当前实现条件） | 运行时 | CLI 执行；不代表项目全局版本决策 | `pyproject.toml` | 必需 |
| Typer | Python 包依赖 | 参数、帮助和命令分发 | Typer API | 必需 |
| 本地开发工具 | 进程/PATH 依赖 | doctor 检查；后续任务编排 | 各工具 CLI | doctor 必需，其他按命令 |
| 项目根目录 | 文件系统依赖 | 定位仓库 | README + `apps/cli/pyproject.toml` | 可选；缺失时仅检查工具 |

### 4.2 直接被依赖方

| 调用方 | 使用的能力 | 接口/契约 | 变更影响 |
| --- | --- | --- | --- |
| 开发者 | 本地初始化、诊断和任务执行 | `ylx` CLI | 命令或退出码变化影响工作流 |
| CI | 统一检查入口 | `ylx` CLI | 命令变化需要同步工作流 |

## 5. 对外接口

| 名称 | 类型 | 状态 | 成功/失败语义 |
| --- | --- | --- | --- |
| `ylx --help` | CLI | 已实现 | 返回命令帮助 |
| `ylx --version` | CLI | 已实现 | 输出安装包版本 |
| `ylx doctor` | CLI | 已实现 | 工具齐全返回 0；缺少必要工具返回 1 |
| `ylx setup` | CLI | 已实现 | 逐步执行冻结依赖安装，失败返回对应退出码 |
| `ylx dev` | CLI | 已实现 | 联合启动前后端，退出时清理子进程 |
| `ylx generate contracts` | CLI | 已实现 | 调用真实生成脚本并传播失败 |
| `ylx test` | CLI | 已实现 | 执行当前 P0 最小必测集合，含交付根与后端内部 AST 门禁；`--changed`/`--all` 尚未注册 |
| `ylx install-hooks` | CLI | 已实现 | 设置 `core.hooksPath=.githooks`；缺少钩子文件时返回 1 |
| `ylx logs [operation_id]` | CLI | 规划 | 尚未注册 |
| `ylx db <action>` | CLI | 规划 | 尚未注册；迁移与恢复流程见数据库 Runbook |

命令行参数错误由 Typer 返回标准使用错误。新增命令必须同步本表、运行手册和测试。

## 6. 数据结构与存储

本模块没有权威业务数据，不操作 PostgreSQL、SQLite、Redis 或 Kafka。当前只读取文件系统路径和 PATH 工具位置；后续配置文件需要进入公共配置约定，不写入 `.local` 作为唯一事实源。

## 7. 失败与安全边界

- 找不到项目根目录时，doctor 明确提示并继续检查工具。
- 缺少必要工具时返回 1，不以成功退出掩盖环境问题。
- 子进程编排命令必须传播非零退出码，并处理取消及子进程清理。
- 不打印环境变量值、凭证或完整敏感配置。

## 8. 可观测性与配置

当前输出面向本地开发者，不远程上报日志。后续命令必须显示实际执行的步骤、失败阶段和可阅读的排障建议；调试日志不得替代统一的服务端日志 Schema。

## 9. 验证与操作

- 单元测试：版本回调、命令帮助、根目录查找、工具检查成功与缺失。
- 安装 Smoke：隔离环境安装后执行 `ylx --version` 和 `ylx --help`。
- P0 命令：`ylx setup`、`ylx dev`、`ylx generate contracts`、`ylx test`、`ylx install-hooks`；均调用真实工程命令并传播非零退出码。
- `ylx test` 启动前清理旧固定 `.pytest_tmp`，随后依次调用 `scripts/check_cross_platform_paths.py`、`scripts/verify_cross_platform_registry.py`、`scripts/check_boundaries.py` 与 `scripts/check_internal_architecture.py`；路径检查跳过本地 staging 和包缓存，拒绝项目测试中的 POSIX 绝对路径，后两者检查交付根边界、后端 layer、hard deny、重复 port 与 legacy baseline 漂移。
- [交付根检查器](../../../scripts/check_boundaries.py)扫描 Python 静态导入；按仓库相对路径跳过 `apps/desktop/dist` 和 `app/frontend/dist`，其他源码中的同名目录仍受检查。[边界回归](../../../apps/cli/tests/test_boundaries.py)使用真实策略和临时源码树验证启动授权、越界与生成目录排除。
- 后续新增命令：补参数、成功、失败和退出码测试；跨工程命令增加契约或集成测试。
- 安装、升级和排障见[CLI 使用手册](../../runbooks/cli.md)。

## 10. 历史

参见[模块历史](../../history/cli/README.md)。
