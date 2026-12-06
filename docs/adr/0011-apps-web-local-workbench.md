# ADR-0011：本地工作台以 apps/web 作为联合交付应用

> ID：ADR-0011
> 状态：superseded
> 范围：agent-workbench
> 日期：2026-12-03
> Supersedes：ADR-0009
> Superseded by：[ADR-0016](0016-app-product-root.md)

## 背景与问题

ADR-0009 将本地工作台后端放入 `services/api`，当时尚未明确本地后端与 Web 的交付关系。后续确认两者将作为同一个本地应用联合开发、构建和交付，而 `services/api` 需要保留给未来平台层服务。继续共用该目录会混淆本地应用与平台服务的生命周期。

仓库已有未初始化的 `apps/web` 骨架，因此还需要避免为同一产品再增加并列应用目录或过早设计后端包层级。

## 决策

1. 直接改造现有 `apps/web`，使其成为本地 Agent 工作台的完整应用目录：React 前端继续位于 `apps/web/src`，本地 FastAPI 后端位于 `apps/web/backend`。
2. 后端使用自己的 `apps/web/backend/pyproject.toml` 与 `uv.lock`；前端继续纳入根 pnpm 工作区。`apps/web/scripts` 承载联合开发、构建和未来打包入口。
3. 后端源码根为 `apps/web/backend/src`。初期以扁平模块为主，职责明确的 HTTP/SSE 入口可以划为 `api/` 包；不预设 `agent_workbench` 包，其他子包在功能增多后按实际职责划分。
4. 保留单 FastAPI 进程内嵌一个 `HarnessAgentManager`、应用 SQLite 与 octop 状态分离、每 Conversation 单活动 Run 等运行决策，但 runtime 位于 `apps/web/backend`，不再依赖 `services/api`。
5. `services/api` 只承担未来平台层 FastAPI 服务。当前工作台不向其中添加代码，也不新增 `apps/agent-workbench` 或 `apps/frontend`、`apps/backend` 顶层目录。
6. 后续桌面壳复用 `apps/web` 的前端产物和本地后端；桌面打包仍不属于当前阶段。

## 备选方案

- **继续使用 `services/api`**：会混合同为 FastAPI 但交付边界不同的本地应用与平台服务，不符合独立演进要求。
- **新增 `apps/agent-workbench`**：可以表达应用边界，但现有 `apps/web` 尚无实现，再建并列目录只会增加命名和迁移成本。
- **使用 `apps/frontend` 与 `apps/backend`**：会把同一应用拆成两个顶层条目，不能清楚表达联合交付关系。

## 后果

- 本地工作台的代码、依赖和联合脚本具有明确的单一归属，平台服务不被提前耦合。
- `apps/web` 的名称将表示 Web 形态的完整工作台应用，而不仅是纯前端；如未来名称造成实际理解障碍，再单独评估目录改名。
- 后端初期保持扁平结构，公共抽象和子包由真实复杂度驱动，不以预设目录代替模块设计。
- ADR-0009 的进程与数据原则由本决策保留，其 `services/api` 目录与交付边界被替代。

## 当前架构落点

- [Agent 工作台总览](../modules/agent-workbench/overview.md)记录 `apps/web` 内的结构；初始为规划，P0 已实现，当前状态以模块索引为准。
- [总体架构](../architecture/overview.md)和[工具链版本治理](../architecture/toolchain-versioning.md)使用 `apps/web/backend` 作为后端事实源位置。
- 未来平台服务边界仍由 `services/api` 承担，当前没有实现或依赖关系。

## 验证与复审

工程初始化后需要验证前后端联合安装、开发启动、静态资源构建和后端关闭流程；形成首个发布产物时验证用户无需访问 `services/api` 即可运行完整工作台。出现新的独立客户端或交付单元时复审目录命名与复用方式。

### 发布形态的前瞻约束（开发期不实现）

当前处于开发期，不实现打包；但后续形成发布产物时应满足：自带 Python 运行时与 `apps/web/backend/uv.lock` 锁定的依赖，内置已构建 Web 静态资源，用户安装后无需自行安装 Python、uv 或 pnpm。开发期代码应避免依赖仓库根路径：数据根目录、静态资源位置和 Agent Home 应在安装期由外壳或配置注入（开发期可继续使用仓库内默认路径）。该约束用于避免未来打包时重构路径逻辑，具体打包技术与发布顺序留待后续决策。
