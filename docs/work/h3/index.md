# H3 工作区：安全 Shell 与编码验证闭环

> 状态：设计已闭环，8 张实施票已全部集成验收；S1–S8 完成，S8 frontier 已清空。后续边界见各票。
> 交付结论：[closeout.md](closeout.md)
> 本文件只维护阶段范围、证据入口和票据依赖，不复制 Spec 字段或实施进度。

## 1. 正式事实源

- [H3 Spec](../../specs/local-harness/h3-execution-sandbox.md)：目标 interface、安全、输出、审批、ChangeSet 与验收。
- [ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)：宿主路径镜像、沙箱内自主执行、非 Git 分级证据、输出配额和 ToolchainGrant 的决策。
- [一手源码调研](reference-research.md)：Octop、ZCode、Codex、DeepSeek Harness 的固定 commit 与源码证据。
- [S1 Fake 输出契约证据](s1-fake-output.md)：preview/spool、事件身份、close 与测试边界。
- [S2 Linux bwrap 证据](s2-linux-bwrap.md)：真实 jail、安全矩阵、无 Host fallback 与后续边界。
- [S4 进程身份与生命周期证据](s4-process-lifecycle.md)：真实进程树、身份复核、并发关闭及故障注入。
- [交付计划](../../specs/local-harness/delivery-plan.md)与[需求追踪](../../specs/local-harness/traceability.md)：跨阶段顺序与目标测试入口。

## 2. 实施票与依赖

| 切片 | Issue | Blocked by | 可独立验证的交付 |
| --- | --- | --- | --- |
| H3-S1 | [#8 Fake 执行输出与结果契约](https://github.com/Venus-Gan/syncore-ylx/issues/8) | 无 | 有界 preview、分流、spool 元数据、一次性结算与 close |
| H3-S2 | [#9 Linux bwrap 最小真实执行](https://github.com/Venus-Gan/syncore-ylx/issues/9) | #8 | 宿主路径镜像、安全隔离、无 Host fallback |
| H3-S3 | [#10 ToolchainGrant 锁定工具链](https://github.com/Venus-Gan/syncore-ylx/issues/10) | #9 | 显式清单、doctor、只读工具链、Snapshot/config_hash 与失败关闭；[证据](s3-toolchain.md) |
| H3-S4 | [#11 进程身份与统一生命周期](https://github.com/Venus-Gan/syncore-ylx/issues/11) | #9 | 超时/取消/关闭、后代回收、PID 复用保护 |
| H3-S5 | [#12 大输出 Spool Artifact 与事件](https://github.com/Venus-Gan/syncore-ylx/issues/12) | #11 | 8/16 MiB、截断继续、授权读取、删除生命周期与三层事件 |
| H3-S6 | [#13 Shell 工具与精确升级审批](https://github.com/Venus-Gan/syncore-ylx/issues/13) | #10、#12 | 已集成验收：A 最小输入与一次性 hash/TTL 审批；B1 HostShellExecutor、真实 standing sandbox 与 git_write 单次审批；B2 Agent shell 工具、人类审批接线、默认关闭装配与复审修复；[A 证据](s6-shell-approval.md)、[B1 证据](s6-b1-host-shell.md)、[B2 证据](s6-b2-agent-tool.md)，该切片结束时白名单关闭 |
| H3-S7 | [#14 ChangeSet 与编码验证报告](https://github.com/Venus-Gan/syncore-ylx/issues/14) | #13 | 已集成验收：脏工作区、多 Attempt、非 Git 限制、patch 与 RunTrace；[阶段 A/B1/B2 证据](s7-changeset.md) |
| H3-S8 | [#15 真实编码闭环验收与生产开放](https://github.com/Venus-Gan/syncore-ylx/issues/15) | #14 | 已集成验收：[阶段 A 预检与隔离夹具](s8-provider-fixtures.md)、[B1 两个真实 Agent 样本](s8-real-agent.md)，1/2 完成闭环。[B2 六次独立采样、HTTP 审批与安全矩阵](s8-b2-acceptance.md) 中 3/6 通过。[B3 修复后复验](s8-b3-acceptance.md) 6/6。[生产装配复验](s8-production-smoke.md) 完成真实自修；生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放 |

依赖图：

~~~text
#8 → #9 → #10 ───────┐
          ↓          │
          #11 → #12 ─┴→ #13 → #14 → #15
~~~

#15 在 B3 通过门禁并完成生产装配复验。inclusive 和 pages 各 3/3，全部 H3 实施票已集成验收，S8 frontier 已清空。生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放。

## 3. 固定边界

- standing sandbox 内 Shell 自主执行；网络与 danger_full_access 首发不开放，.git 写需要显式策略与逐次精确审批。
- spool 默认 truncate-and-continue，单流 8 MiB、单 Attempt 16 MiB；非 Git 执行必须 ChangeSet.complete=false。
- #13 完成不等于生产可用；只有 #15 的真实安全和编码验收通过后才开放生产白名单。
- H4 后台恢复/预算、H7 PTY、Windows Shell、Docker、联网 Shell、非 Git 全量扫描和全局 GC 不在本阶段。

## 4. 验证边界

当前已完成源码调研、设计评审、Issue 回读、S1 Fake 契约、S2 真实 bwrap、S3 ToolchainGrant 快照和 S4 进程生命周期集成验收，以及 S5 输出/spool、授权读取与 Workspace/Run 删除生命周期集成验收、S6 Shell 工具与精确审批集成验收、S7 ChangeSet 与编码报告集成验收，以及 S8 全部实施票集成验收。[S8 B2](s8-b2-acceptance.md) 记录模型样本、审批端到端测试及 Linux 回归的独立结果。[S8 B3](s8-b3-acceptance.md) 通过真实 Coordinator 验证自修终态，并在开放生产路径后复验 HTTP 审批与无授权关闭行为；[生产装配复验](s8-production-smoke.md) 完成真实自修。生产 Shell 仅按冻结 ToolchainGrant 开放，S8 frontier 已清空；最终交付结论、未验证边界与后续入口见[closeout.md](closeout.md)。
