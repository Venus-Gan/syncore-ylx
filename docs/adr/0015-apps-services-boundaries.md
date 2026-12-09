# ADR-0015：按交付形态与复用边界治理 apps、services 和 packages

> ID：ADR-0015  
> 状态：superseded
> 范围：repository  
> 日期：2026-12-04  
> Supersedes：无  
> Superseded by：[ADR-0023](0023-app-services-packages-boundaries.md)

## 背景与问题

仓库目前已有 `apps`、`services` 和 `packages` 三个顶层目录，但边界主要写在文档里，没有机器可检查的规则。随着本地工作台、未来桌面壳和平台服务并行演进，容易出现：

- 为了复用把服务实现放进 `packages`，导致独立部署单元重新耦合；
- 应用直接 import 服务内部模块，绕过 HTTP/Kafka 契约；
- 桌面端复制一套 Web 页面，形成两个需要同步维护的前端；
- 目录存在但没有明确“谁能依赖谁”。

参考已有的 `apps` / `services` / `packages` 三分法，但不照搬其他项目的目录内容。关键不是把目录改漂亮，而是让边界可执行。

## 决策

### 1. 三层职责

- `apps/`：用户直接运行的交付入口。一个应用可以包含前端、随应用交付的本地后端和打包脚本。
- `services/`：独立部署、独立数据和独立生命周期的运行单元。
- `packages/`：被至少两个真实消费者复用的共享资产；公共契约是特殊且必须存在的一类。

### 2. 依赖规则

```text
apps      → packages，且只能通过 HTTP/IPC/契约调用 services
services  → packages，且只能通过契约调用其他 services
packages  → packages，不反向依赖 apps 或 services
```

禁止：

- `services.*` import 另一个 `services.*` 的实现；
- `apps` import `services` 的实现；
- `packages` import `apps` 或 `services`；
- 用相对路径或深层路径绕过公开入口。

每个 Python 服务预留 `app/public.py` 作为跨服务公共入口；未列入 public 的模块视为实现细节。公共入口在服务真正实现时创建，不提前生成空文件。

### 3. apps/web 的归属

`apps/web` 是本地工作台的联合交付应用，前端在 `src`，应用内 FastAPI 在 `backend`。`apps/web/backend` 不是 `services` 下的部署单元，不能因为使用 FastAPI 就迁入 `services`。

`apps/desktop` 是桌面交付入口。`apps/desktop/frontend` 只做宿主适配、窗口生命周期和平台差异，不承载第二套业务页面；桌面壳复用 `apps/web` 的构建产物。

### 4. packages 的准入

只有在出现第二个真实消费者时才提升为 `packages`。当前不创建：

- `packages/ui`：桌面端是产物级复用，不是源码级共享；
- `packages/agent-core`：本地工作台领域仍属于 `apps/web/backend`；
- 仅为一个应用服务的“公共”库。

### 5. 契约与检查

- HTTP 以 FastAPI 为事实源，导出 OpenAPI 后生成 TypeScript；事件和 Schema 以 `packages/contracts` 为事实源。
- 生成物不接受手改。
- 新增根目录 `architecture-policy.yaml`，声明层级、禁止依赖和公开入口。
- 新增 `scripts/check_boundaries.py`，用 AST 检查 Python import，覆盖相对导入、别名和深层导入；后续再补 TypeScript 边界检查。
- 边界检查接入 `ylx test` 和 CI，与生成物一致性检查并列。

## 备选方案

- **把服务实现放 packages 供所有端 import**：短期复用方便，长期会把独立部署单元耦合成分布式单体，否决。
- **把 `apps/web/backend` 迁入 `services/api`**：会混同本地应用和平台服务生命周期，否决。
- **提前建立 `packages/ui`**：当前只有 Web 源码和桌面产物复用，没有双端源码消费者，否决。
- **只写文档、不做机器检查**：边界会随提交漂移，否决。
- **一次性引入完整架构治理框架**：当前规模不需要通用规则引擎，先用最小策略和 AST 检查，否决过度设计。

## 后果

- 目录不再只是约定，CI 能阻止跨服务实现导入和反向依赖。
- 本地应用继续拥有自己的后端，不需要为了“服务化”拆成网络服务。
- 桌面端不会复制 Web 业务页面；如果未来确实需要共享组件，再基于第二个消费者创建 `packages/ui`。
- 需要维护 `architecture-policy.yaml` 和检查脚本，规则变更必须同步测试。
- 现有代码需要一次导入扫描；当前服务仍是骨架，迁移成本较低。

## 当前架构落点

- `apps/web` 与 `apps/web/backend` 的联合交付边界见 [ADR-0011](0011-apps-web-local-workbench.md)。
- 目录职责见根目录 [README.md](../../README.md) 和[总体架构](../architecture/overview.md)。
- 本地数据、专家和 Provider 设计分别见 [ADR-0012](0012-local-data-root.md)、[ADR-0013](0013-workspace-profile-agent-home.md)、[ADR-0014](0014-provider-model-configuration.md)。
- `architecture-policy.yaml`、`scripts/check_boundaries.py` 和 `app/public.py` 是目标落点，当前尚未实现。

## 验证与复审

实施后至少验证：

- 跨服务实现 import、应用 import 服务实现、包反向依赖都会被检查脚本拒绝；
- 合法公共入口、相对导入和测试代码有正反例；
- `ylx test` 与 CI 使用同一套规则；
- 契约生成物一致性检查仍然通过；
- 桌面壳只加载 Web 构建产物，没有复制业务页面。

当出现第二个桌面前端、独立市场服务或真正的跨服务共享库时，复审 `packages` 准入和公开入口规则。
