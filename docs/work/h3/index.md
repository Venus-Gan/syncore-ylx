# H3 工作区：安全 Shell 与编码验证闭环

> 状态：设计已闭环，8 张实施票已发布；S1、S2、S4 已完成集成验收，S3、S5 已完成分支实现与各自列明的隔离验证。本文不提前宣告 S3/S5 整票验收，后续边界见各票。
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
| H3-S5 | [#12 大输出 Spool Artifact 与事件](https://github.com/Venus-Gan/syncore-ylx/issues/12) | #11 | 8/16 MiB、截断继续、授权读取与三层事件 |
| H3-S6 | [#13 Shell 工具与精确升级审批](https://github.com/Venus-Gan/syncore-ylx/issues/13) | #10、#12 | standing sandbox 自主执行、精确 hash/TTL；白名单仍关闭 |
| H3-S7 | [#14 ChangeSet 与编码验证报告](https://github.com/Venus-Gan/syncore-ylx/issues/14) | #13 | 脏工作区、多 Attempt、非 Git 限制、patch 与 RunTrace |
| H3-S8 | [#15 真实编码闭环验收与生产开放](https://github.com/Venus-Gan/syncore-ylx/issues/15) | #14 | 真实模型、多任务采样，通过后才开放生产 Shell |

依赖图：

~~~text
#8 → #9 → #10 ───────┐
          ↓          │
          #11 → #12 ─┴→ #13 → #14 → #15
~~~

当前 frontier 为 #10 与 #12，可并行；#12 验收后并入 #13 前置链。#13 起为共享集成链，不提前并行修改同一接缝。

## 3. 固定边界

- standing sandbox 内 Shell 自主执行；网络与 danger_full_access 首发不开放，.git 写需要显式策略与逐次精确审批。
- spool 默认 truncate-and-continue，单流 8 MiB、单 Attempt 16 MiB；非 Git 执行必须 ChangeSet.complete=false。
- #13 完成不等于生产可用；只有 #15 的真实安全和编码验收通过后才开放生产白名单。
- H4 后台恢复/预算、H7 PTY、Windows Shell、Docker、联网 Shell、非 Git 全量扫描和全局 GC 不在本阶段。

## 4. 验证边界

当前已完成源码调研、设计评审、Issue 回读、S1 Fake 契约、S2 真实 bwrap 和 S4 进程生命周期集成验收。S3 已完成显式 manifest/doctor、Snapshot/config_hash、API 与 0031 隔离迁移验证；S5 已完成分支内输出/spool 证据。两者仍不是整票验收：S3 的真实 bwrap 四工具沿用 B1 证据，S5 的授权下载与删除编排等边界未覆盖；生产 Shell、审批、ChangeSet 和真实模型成功率仍待后续票验证。不能以 Spec、ADR、Issue 状态或单票测试代替后续完成证据。