# H2 原交付收尾记录

> 阶段：H2 专家双作用域
> 原验收日期：2026-12-10
> 适用范围：仅限当次验收。当前阶段与生产 revision 见[项目当前状态](../../status.md)
> 目标与验收矩阵：[H2 spec](../../specs/local-harness/h2-expert-scopes.md)

## 1. 原交付结论与复核

2026-12-10 的验收覆盖 H2 功能、迁移和前端入口。普通 Workspace、Expert 直属和 WorkspaceExpert 三个作用域拥有独立的 Conversation/Run 所有权、运行 Home、checkpoint 和记忆边界；专家可在无活动 Run 时进入下一 Attempt 的主执行者位置，请求级组合在 Run 准入时冻结；长期记忆只能通过应用层 MemoryCommit 写入。

当次独立总审记录为 PASS、P0/P1=0，仅适用于当时的矩阵。团队编排、真实外部 Provider 和 Windows/macOS 均未纳入该结论。

2026-12-14 复核发现，F02 的实例覆盖掩盖了定义变化。未显式同步的实例仍显示 V1，主执行者和 `ask_expert` 却可能读到 V2 提示词。原验收只能证明版本号保留。后续回归已核对两条路径在显式同步前后的实际执行配置，详见[工作台历史](../../history/agent-workbench/2026-12.md)。

2026-12-14 按[集成计划](integration-plan.md)补验了 Linux staging 隔离、Desktop 启动入口的导入边界与结构化日志。复验和独立复审结果见[分轮证据](evidence/README.md)。下文保留原验收数字和当时的验证边界。

## 2. 原交付范围

| 切片 | 交付 |
| --- | --- |
| F01 | Expert CRUD、归档/恢复、直属多 Conversation、0018 后功能迁移启动策略 |
| F02 | WorkspaceExpert 实例、记录 revision、受控 Home、配置覆盖、同步、归档与删除 |
| F03 | ConversationParticipant、`next_composition` 草稿、活动 Run 冲突与组合摘要 |
| F04 | RunAttempt、ExecutionSnapshot、AgentInvocation、`attempt_id` 执行关联与历史回填 |
| F05 | 受控 `ask_expert`、调用树、父子取消结算、超时与未知副作用语义 |
| F06 | WorkspaceExpert 直接主执行者切换、独立 runtime 与 Workspace 共享记忆 |
| F07 | MemoryCommit 写入、来源链、审查/撤销/删除与 Expert/Workspace 隔离 |
| F08 | 设置页/检查器整合、11 条隔离数据根 Playwright 与验收矩阵 |
| F09 | 请求级 RunComposition、Snapshot 参与者投影、组合事件与历史冻结 |
| F10 | Snapshot prompt/hash 冻结、WorkspaceExpert 活动 Run 守卫、Expert 删除与来源解耦 |

迁移链覆盖 0018 contract、0019–0028 功能迁移和旧 0022/0024 补表。目标设计见 [ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md) 与 [ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 3. 当次验证数字

- 后端 493 项、前端 145 项、公共契约 28 项、CLI 86 项通过。
- Playwright 42 passed / 1 skipped（视觉快照按设计跳过）；H2 验收 11 条全部通过，auto fixture 断言无 `/profiles` 与 console/page error。
- Ruff check/format、TypeScript、Vite 构建、OpenAPI/TS 零漂移、文档/UI/交付边界/内部架构检查通过。
- 0018 空库与真实生产只读副本升级到 0028；旧 0022/0024 补表、单 head、迁移前后备份与恢复演练通过。
- 生产数据库 integrity 通过、外键违规 0；历史 Snapshot prompt 已回填（35405 字符，hash 64）。

证据摘要和复现命令见[evidence/README.md](evidence/README.md)；逐条变更见[工作台历史](../../history/agent-workbench/2026-12.md)。

## 4. 当次生产升级与备份

1. 停写并确认无活动 Run，记录迁移前 schema、表计数、运行身份映射和 Home hash。
2. 对真实生产数据根做整根备份，并备份显式 checkpoint。
3. 在真实生产只读副本上执行 0018→0028 冷迁移、旧分支补表和单 head 检查。
4. 证据闸门通过后升级生产数据根；随后执行正常 Host/API 冒烟。
5. 创建升级后的整根备份和带 checkpoint 的数据库基线，保留迁移前备份作为唯一回退点。

生产升级不自动替换数据根，不自动回滚。操作入口、失败停止规则和恢复步骤见[H2 迁移手册](../../runbooks/h2-expert-migration.md)与[数据库迁移与恢复手册](../../runbooks/database-migrations.md)。

## 5. 当次未验证边界

- 真实外部 Provider 未在最终矩阵重新验证。
- Windows 与 macOS 未验证，最终验证环境为 Linux。
- 团队编排未实现、未验收。
- 后端全量与 Playwright 串行通过；并行执行曾出现一次 `expert_runtime_init_failed`，串行未复现，保留为环境并发风险。

## 6. 后续入口

- 当前阶段与版本：[项目当前状态](../../status.md)
- 未来方向：[本地 Harness 路线](../../roadmap.md)
- 模块设计：[Agent 工作台总览](../../modules/agent-workbench/overview.md)
- 执行材料：[H2 工作区](index.md)
