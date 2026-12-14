# H2 专家双作用域工作区

> 阶段：H2 专家双作用域
> 状态：已完成并合入 main；当前阶段、head 与生产 revision 见[项目当前状态](../../status.md)
> 交付结论：[closeout.md](closeout.md)
> 目标与验收矩阵：[H2 spec](../../specs/local-harness/h2-expert-scopes.md)

本目录保存 H2 的执行过程材料：拆票、证据索引与收尾结论。它负责“当时怎么做、验证了什么”，不重复当前状态、目标规格或模块设计。

## 1. 范围

H2 在普通 Workspace 之外建立专家直属与 Workspace 专家实例两类作用域，并完成执行事实、组合切换、受控子调用和长期记忆边界：

- Expert CRUD、归档/恢复与直属多 Conversation。
- WorkspaceExpert 实例生命周期、版本固定、配置覆盖与显式同步。
- RunAttempt、ExecutionSnapshot、AgentInvocation 与父子调用树。
- ConversationParticipant、`next_composition`、请求级 RunComposition 与主执行者切换。
- MemoryCommit 长期记忆写入、审查、撤销与作用域隔离。
- 0018 contract 闸门后的功能迁移、备份恢复、前端入口与 H2 验收矩阵。

非目标：专家团、自动多专家互调、市场、跨 Workspace 记忆共享和平台阶段能力。

## 2. 退出标准

H2 按下列条件关闭：

1. F01–F10 的功能、迁移、前端和契约切片完成，目标矩阵见 [H2 spec §7](../../specs/local-harness/h2-expert-scopes.md#7-验收矩阵)。
2. 0018 contract、0019–0028 功能迁移、旧 0022/0024 补表和单 head 检查通过。
3. 0018 空库与真实生产只读副本升级通过；迁移前后备份、恢复演练和生产 Host/API 冒烟通过。
4. H2 11 条 Playwright 覆盖普通 Workspace、Expert 直属、参与者/切换、多 Workspace 隔离、删除、390px 与记忆深链，且无 `/profiles` 和 console/page error。
5. 后端、前端、契约、CLI、Ruff、TypeScript、构建、OpenAPI/TS 一致性和文档检查通过。
6. 最终独立总审无 P0/P1，未验证边界明确记录。

实际结论和数字见[closeout.md](closeout.md)。

## 3. 状态与入口

| 内容 | 入口 |
| --- | --- |
| 当前阶段、head、生产 revision、已验证/未验证 | [项目当前状态](../../status.md) |
| 目标规格与验收矩阵 | [H2 spec](../../specs/local-harness/h2-expert-scopes.md) |
| 迁移与恢复步骤 | [H2 迁移手册](../../runbooks/h2-expert-migration.md) |
| 证据摘要与复现命令 | [evidence/README.md](evidence/README.md) |
| 交付结论 | [closeout.md](closeout.md) |
| 合并加固、回归与 PR 集成记录 | [执行计划与接手记录](integration-plan.md) |
| 工作台历史 | [2026-12](../../history/agent-workbench/2026-12.md) |

## 4. 票

票是执行期拆分的正式副本，保留完成时的范围、依赖与勾选状态；回读时以 spec、代码、测试和[收尾结论](closeout.md)为准。

| 票 | 标题 | 状态 | 阻塞关系 |
| --- | --- | --- | --- |
| [01](tickets/01-expert-crud-direct-conversations.md) | Expert CRUD 与直属 Conversation | done | 无 |
| [02](tickets/02-workspace-expert-lifecycle.md) | WorkspaceExpert 生命周期 | done | 01 |
| [03](tickets/03-participants-next-composition.md) | 参与者与 next_composition | done | 02 |
| [04](tickets/04-run-attempts-execution-snapshots.md) | RunAttempt、ExecutionSnapshot 与 AgentInvocation | done | 01 |
| [05](tickets/05-ask-expert-invocation.md) | ask_expert 子调用 | done | 02、04 |
| [06](tickets/06-workspace-expert-main-switch.md) | WorkspaceExpert 主执行者切换 | done | 02、03、04 |
| [07](tickets/07-memory-commit.md) | MemoryCommit 与长期记忆写入 | done | 01、02 |
| [08](tickets/08-frontend-and-acceptance.md) | H2 前端与验收矩阵 | done | 01–07 |
| [09](tickets/09-run-composition.md) | 请求级 RunComposition 与 Snapshot 投影 | done | 03、04、06 |
| [10](tickets/10-final-p1-hardening.md) | H2 最终 P1 加固 | done | 01–09 |

## 5. 证据与归档

- 证据只保存摘要、结论和可复现命令，不复制大型日志、浏览器产物或数据库副本。
- 不链接 `.e2e-data`、`.scratch` 或本机绝对路径；需要重放时按 evidence 中的命令和 Runbook 执行。
- 月度变更写入[工作台历史](../../history/agent-workbench/2026-12.md)，跨模块发布摘要写入[项目变更记录](../../changelog.md)。
