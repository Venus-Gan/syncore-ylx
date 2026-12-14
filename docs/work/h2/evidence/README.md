# H2 证据索引

本文件索引 H2 的关键验证证据，只记录结论、日期、复现入口和边界。大型日志、截图、数据库副本和浏览器运行目录留在本机临时位置，不进入仓库，也不从文档直接链接。

当前状态、head 和生产 revision 见[项目当前状态](../../../status.md)；完整执行记录见[工作台历史](../../../history/agent-workbench/2026-12.md)；交付结论见[H2 收尾](../closeout.md)。

## 1. 证据总表

| 证据 | 日期 | 结论 | 复现/回读入口 |
| --- | --- | --- | --- |
| H2 功能矩阵 | 2026-12-10 | F01–F10 全部完成；最终独立总审 PASS，P0/P1=0 | [H2 spec §7](../../../specs/local-harness/h2-expert-scopes.md#7-验收矩阵)、[工作台历史](../../../history/agent-workbench/2026-12.md) |
| 冷迁移 | 2026-12-10 | 0018 空库与真实生产只读副本升级到 0028；旧 0022/0024 补表、单 head | [迁移手册 §20](../../../runbooks/h2-expert-migration.md#20-0028-snapshot-prompt-冻结与-expert-生命周期加固) |
| 备份与恢复 | 2026-12-10 | 迁移前整根备份、迁移后整根备份和带 checkpoint 的数据库基线；恢复演练 integrity 通过、外键 0 | [迁移手册 §3、§11、§20](../../../runbooks/h2-expert-migration.md) |
| 生产升级与冒烟 | 2026-12-10 | 生产数据根从 0018 升级到 0028；正常 Host/API 冒烟通过；3 Workspace / 4 Conversation / 1 Run / 1 Message，0 用户 Expert / 0 Artifact | [状态](../../../status.md)、[工作台历史](../../../history/agent-workbench/2026-12.md) |
| H2 Playwright | 2026-12-10 | 11 条 H2 用例通过，auto fixture 断言无 `/profiles`、console/page error=0；覆盖组合冻结、多 Workspace checkpoint、活动 Run 409、MemoryCommit owner 隔离、删除与 390px/记忆深链 | [验收 Runbook](../../../runbooks/agent-workbench-acceptance.md)、[H2 迁移手册 §20.3](../../../runbooks/h2-expert-migration.md#203-验证入口) |
| 全量门禁 | 2026-12-10 | 后端 493、前端 145、Playwright 42 passed / 1 skipped、契约 28、CLI 86；Ruff、tsc、Vite build、OpenAPI/TS 零漂移、文档/UI/边界/内部架构通过 | [工作台历史](../../../history/agent-workbench/2026-12.md)、[收尾](../closeout.md) |
| 合并前加固首轮 | 2026-12-14 | Linux x86_64 工作树完成版本固定、合成恢复、便携包与 D0 首轮验收。首轮后端 535 通过，Playwright 42 通过、1 条件跳过 | [分轮证据与命令](integration-2026-12-14.md)、[集成计划](../integration-plan.md) |
| 合并前加固最终复验 | 2026-12-14 | 独立复审与第三人核对 9/9 已解决，未决 P0/P1 为 0。后端 540 通过，Playwright 同库时 2 失败，纠正环境后 42 通过、1 条件跳过。D0 两种退出方式和重建后 staging 14 项通过 | [最终复验及失败分析](integration-2026-12-14.md#最终复验)、[交付边界与后续操作](../integration-plan.md#最终复验) |

## 2. 可复现命令

以下命令从仓库根目录执行，用于重新建立对应层次的证据；它们不替代真实生产数据根上的受控迁移。

```bash
# 文档检查（本仓库文档 CI 使用同一入口）
python3 scripts/check_docs.py

# 后端、契约、CLI、前端
mise exec -- uv run --directory app/backend --no-sync --frozen pytest
mise exec -- uv run --directory packages/contracts --group dev pytest
mise exec -- uv run --directory apps/cli --extra dev pytest
mise exec -- pnpm --filter @syncore-ylx/web test

# 后端结束后再运行浏览器验收。避免上层导出 SYNCORE_DATABASE_URL，以便恢复 Host 单独选库
# 全量验收移除单文件参数，报告使用 --reporter=list,json
mise exec -- pnpm --filter @syncore-ylx/web exec playwright test tests/e2e/h2-acceptance.spec.ts --reporter=list
```

冷迁移、受控 contract、备份和恢复不是普通测试命令，必须按[H2 迁移手册](../../../runbooks/h2-expert-migration.md)的停写、证据闸门、目标目录和失败停止规则执行；不得用测试夹具结果冒充真实生产迁移。

## 3. 证据边界

- 生产只读副本用于验证迁移，不在真实生产库上直接试错；任何失败都停止并保留原库。
- 备份包含 Host DB 和显式 checkpoint，不包含完整 Agent Home、Artifact 文件或凭据；恢复只创建新目录，不自动替换当前数据根。
- 真实外部 Provider、Windows/macOS 和团队编排没有在 H2 最终矩阵中重新验证，详见[项目当前状态](../../../status.md#4-未验证与已知风险)。
- 过去并行执行后端全量与 Playwright 时出现过一次 `expert_runtime_init_failed`，串行矩阵未复现；该风险保留，不用重试或跳过掩盖。
