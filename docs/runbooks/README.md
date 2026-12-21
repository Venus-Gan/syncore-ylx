# Runbook 索引与维护规则

Runbook 保存可重复执行的操作步骤，服务于启动、构建、排障、迁移、发布和恢复。它不是架构说明，也不是个人过程笔记；可共享的操作知识必须进入仓库。

## 当前手册

| 手册 | 模块 | 环境 | 状态 | 最后验证 |
| --- | --- | --- | --- | --- |
| [ylx CLI 安装、验证与排障](cli.md) | `cli` | local | verified | 2026-12-03 |
| [Agent 工作台启动、验证与恢复](agent-workbench.md) | `agent-workbench` | local | verified | 2026-12-07，Linux 合并基线；Windows 与真实模型 smoke 见模块历史 |
| [Agent 工作台换设备验收](agent-workbench-acceptance.md) | `agent-workbench` | local | verified | 2026-12-06，Windows；其他设备按手册重新执行 |
| [本地 Langfuse 部署与验证](langfuse-local.md) | `agent-workbench` | local | verified | 2026-12-07，Linux；成功 Run、HITL、失败与不可用隔离已验证，取消待补 |
| [数据库迁移与恢复](database-migrations.md) | `api` | local / test / prod | verified | 2026-12-15，隔离库 0031 升级与恢复；2026-12-10，H2 迁移链、备份恢复与正常 Host/API 冒烟通过 |
| [0032 Shell 一次性审批迁移计划](0032-shell-approval.md) | `agent-workbench` | local / test | verified | 2026-12-15，隔离库 0031 → 0032、空表降级与有行降级守卫；生产未执行 |
| [0033 ChangeSet Patch Artifact 迁移计划](0033-change-set-patch.md) | `agent-workbench` | local / test | verified | 2026-12-15，隔离库 0032 → 0033、旧行 NULL、重复升级、部分 DDL 失败、备份恢复与降级守卫；生产未执行 |
| [0035 审批断点迁移计划](0035-resume-checkpoint.md) | `agent-workbench` | local / test | verified | 2026-12-16，隔离库重复升级、故障恢复与降级保护 |
| [0037 持久 Queue 迁移计划](0037-persistent-queue.md) | `agent-workbench` | local / test | verified | 2026-12-16，重复升级、残表故障恢复及降级保护 |
| [0036 Shell 审批 Attempt 身份迁移计划](0036-shell-approval-attempt.md) | `agent-workbench` | local / test | verified | 2026-12-16，隔离库历史回填、跨 Attempt 重新申请与降级保护；生产未执行 |
| [0034 Shell 逐调用账本迁移计划](0034-shell-side-effects.md) | `agent-workbench` | local / test | verified | 2026-12-16，隔离库保留旧 unknown、重复升级与降级保护 |
| [0031 ToolchainGrant Snapshot 迁移计划](0031-toolchain-snapshot.md) | `agent-workbench` | local / test（已验证）；prod（未执行） | verified | 2026-12-15，隔离库升级、旧行空值与 config_hash 不变、重复执行、部分 DDL 失败与备份恢复、降级保护；生产未执行 |
| [0030 执行输出 Artifact 迁移计划](0030-execution-spool.md) | `agent-workbench` | local / test | verified | 2026-12-15，隔离库升级、重复执行、降级保护与临时恢复 |
| [H2 Expert 迁移与恢复](h2-expert-migration.md) | `agent-workbench` | local | verified | 2026-12-10，0018→0028 冷迁移、备份恢复、生产升级和 H2 11 条验收通过 |
| [Desktop D0 Linux PoC](desktop-d0-linux.md) | `desktop-local` | local / Linux X11 | verified | 2026-12-14，真实窗口关闭与 SIGTERM、进程回收和双端日志复扫通过 |
| [Desktop Linux 便携 staging](desktop-linux-staging.md) | `desktop-local` | local / Linux x86_64 | verified | 2026-12-14，完整构建、清单核验、重定位、日志复扫与含字节码的安装树比较通过 |

## 状态语义

- `draft`：步骤已设计，但尚未在目标环境完整执行。
- `verified`：已在标明日期和版本上实际执行，并验证完成标准。
- `stale`：已知命令、配置或流程变化，当前手册不能直接信任。
- `deprecated`：已被其他手册或流程替代，保留原因和替代链接。

“文档存在”不等于 `verified`。没有实际执行时必须使用 `draft`；发现失效时立即改为 `stale`，不能保留旧的 verified 状态。

## 更新触发

以下变化必须在同一变更中检查相关 Runbook：

- CLI 命令、参数、退出码、环境变量或端口变化。
- 启动方式、依赖版本、部署拓扑、日志入口或配置位置变化。
- 数据库迁移、备份恢复、发布顺序或回滚方式变化。
- AI 辅助开发流程变化导致原先的人工步骤、验证方式或命令不再成立。

## 防止手册膨胀

- 一份手册只处理一个明确任务，写唯一推荐路径，不堆叠多个等价方案。
- 通用架构与模块职责链接到 overview/ADR，不在 Runbook 重复展开。
- 个人试验和一次性操作放入 `.local/`；可重复且对团队有价值的操作才进入 Runbook。
- 废弃手册标记 `deprecated` 并链接替代者；无长期价值的一次性手册可直接删除，并将必要结论迁入模块 history。
- 新手入口只保留最短启动路径，完整故障分支留在对应任务手册中。

## 新增与验证

1. 复制[Runbook 模板](../templates/runbook.md)，初始状态使用 `draft`。
2. 在目标环境实际执行所有关键步骤，记录版本、日期、结果和未验证分支。
3. 验证通过后改为 `verified` 并登记到本索引。
4. 关键启动、迁移和恢复流程优先增加可执行 Smoke；文档链接检查不能替代操作验证。
