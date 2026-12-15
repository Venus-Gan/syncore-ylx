# 架构决策记录（ADR）

ADR 记录重要架构与技术决策的背景、备选方案、选择理由和后果。它回答“为什么这样决定”，不代替总体架构、模块设计或实施历史。

## 当前有效决策

| ID | 决策 | 范围 | 状态 |
| --- | --- | --- | --- |
| [ADR-0001](0001-monorepo.md) | 使用 Monorepo 组织多语言工程与公共契约 | repository | accepted |
| [ADR-0002](0002-marketplace-modular-service.md) | 三个市场聚合为一个模块化服务 | marketplace | accepted |
| [ADR-0003](0003-shared-contracts.md) | 统一管理跨端契约并生成消费端产物 | contracts | accepted |
| [ADR-0006](0006-ylx-python-cli.md) | 使用 Python + Typer 提供 ylx 项目命令 | cli | accepted |
| [ADR-0007](0007-database-schema-evolution.md) | 数据库版本化迁移与 Expand/Contract 演进 | data | accepted |
| [ADR-0008](0008-toolchain-version-governance.md) | 统一治理工具链版本，当前条件不视为最终选型 | repository | accepted |
| [ADR-0016](0016-app-product-root.md) | 以 app 作为本地工作台产品根 | agent-workbench | accepted |
| [ADR-0019](0019-provider-sqlite-secret-reference.md) | Provider 配置进入 Host SQLite，密钥只保存引用 | agent-workbench | accepted |
| [ADR-0020](0020-conditional-a2ui-hybrid-events.md) | 条件化 A2UI 并采用混合事件持久化 | agent-workbench | accepted |
| [ADR-0021](0021-desktop-shell-python-sidecar.md) | 桌面壳复用前端与 Python sidecar | desktop | accepted |
| [ADR-0022](0022-local-jsonl-langfuse-otel.md) | 本地观测采用 JSONL、Langfuse 与可选 OTel | observability | accepted |
| [ADR-0023](0023-app-services-packages-boundaries.md) | 按 app、apps、services、packages 治理交付与复用边界 | repository | accepted |
| [ADR-0024](0024-archive-and-permanent-delete.md) | 归档与永久删除分离，永久删除仅限归档对象 | agent-workbench | accepted |
| [ADR-0025](0025-reasoning-level-adapter.md) | 以受控 adapter 实现会话级 Reasoning 档位 | agent-workbench | accepted |
| [ADR-0026](0026-provider-delete-detach-history.md) | Provider 删除解绑当前配置并保留历史 Run | agent-workbench | accepted |
| [ADR-0028](0028-workspace-run-composition-and-memory.md) | 按 RunComposition 切换执行者并彻底隔离长期记忆 | agent-workbench | accepted |
| [ADR-0029](0029-local-capability-dependency-resolution.md) | 本地能力依赖统一解析并保持市场外置 | agent-workbench、integration、marketplace | accepted |
| [ADR-0030](0030-h2-expert-naming-and-identity-migration.md) | H2 内完成 AgentProfile 到 Expert 的命名与身份迁移 | agent-workbench、data、contracts | accepted |
| [ADR-0031](0031-portable-python-staging.md) | 采用目录型便携 Python staging 验证桌面交付 | desktop | accepted |
| [ADR-0032](0032-h3-sandboxed-coding-evidence.md) | H3 采用沙箱内自主执行与分级编码证据 | agent-workbench、execution、contracts | accepted |
| [ADR-0033](0033-h4-recovery-control-evidence.md) | H4 采用门禁式显式恢复与统一控制事实 | agent-workbench、execution、contracts、observability | accepted |

## 历史与被替代决策

| ID | 决策 | 状态 | 替代者 |
| --- | --- | --- | --- |
| [ADR-0004](0004-elk-stack-logging.md) | 统一使用 ELK Stack 管理结构化日志 | superseded | [ADR-0022](0022-local-jsonl-langfuse-otel.md) |
| [ADR-0005](0005-desktop-frontend-local-backend.md) | 桌面前后端分离并通过 Tauri 统一打包 | superseded | [ADR-0021](0021-desktop-shell-python-sidecar.md) |
| [ADR-0009](0009-local-workbench-octop-runtime.md) | 本地工作台在 services/api 内嵌入 octop-harness | superseded | [ADR-0011](0011-apps-web-local-workbench.md) |
| [ADR-0010](0010-a2ui-over-http-sse.md) | Agent 富 UI 采用 A2UI 并经 HTTP 与 SSE 传输 | superseded | [ADR-0020](0020-conditional-a2ui-hybrid-events.md) |
| [ADR-0011](0011-apps-web-local-workbench.md) | 本地工作台以 apps/web 作为联合交付应用 | superseded | [ADR-0016](0016-app-product-root.md) |
| [ADR-0012](0012-local-data-root.md) | 本地工作台使用 ~/.syncore-ylx 作为应用数据根 | superseded | [ADR-0018](0018-workspace-runtime-data-layout.md) |
| [ADR-0013](0013-workspace-profile-agent-home.md) | 以 Workspace 分隔本地目录，以专家定义 AgentProfile | superseded | [ADR-0017](0017-workspace-conversation-run.md) |
| [ADR-0014](0014-provider-model-configuration.md) | 模型服务采用预设、发现与手工元数据三层配置 | superseded | [ADR-0019](0019-provider-sqlite-secret-reference.md) |
| [ADR-0015](0015-apps-services-boundaries.md) | 按交付形态与复用边界治理 apps、services 和 packages | superseded | [ADR-0023](0023-app-services-packages-boundaries.md) |
| [ADR-0017](0017-workspace-conversation-run.md) | 采用 Workspace、Conversation、Run 领域模型 | superseded | [ADR-0027](0027-expert-workspace-runtime-scopes.md) |
| [ADR-0018](0018-workspace-runtime-data-layout.md) | 保留本地数据根并按 Workspace 派生 runtime 目录 | superseded | [ADR-0027](0027-expert-workspace-runtime-scopes.md) |
| [ADR-0027](0027-expert-workspace-runtime-scopes.md) | 按 Expert 与 Workspace 划分 Agent 实例和记忆作用域 | superseded | [ADR-0028](0028-workspace-run-composition-and-memory.md) |

后续被替代的记录继续保留在这里并链接替代者，不删除历史文件。

## 编号与文件

- 编号使用四位递增数字，创建后不复用。
- 文件名为 NNNN-short-kebab-title.md，与索引中的模块 ID 或范围对应。
- 新记录使用[ADR 模板](../templates/adr.md)，状态先为 proposed；评审通过后改为 accepted。

## 生命周期规则

- accepted ADR 的语义不直接改写；决策变化时创建新 ADR。
- 新 ADR 在 Supersedes 列出同问题的旧 ADR，旧 ADR 在 Superseded by 指向新 ADR，并将状态改为 superseded。
- 新旧 ADR 必须双向链接，同时更新本索引、受影响的总体架构和模块地图。
- deprecated 表示不再推荐但未被另一决策完整替代；rejected 表示提案从未生效。
- 新决策只替代同问题、同作用域的旧决策。影响多个领域时逐项列出，不以“日期更新”自动获得覆盖权。
- 冲突未解决前不能将新提案标为 accepted。实施结果仍需通过代码、契约和模块 history 验证。

## 防止决策膨胀

只有影响系统边界、公共契约、数据所有权、安全、部署或长期协作方式的事项需要 ADR。局部实现、普通 bug 修复、文案调整和短期任务进入模块 history、changelog、Issue 或 PR，不新增 ADR。
