# H3 安全 Shell 与编码验证闭环交付收尾

> 阶段：H3 安全 Shell 与编码验证闭环
> 完成日期：2026-12-15
> 状态：已完成并集成验收（PR #16 已合并）
> 当前状态：[项目当前状态](../../status.md)

## 1. 交付结论

H3 的目标已在本阶段 integration 分支达成：Agent 能在授权作用域内修改文件、执行命令、读取测试失败并据此自修，最终形成 ChangeSet 与“已修改、已验证、未验证”报告。Linux x86_64 上的执行使用 bubblewrap 隔离、冻结 ToolchainGrant、流式输出与统一进程生命周期；分支中的生产配置仅对持有有效冻结 ToolchainGrant 的 Run 开放 `shell`，`bash` 与 `execute` 保持禁用。

本结论只适用于已记录的 Linux 验证矩阵和两个真实任务夹具。已合并 main（PR #16），尚未部署，也未执行生产数据迁移；Windows/macOS Shell、规模性能、真实 PID 回绕和非 Git 全量归因仍不在已验证范围内。

## 2. 交付范围

| 切片/工作项 | 交付 | 对应票或 spec |
| --- | --- | --- |
| H3-S1 | 有界 preview、stdout/stderr 分流、spool 元数据、一次性结算与 close | [#8](https://github.com/Venus-Gan/syncore-ylx/issues/8)；[证据](s1-fake-output.md) |
| H3-S2 | Linux bwrap 最小真实 jail、宿主路径镜像、安全隔离与无 Host fallback | [#9](https://github.com/Venus-Gan/syncore-ylx/issues/9)；[证据](s2-linux-bwrap.md) |
| H3-S3 | ToolchainGrant 显式清单、doctor、只读工具链、Snapshot/config_hash 与失败关闭 | [#10](https://github.com/Venus-Gan/syncore-ylx/issues/10)；[证据](s3-toolchain.md) |
| H3-S4 | 超时、取消、关闭、后代回收、进程身份复核与 PID 复用保护 | [#11](https://github.com/Venus-Gan/syncore-ylx/issues/11)；[证据](s4-process-lifecycle.md) |
| H3-S5 | 8/16 MiB 分流输出、截断继续、授权读取、删除生命周期与三层事件 | [#12](https://github.com/Venus-Gan/syncore-ylx/issues/12)；[证据](s5-spool-artifact.md) |
| H3-S6 | 最小 `shell` 工具、一次性精确升级审批、HTTP 人类决策、`git_write` 单次授权与默认关闭装配 | [#13](https://github.com/Venus-Gan/syncore-ylx/issues/13)；[A](s6-shell-approval.md)、[B1](s6-b1-host-shell.md)、[B2](s6-b2-agent-tool.md) |
| H3-S7 | 脏工作区记录、多 Attempt ChangeSet、非 Git 限制、patch Artifact 与 RunTrace 编码报告 | [#14](https://github.com/Venus-Gan/syncore-ylx/issues/14)；[证据](s7-changeset.md) |
| H3-S8 | 真实 Provider 预检、隔离夹具、两任务独立采样、安全矩阵、生产装配复验与有条件开放 | [#15](https://github.com/Venus-Gan/syncore-ylx/issues/15)；[阶段 A](s8-provider-fixtures.md)、[B1](s8-real-agent.md)、[B2](s8-b2-acceptance.md)、[B3](s8-b3-acceptance.md)、[生产复验](s8-production-smoke.md) |

设计事实源为 [H3 Spec](../../specs/local-harness/h3-execution-sandbox.md) 与 [ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)。Issue #8–#15 已评论并关闭；票内范围与依赖见 [H3 工作区](index.md)。

## 3. 验证

- 功能与回归：在 `d8b660d1ae534e74f8ac67bca2c6547dc959ecbc` 上完成后端全量 **962 passed**、公共契约 **32 passed**、前端 **151 passed**。S8 B3 的 inclusive 与 pages 两个任务各 **3/3**，六次均完成“失败反馈 → 自修 → 复测通过 → ChangeSet”；生产装配复验在拒绝额外写入权限后通过普通 `shell` 完成真实自修。
- 静态检查与生成物：TypeScript typecheck、Ruff 检查 **244 个文件**、OpenAPI 快照与 TypeScript 生成物一致性、文档检查、跨平台路径检查和内部架构检查均通过。
- 迁移与恢复：本阶段未执行生产迁移。功能迁移 head 为 `0033_h3_change_set_patch`，生产数据根仍为 `0028_h2_snapshot_prompt`；未验证从 0028 到 0033 的生产升级、回滚或恢复演练。
- 生产或真实环境：最终生产装配 smoke 为 succeeded，使用隔离数据库与真实应用准入链路，不等同于部署或生产数据验证。生产 Shell 仅按冻结 ToolchainGrant 开放，`bash`/`execute` 禁用。

历史采样结果保留在对应证据中：B1 为 **1/2**，B2 为 **3/6**，B3 为 **6/6**；这些数字只描述各自采样条件，不能外推为一般编码成功率。

## 4. 生产升级与备份

本阶段未操作生产数据根，已合并 main（PR #16），未部署，也未执行 0028 → 0033 的生产迁移。生产 revision 仍为 `0028_h2_snapshot_prompt`，本阶段未产生新的生产备份或恢复点。生产装配复验只使用隔离数据库和临时运行材料，不作为生产升级证据。

本阶段没有新增需保留的凭证；临时 Provider 密钥已删除。后续 merge、deploy 和生产迁移均须用户另行明确授权，并按数据库迁移与恢复手册执行。

## 5. 未验证边界

- Shell 对 ignored 文件的写入仍无法完整归因；相关 ChangeSet 保留 `ignored_shell_writes`、`complete=false` 和 `change_set_incomplete`，RunTrace 报告为 `unverified`。该限制同样适用于非 Git 工作区的完整变更证明。
- Windows 与 macOS 的 Shell、bwrap 等价隔离、桌面端和安装包未验证；Linux 结果不得推导为跨平台支持。
- 未验证大规模仓库、长时运行、并发 Run、资源压力和性能上限；现有测试不能证明生产规模下的吞吐或稳定性。
- PID 复用保护已有故障注入覆盖，但真实 PID 回绕窗口未验证。
- 网络与 `danger_full_access` 未开放；Docker、PTY、后台恢复、非 Git 全量扫描、全局 GC 和跨平台 Shell 不在 H3 范围。
- 真实模型只覆盖约定的 Provider、任务夹具与有限采样；结果不代表无引导的通用编码能力，也不构成固定成功率承诺。

## 6. 后续入口

- 当前阶段、功能 head、生产 revision 与验证边界：[项目当前状态](../../status.md)
- 未来方向与阶段顺序：[本地 Harness 路线](../../roadmap.md)
- H3 范围、票与证据索引：[H3 工作区](index.md)
- 目标行为与验收条件：[H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)
- 安全决策：[ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)
