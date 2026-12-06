# 架构决策记录（ADR）

ADR 记录重要架构与技术决策的背景、备选方案、选择理由和后果。它回答“为什么这样决定”，不代替总体架构、模块设计或实施历史。

## 当前有效决策

| ID | 决策 | 范围 | 状态 |
| --- | --- | --- | --- |
| [ADR-0001](0001-monorepo.md) | 使用 Monorepo 组织多语言工程与公共契约 | repository | accepted |
| [ADR-0002](0002-marketplace-modular-service.md) | 三个市场聚合为一个模块化服务 | marketplace | accepted |
| [ADR-0003](0003-shared-contracts.md) | 统一管理跨端契约并生成消费端产物 | contracts | accepted |
| [ADR-0004](0004-elk-stack-logging.md) | 统一使用 ELK Stack 管理结构化日志 | observability | accepted |
| [ADR-0005](0005-desktop-frontend-local-backend.md) | 桌面前后端分离并通过 Tauri 统一打包 | desktop | accepted |
| [ADR-0006](0006-ylx-python-cli.md) | 使用 Python + Typer 提供 `ylx` 项目命令 | cli | accepted |
| [ADR-0007](0007-database-schema-evolution.md) | 数据库版本化迁移与 Expand/Contract 演进 | data | accepted |
| [ADR-0008](0008-toolchain-version-governance.md) | 统一治理工具链版本，当前条件不视为最终选型 | repository | accepted |
| [ADR-0010](0010-a2ui-over-http-sse.md) | Agent 富 UI 采用 A2UI 并经 HTTP 与 SSE 传输 | agent-workbench | accepted |
| [ADR-0011](0011-apps-web-local-workbench.md) | 本地工作台以 `apps/web` 作为联合交付应用 | agent-workbench | accepted |
| [ADR-0012](0012-local-data-root.md) | 本地工作台使用 `~/.syncore-ylx` 作为应用数据根 | agent-workbench | accepted |
| [ADR-0013](0013-workspace-profile-agent-home.md) | 以 Workspace 分隔本地目录，以专家定义 AgentProfile | agent-workbench | accepted |
| [ADR-0014](0014-provider-model-configuration.md) | 模型服务采用预设、发现与手工元数据三层配置 | agent-workbench | accepted |
| [ADR-0015](0015-apps-services-boundaries.md) | 按交付形态与复用边界治理 apps、services 和 packages | repository | accepted |

## 历史与被替代决策

| ID | 决策 | 状态 | 替代者 |
| --- | --- | --- | --- |
| [ADR-0009](0009-local-workbench-octop-runtime.md) | 本地工作台在 `services/api` 的 FastAPI 进程内嵌入 octop-harness | superseded | [ADR-0011](0011-apps-web-local-workbench.md) |

后续被替代的记录继续保留在这里并链接替代者，不删除历史文件。

## 编号与文件

- 编号使用四位递增数字，创建后不复用。
- 文件名为 `NNNN-short-kebab-title.md`，与索引中的模块 ID 或范围对应。
- 新记录使用[ADR 模板](../templates/adr.md)，状态先为 `proposed`；评审通过后改为 `accepted`。

## 生命周期规则

- `accepted` ADR 的语义不直接改写；决策变化时创建新 ADR。
- 新 ADR 在 `Supersedes` 列出同问题的旧 ADR，旧 ADR 在 `Superseded by` 指向新 ADR，并将状态改为 `superseded`。
- 新旧 ADR 必须双向链接，同时更新本索引、受影响的总体架构和模块地图。
- `deprecated` 表示不再推荐但未被另一决策完整替代；`rejected` 表示提案从未生效。
- 新决策只替代同问题、同作用域的旧决策。影响多个领域时逐项列出，不以“日期更新”自动获得覆盖权。
- 冲突未解决前不能将新提案标为 `accepted`。实施结果仍需通过代码、契约和模块 history 验证。

## 防止决策膨胀

只有影响系统边界、公共契约、数据所有权、安全、部署或长期协作方式的事项需要 ADR。局部实现、普通 bug 修复、文案调整和短期任务进入模块 history、changelog、Issue 或 PR，不新增 ADR。
