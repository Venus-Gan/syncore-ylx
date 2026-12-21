# 项目当前状态

> 更新日期：2026-12-21
> 当前阶段：H3 已完成并集成验收（PR #16 已合并）；H4 首批票据 #18–#25、#28 已通过 PR #31 合并到 main，阶段仍在实施
> FUNCTIONAL_HEAD：`0037_h4_persistent_queue`
> 生产数据根 revision：`0028_h2_snapshot_prompt`
> 活动业务工作：H4-P1、H4-P2、H4-R1-S1/S2/S3、H4-R2-C1（#18–#23）、H4-R2-C2（#24）、H4-R2-B1（#25）和 H4-R3-B1（#28）已通过 PR #31 合并到 main（merge commit `329250f`）；#26、#27、#29、#30 按依赖等待。生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放；尚未部署，生产授权条件未放宽。

 本文件是项目当前阶段、功能迁移 head、生产 revision、已验证/未验证边界和活动工作的唯一事实源。其他文档只链接本文件，不重复维护这些值；按时间记录的历史见[项目变更记录](changelog.md)与[模块历史](history/README.md)，H2 的执行材料见[H2 工作区](work/h2/index.md)，H3 的设计与票据入口见[H3 工作区](work/h3/index.md)，H4 的对应入口见[H4 工作区](work/h4/index.md)。

## 1. 当前阶段

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| H1 存量治理与公共内核 | 已完成 | 代码边界、执行值对象与回归基线已建立，见[路线](roadmap.md) |
| H2 专家双作用域 | 已完成（已合并） | F01–F10 已实现；PR #6 已合并，合并后 Windows E2E 竞态由 PR #7 修复 |
| 云灵汐 UI/UX redesign | 已完成（已合并） | 随 PR #6 合并；Web 与浏览器流程已复验，视觉基线用例按条件跳过 |
| H3 安全 Shell 与编码验证闭环 | 已完成（PR #16 已合并） | S1–S8 已集成验收，frontier 已清空；目标见[H3 工作区](work/h3/index.md)、[H3 Spec](specs/local-harness/h3-execution-sandbox.md)与[ADR-0032](adr/0032-h3-sandboxed-coding-evidence.md)。[S8 B3 验收](work/h3/s8-b3-acceptance.md) 两任务各 3/3 通过，[生产装配复验](work/h3/s8-production-smoke.md) 完成真实自修；生产 Shell 仅按冻结 ToolchainGrant 开放 |
 | H4 长任务可靠性与可控性 | 开发中 | [H4 工作区](work/h4/index.md)已登记 #18–#30；#18–#25、#28 已通过 PR #31 合并到 main，#26、#27、#29、#30 按依赖等待，阶段未关闭 |
 | H5–H8 与平台阶段 | 未开始 | Linux staging spike 不构成 H8 启动或完成声明 |

Linux X11 D0 开发态与 Linux x86_64 便携 staging 分别验收。两者均未覆盖 Windows/macOS 桌面端、Tauri 安装包或生产 sidecar。

## 2. 版本与生产事实

| 项 | 值 | 说明 |
| --- | --- | --- |
| 功能迁移 head | `0037_h4_persistent_queue` | 与 `app/backend/src/migration_revisions.py` 的 `FUNCTIONAL_HEAD` 一致，由文档检查校验 |
| 生产数据根 revision | `0028_h2_snapshot_prompt` | 2026-12-10 完成受控升级；未升级到 0029–0037，#23 未执行生产迁移、未部署 |
| 0018 contract 闸门 | 保留 | 0017 及更早的普通启动停在闸门；0018 必须由显式受控命令校验证据后应用 |
| 生产数据快照 | 3 Workspace / 4 Conversation / 1 Run / 1 Message；0 用户 Expert / 0 Artifact | 升级后正常 Host/API 冒烟；3 个 WorkspaceRuntimeConfig |

2026-12-10 的生产升级先对数据根整根备份，再执行 `0018→0028` 冷迁移；升级后创建整根备份和带 checkpoint 的数据库基线。生产数据库 integrity 检查通过、外键违规为 0，历史 ExecutionSnapshot 的 `system_prompt` 已回填（35405 字符，hash 64）。迁移细节和恢复入口以[H2 迁移手册](runbooks/h2-expert-migration.md)为准。

## 3. 验证结果与适用范围

### 2026-12-21 H4 首批可靠性基线合并

PR #31 已以 merge commit `329250f` 合并到 main。第三轮 CI 7/7 通过，包括 Ubuntu/Windows 的 Agent 工作台契约、后端与 Web、公共契约、密钥扫描、CLI Smoke、文档和跨平台门禁。本地 main 已同步且工作区干净，已合并任务工作树与分支、远端集成分支已清理；含未合并文档提交 `5784e12` 的 `feat/agent-workbench-h4-r2-interrupt-cancel` 本地分支保留。

本次合并只关闭 #18–#25、#28，不代表 H4 阶段完成。未执行生产迁移或部署，生产 revision 仍为 0028；#26 时间/成本/循环治理、#27 RunTrace、#29 真实 Eval 和 #30 阶段收尾仍是后续工作。

### 2026-12-21 H4-R2-B1 RunBudget 基础、可信计量与调用次数硬限

[预算账本](../app/backend/tests/test_h4_r2_run_budget.py) 与 [Middleware 行为](../app/backend/tests/test_h4_r2_budget_middleware.py) 覆盖预占/结算、call_id 去重、并行争用、缺失 usage、Invocation 生命周期、真实 Middleware 顺序与 HTTP 可见性。新增 `RunBudgetDTO` 与 `BudgetLimitsDTO`，RunDTO/RunTraceDTO 注入 `budget` 字段，用户可通过 `/runs/{id}` 与 `/runs/{id}/trace` 查看 limits/settled/reserved/coverage_gaps。token 预估缺失时保守预占剩余额度；终态释放未报结果的预占并声明覆盖缺口。预算与 Shell/文件/Invocation/中断/重试直接回归 149 passed，OpenAPI 应用检查 9 passed，公共契约 32 passed，TypeScript typecheck 通过。最终集成分支后端全量 `PYTEST_EXIT=0`，1253 passed、3 skipped、23 warnings（Octop 模型路由弃用提示）。

未验证边界：真实模型 Eval（属 #29）、SSE 实时预算投影、预算配置与聚合 UI。内部 SDK 重试和摘要调用标记覆盖未知，不宣称完整内部调用硬限。

PR #31 首次 CI 的 Ubuntu 格式门禁和 Windows Shell cwd 规范化差异已修复；相关回归 105 passed，全库 Ruff check/format 通过。平台完整复验以合并前 CI 为准。

第二轮 CI 的旧调用树 E2E 断言和非 POSIX ToolchainDoctor 夹具已修正：Trace 按既有契约核对主/子两条 Invocation，非 POSIX 使用冻结 Grant 测恢复/迁移语义。对应后端 2 项、E2E 1 项通过，平台完整复验仍以合并前 CI 为准。

### 2026-12-16 H4-R2-C2 中断与取消

写 worker 满载重放补修后，#24 定向组合 207 项和直接调用方 28 项通过，8 条 Octop 模型路由弃用警告。新增 4 项单槽回归，验证清理失败后同键重放仍标记未知、正常清理后相反命令保留首次意图、终态提交后重放返回原回执。本次未重跑全量。

终态发布补修后，[停止控制回归](../app/backend/tests/test_h4_r2_interrupt_cancel.py)、Queue、显式恢复、ChangeSet、H4-P2、日志与真实 Agent 定向共 202 passed、3 skipped。Run 终态、终态 RunEvent 与控制回执现在同一 SQLite 事务提交，提交后才进入 SSE buffer；发布阶段写 worker 满载不影响 durable 与同键重放，重放不会重复启动或重复发布。终态事件插入失败回滚停止受理，允许同键重试。本次补修未重跑全量。

自然关流补修后，[停止控制回归](../app/backend/tests/test_h4_r2_interrupt_cancel.py)及直接调用方三组共 269 项通过（100、144、25），8 条 Octop 模型路由弃用警告。包含真实 SQLite 控制回执下 Cancel 和 Interrupt 分别在自然清理完成、超时、异常时的 6 个用例。本次补修未重跑全量，以下全量结果对应补修前版本。

复审修复后，停止控制、H4-P2、Queue、显式恢复及日志等定向组合 193 项通过，另选直接调用方两组 26 项和 18 项通过。组合中的 8 条警告来自 Octop 模型路由弃用提示。Web 客户端和 App 48 项、工作台契约 13 项、Web 类型检查、OpenAPI 与 TypeScript 二次生成一致性、修改文件 Ruff、文档及内部依赖方向检查通过。收尾仅跑一次后端全量，`PYTEST_EXIT=0`，1226 passed、3 skipped、23 warnings，耗时 228.47 秒。`test_h3_real_agent.py` 的 3 项因 Linux bwrap 和 S8 示例清单锁定的 GNU 工具环境条件跳过，警告来自 Octop 模型路由弃用提示。本轮未运行浏览器 E2E。

复审前的[停止控制回归](../app/backend/tests/test_h4_r2_interrupt_cancel.py)与直接调用方共 374 项通过，覆盖真实 Octop 审批、Linux 进程树、模拟工具批次、SQLite 写入与 SSE、迟到控制、显式恢复、队列保留及日志关联与脱敏。公共契约 32 项和 Web 类型检查通过，OpenAPI 与 TypeScript 复生成一致。后端全量一次，`PYTEST_EXIT=0`，1211 passed、3 skipped、23 warnings，耗时 231.62 秒。`test_h3_real_agent.py` 的 3 项因 Linux bwrap 与 S8 指定 GNU 工具环境要求跳过，警告来自 Octop 模型路由弃用提示。全量启动后将 Octop 调用检查改经既有应用端口导入，另跑停止控制、真实 Octop 审批和 Shell 图 30 项通过。Ruff、文档及内外依赖边界检查通过。未新增 Web 控件，未调用外部模型，未执行生产迁移或部署。

### 2026-12-16 H4-R2-C1 持久 Queue

[Queue 回归](../app/backend/tests/test_h4_r2_persistent_queue.py)在隔离 SQLite 和 FakeRuntime 覆盖幂等及冲突、按序消费、异常后保留、重启去重、日志脱敏和 Steer 显式改选。[0037](runbooks/0037-persistent-queue.md)覆盖重复升级、降级保护、残表失败与备份恢复。初版后端全量一次，`PYTEST_EXIT=0`，1134 passed、3 skipped、23 warnings。3 项 S8 示例因 Linux bwrap 与指定 GNU 工具的环境条件跳过，警告来自 Octop 的模型路由弃用提示。全量收集后补充原始 Attempt 删除级联，另跑 Queue 12 项及迁移和删除相关 64 项均通过。公共契约 32 项、Web 类型、OpenAPI/TS 二次生成、Ruff、文档和架构检查通过。

复审补充终态插队、保留队首确认、转交后 unknown 对账、双向操作 ID 冲突与 Steer 能力预读。后端定向 22 个文件共 292 项通过，8 条 Octop 弃用警告。公共契约 32 项、Web 类型、OpenAPI/TS 二次生成一致性、Ruff 静态检查、改动文件格式、文档与架构检查通过。全后端格式检查仍报告 4 个未改动文件。

同步 H4 分支 `5943bf7` 后，在合并提交 `33e32b9` 与上述修复上执行一次后端全量，`PYTEST_EXIT=0`，1198 passed、3 skipped、23 warnings，耗时 226.44 秒。跳过的 3 项为 `test_h3_real_agent.py` 的 Linux bwrap 和 S8 指定 GNU 工具环境要求，警告均为 Octop 模型路由弃用提示。未接入 Web 控件或实际 Steer 投递。未执行生产迁移或部署。

### 2026-12-16 H4-R3-B1 离线所有者备份与隔离恢复

Linux 临时数据根上的 11 文件定向回归共 199 passed，其中[所有者备份](../app/backend/tests/test_h4_r3_owner_backup.py) 51 项、[在线备份](../app/backend/tests/test_backup.py) 20 项。覆盖停写、Host 快照期间源变化、短读与模拟空间耗尽、WAL 已提交页、同库 checkpoint、跨类型同 ID、已删除实例、受管产物及链接校验。原根移走或保留均可只读恢复，重复打开不重复结算，重定位后拒绝写入。合成 0028 DB-only 副本在隔离根升级并统一结算。公共契约 32 passed，OpenAPI 和 TypeScript 再生成无差异。操作步骤见[备份手册](runbooks/database-migrations.md#81-离线所有者备份与隔离恢复)。

`97cb2be` 后补充直属 Expert 相对产物的快照归属、大小与摘要校验。所有者备份、在线备份、产物、备份身份与参与实例相关 6 个文件定向回归共 125 passed，含新增的 2 项 Expert 用例。此次小修未重跑后端全量。

`97cb2be` 的后端全量执行一次，1173 passed、3 skipped、23 条 Octop 弃用警告，`PYTEST_EXIT=0`。跳过项均为 `test_h3_real_agent.py` 对 Linux bwrap 和 S8 指定 GNU 工具的环境要求。[链接用例](testing/cross-platform-risk-registry/owner-backup-links.md)全部执行。全库 Ruff lint、本票文件格式、文档、架构和跨平台检查通过。全库格式检查在集成基线 `20cbe44` 的 0036 迁移、`journal.py`、`stream.py` 和 `test_h4_p1_instance_admission.py` 仍有差异。

未接入自动停写或重新绑定流程，副本仅供查阅。未在生产数据根、真实满盘或断电、Windows/macOS 上演练，也未验证在线多目录一致性。未改动迁移链、HTTP、公共契约或生成物。

### 2026-12-16 H4-R1-S3 显式恢复

[恢复回归](../app/backend/tests/test_h4_r1_explicit_resume.py)42 项在隔离 SQLite、真实 Octop 和 bwrap 上覆盖最新根图 HITL、重启结算、重新审批、问答、恢复后再次 Shell 审批及 file/Shell 各单次执行。Attempt、审批、事件和水位同事务提交，pre-commit busy 不建 Attempt，提交后无需第二次写入；普通 HITL 不沿用旧命名 checkpoint。0035 覆盖断点重复升级/恢复，[0036](runbooks/0036-shell-approval-attempt.md)覆盖历史回填、跨 Attempt 重新申请与降级守卫。另验证 checkpoint 保存后 Host 水位失败回滚、异常/超时日志关联与脱敏。后端全量 1122 passed、3 skipped，公共契约 32 passed，OpenAPI/TS 二次生成一致，Web typecheck、Ruff、文档和架构检查通过；全量 Ruff format 仅报告既有 `test_h4_p1_instance_admission.py:641`。Shell 和文件写未提供可信幂等键，独立 Replay 只在合成幂等执行器验证。未执行生产迁移或跨平台运行时验证。

### 2026-12-16 H4-R1-S2 文件写和主子调用

[文件写与恢复](../app/backend/tests/test_h4_r1_s2_file_and_invocation_side_effects.py)、[真实 Octop 回环](../app/backend/tests/test_g2a_security_hitl.py)、[专家调用树](../app/backend/tests/test_h2_f05_ask_expert.py)和[审批日志](../app/backend/tests/test_host_logging.py)覆盖逐项 handler 放行、事件事务回滚、崩溃窗口、迟到证据及跨 Retry 审批身份。Linux 隔离库后端全量 1080 项通过，3 项 S8 示例测试因虚拟环境位于可写工作树而跳过，另用工作树外同锁环境运行这 3 项均通过。后端定向回归 256 项、Web 审批卡与事件消费 53 项、公共契约 32 项通过。OpenAPI 与 TypeScript 重新生成无差异。Ruff check、文档、架构和跨平台检查通过。格式检查仅报告既有 `test_h4_p1_instance_admission.py:641`。无新增迁移或公共字段。未执行生产迁移、部署、外部模型或 Windows/macOS 验证。显式 Resume 与 Replay 留给 #22。

### 2026-12-16 H4-R1-S1 Shell 逐项对账

[账本与迁移](../app/backend/tests/test_h4_r1_side_effect_ledger.py)、[崩溃窗口](../app/backend/tests/test_h4_r1_shell_side_effect_windows.py)、[HTTP 对账](../app/backend/tests/test_h4_r1_side_effect_api.py)及真实回环审批覆盖放行和终态事务、取消、逐项重试门禁与历史兼容。验证使用 Linux 隔离库和本地模型夹具。后端全量 1047 项通过，3 项 S8 示例工具用例因本地虚拟环境位于工作区内而跳过。定向 322 项、公共契约 32 项通过，OpenAPI 与 TypeScript 重生成一致。Ruff check、文档、架构与跨平台检查通过。全量格式检查仍报告既有 `test_h4_p1_instance_admission.py:641`。生产 revision 保持不变，未升级 0034，未部署。文件写与完整调用树见 #21。

### 2026-12-16 H4-P2 有界 SQLite 写 worker 与 SSE 等待语义

[H4-P2 写 worker 回归](../app/backend/tests/test_h4_p2_sqlite_write_worker.py) 36 项与 [SSE 等待语义回归](../app/backend/tests/test_h4_p2_sse_wait_semantics.py) 6 项通过：覆盖 worker 成功、回滚、busy 超时、重复取消落定、提交后取消仍启动、等待审批取消仍清理、Retry 等待旧任务失败或取消时传播调用方取消、Provider 与 Workspace 提交后取消、Expert 重配与 WorkspaceExpert 按变更标志关闭旧 runtime、真实准入落定后取消转换、终态提交前 Retry、ask_expert 准入取消不启动子模型、准备请求和消费子流时重复取消仍发布一次终态事件、Shell 决策取消仍恢复审批、准入结果不可变，写锁等待期间心跳与已提交 backlog、提交后按 Run.seq 发布、提交到终态事件之间的 inflight 过渡以及慢消费者重连。

[首次 Shell 升级审批回归](../app/backend/tests/test_h4_p2_shell_approval.py) 3 项通过，覆盖外部写锁期间另一 Run 的心跳和已提交 backlog、提交后中断与展示参数一致性、重复取消与准入占用、写入失败回滚及重试。后端全量 1025 passed、3 skipped（均为 [H3 真实 Agent 测试](../app/backend/tests/test_h3_real_agent.py) 的 Linux bwrap 与 S8 示例清单 GNU 工具条件跳过），公共契约 32 项通过。`ruff check` 通过，`ruff format --check` 仅报告目标分支已有的 [H4-P1 测试换行](../app/backend/tests/test_h4_p1_instance_admission.py#L641)，详见[模块历史](history/agent-workbench/2026-12.md)。

### 2026-12-15 H3 最终全量验证

在 `d8b660d1ae534e74f8ac67bca2c6547dc959ecbc` 上完成后端全量 **962 passed**、公共契约 **32 passed**、前端 **151 passed**；TypeScript typecheck、Ruff 检查 **244 个文件**、OpenAPI 快照与 TypeScript 生成物一致、文档、跨平台路径和内部架构检查均通过。S8 B3 的 inclusive 与 pages 各 **3/3**，最终生产装配 smoke succeeded；生产 Shell 仅向持有有效冻结 ToolchainGrant 的 Run 开放，`bash`/`execute` 保持禁用。以上验证仅覆盖 H3 分支与 Linux x86_64 环境；已合并 main（PR #16），未部署、未执行生产迁移。

### 2026-12-15 H3-S8 生产装配复验

[生产装配复验](work/h3/s8-production-smoke.md) 保留一次审批暂停记录。补齐脚本的拒绝与恢复处理后，独立真实 Run 在拒绝额外写入权限后通过普通 shell 完成自修与 ChangeSet。两组双根真实 jail、无授权拒绝及回环对照通过。后端 930 项和公共契约 31 项通过，OpenAPI 快照一致。生产授权条件未放宽。

### 2026-12-15 H3-S8 B3 编码闭环与授权开放

修复工具链缺少常用命令和自修后 Run 仍失败的问题。[六次独立采样与安全矩阵](work/h3/s8-b3-acceptance.md) 通过后，仅向授权 Run 提供 shell。真实 HTTP 审批、拒绝、重复提交和无授权关闭均通过。后端全量 926 项通过，其中 H3 有 341 项。忽略文件写入无法完整验证，六份 RunTrace 均保留 unverified。

### 2026-12-15 H3-S7 B2 RunTrace 编码报告

[H3-S7 B2](work/h3/s7-changeset.md)：RunTrace 新增 commands/change_sets/report。命令从 durable tool.started/completed/failed 事件合并，携带 run/attempt/execution/tool_call、脱敏 command_display、exit_code、timed_out/cancelled/unknown/output_limit 与 Artifact IDs；ChangeSet 投影可下载 patch Artifact、complete/limitations、files/summary、patch hash/size、outcome、attempts/history_limitations，不暴露临时 tree OID 或 patch 正文。报告只把明确识别的 pytest/uv run pytest/pnpm|npm test/vitest/ruff 且 exit_code=0 的命令列为 verified；失败、非测试、unknown、ChangeSet 不完整及无测试证据均进入 unverified/limitations。前端 ConversationStream/RunTrace 增加紧凑报告区，patch 仍走会话授权下载。验证：后端全量 894 passed、公共契约 31 passed、前端 Vitest 150 passed、TypeScript typecheck、Ruff、OpenAPI 一致性、文档、跨平台路径和内部架构检查通过；未执行真实模型验收或生产 Shell 开放。

### 2026-12-15 H3-S7 B1 ChangeSet 生命周期与受管 Patch

[H3-S7 B1](work/h3/s7-changeset.md)：同一 Run 的 Recorder/首基线跨 retry 保留，每 Attempt 独立 begin/finish/Artifact，aggregate 使用 first baseline → 最后 after；启动 lifespan 恢复 interrupted Shell Run 为 baseline_lost，终态先完成 ChangeSet finalize 再提交 Run 终态。change_set_patch 独立核对 Conversation owner、Run/Attempt/历史 Snapshot、runtime_home、metadata 与 Execution/tool_call，支持完整和 offset/limit 1–65536 分页；文件读取/删除使用 dirfd + O_NOFOLLOW、0700/0600、单链接与 hash/size 校验。持久化失败写 finalize_failed Artifact；DB 登记本身失败时可能只有 change_set.finalize_failed RunEvent 而无 Artifact；会话/Workspace 清理复用同一安全删除。0033 迁移 Runbook 覆盖旧行 NULL、重复升级、部分 DDL、备份恢复和降级守卫；生产 revision 仍为 0028。B1 范围不含最终 RunTrace 报告；B2 报告见上段。

### 2026-12-15 H3-S6 B2 Agent Shell 工具与人类审批接线

[H3-S6 B2](work/h3/s6-b2-agent-tool.md)：新增最小 Agent `shell` 工具，参数必须经 ShellToolRequest.from_model_arguments；standing 可连续调用，升级通过 interrupt 暂停并由 HTTP 人类决策携带 expected_action_hash 后 claim/cancel，再恢复执行。shell_approvals 投影为现有 ApprovalDTO，快照/SSE 优先展示按已定义模式脱敏的命令；旧 Approval 兼容。B2 复审后由 application `RunCommands.approve` 经 `ShellApprovalDecisions` port 协调 Shell 决策与恢复，路由不再直接访问 Store；命令脱敏补充 token-only URL、redis-cli -a、自定义认证头、openssl -passin、aws configure set、docker login -p、SQL PASSWORD；仅承诺覆盖已定义模式，模型不得传入秘密，工具名统一为 shell。工具只返回 preview、Artifact ID/摘要与稳定错误码，preview 替换 Host 路径并脱敏 token；纯 SQLite/路由/白名单测试不再被 bwrap skip。生产 allow_shell 默认 False，bash/execute 白名单不变；未接真实模型，真实闭环属于 #15。

### 2026-12-15 H3-S6 B1 Host Shell 执行器隔离验证

[H3-S6 B1](work/h3/s6-b1-host-shell.md)：新增 HostShellExecutor，从冻结 Context/Request 构造 ExecutionRequest，standing 命令走 execute_tool + BwrapExecutionBackend(require_toolchain=True)。升级命令在用户批准后 claim，spawn 前 consume；取消、过期、篡改、上下文变化和二次消费均在真实 bwrap 启动前失败。git_write 只在 workspace_write 基础下把 working_root/.git 加入单次有效策略，普通 .git 仍只读，gitfile/linked worktree fail closed。真实 bwrap 验证连续命令、Git 读写、Artifact/RunEvent 关联和失败路径；network/danger 仍拒绝。未接 Agent/模型，未开放生产白名单。

### 2026-12-15 H3-S6 阶段 A 隔离验证

[H3-S6 阶段 A](work/h3/s6-shell-approval.md)：新增最小 Shell 模型输入和独立的一次性精确升级审批。模型只能提供 command、description、相对 workdir、timeout_ms、sandbox_permissions 与 justification；action_hash 绑定 command/cwd/scope/snapshot/policy/toolchain/run/attempt/tool_call/TTL。shell_approvals 以 pending → claimed → consumed 条件更新，claim 与 spawn 前复核活动 Attempt、冻结 Snapshot、policy、grant 与有效期；篡改、过期、二次领取、二次消费、终态 Run 和上下文变化均拒绝。network/danger 不可升级，git_write 需显式策略和逐次审批，生产 bash/execute 白名单仍关闭。0032 迁移、备份表清单和 Conversation/Workspace/Expert 删除清理已同步；未接 Agent、未执行真实 Shell、未做生产迁移。

### 2026-12-15 H3-S3 ToolchainGrant B2 隔离验证

[ToolchainGrant 阶段 A/B1/B2](work/h3/s3-toolchain.md)：显式 Host manifest resolver 已接入 composition/admission；完整 grant 与 manifest hash 进入 ExecutionSnapshot 持久化、runtime config_hash 和 API 投影。隔离 SQLite 覆盖 0030 → 0031、旧 Snapshot 空值、活动 Attempt 冻结、retry 复用与降级保护；真实 bwrap 在 B1 已验证 Python/Node/uv/pnpm 版本与只读 roots。未执行生产迁移，未开放生产 Shell，未做 #13/#14。

### 2026-12-15 H3-S5 分支验证

[执行输出、事件、授权读取与删除生命周期](work/h3/s5-spool-artifact.md)：仅在隔离 SQLite 库验证 0029 → 0030、旧产物兼容、降级保护和重启读取；Linux 真实 bwrap 覆盖双流、事件分层、三种运行身份、二进制分页与完整下载、跨会话拒绝、普通合法硬链接与受管输出硬链接拒绝、文件替换；Conversation/Workspace 永久删除覆盖已发布与孤儿 spool、失败 Run、跨 owner 隔离、失败注入重试和重启。后端 724 项、公共契约 30 项、Web API 8 项、重复生成一致性及类型检查通过。未验证生产副本，未执行生产迁移，未开放生产 Shell；未做全局 GC。

### 2026-12-14 本地集成复验

Linux x86_64 上的候选工作树以 `b6b9ba8` 为基线，包含用户原有的未提交 staging 和本轮修复。独立复审确认 Standards 5/5、Spec 4/4 的问题均已解决，无剩余 P0/P1。下表汇总各轮结果，审计整改后已重建并复验 Linux staging 及串行全量 Playwright；Web 单测、公共契约测试、Rust、D0 和合成恢复沿用整改前的对应轮次，命令与失败记录见[集成证据](work/h2/evidence/integration-2026-12-14.md)。

| 范围 | 验证结果 |
| --- | --- |
| 版本固定与迁移 | 主执行者和 `ask_expert` 在显式同步前使用实例的旧配置，同步后使用新配置，历史 Attempt 和 ExecutionSnapshot 不变。空库和两组 0028 合成副本升级到 0029 单 head，5 份合成基线全部恢复通过（5/5），外键违规 0 |
| 后端、CLI 与 Web | 后端 558 项通过、9 条警告，CLI 103 项、Web 145 项、公共契约 28 项通过。Web 类型检查和构建通过，OpenAPI 与 TypeScript 生成前后 4 份产物一致。本轮 Ruff 检查后端 228 份文件及路径脚本和 CLI 测试 2 份文件，均通过 |
| 浏览器 | 后端全量结束后串行运行 Playwright。复验时验收脚本临时导出的 `SYNCORE_DATABASE_URL` 让恢复 Host 与普通 Host 共用测试库，40 项通过、2 项失败、1 项跳过。对照确认后移除该设置，未改项目代码，42 项通过、1 项视觉基线按条件跳过，`unexpected` 和 `flaky` 均为 0 |
| 导入边界与日志 | Desktop 启动适配器按文件授权，CLI 越界和同名源码目录反例通过。Host 日志 21 项、Node 11 项通过。前轮 D0 与 staging 验证成功、失败、普通取消的结构化事件、关联 ID、脱敏、落盘位置和保留策略，退出后复查日志通过。D0 两种模式均观察到取消超时，请求关联由[后端日志测试](../app/backend/tests/test_host_logging.py)另验 |
| Linux X11 D0 | Rust 8 项、fmt、Clippy 与构建通过。真实窗口关闭和 SIGTERM 两种模式下的双端日志、进程回收和两张窗口截图目检均通过 |
| Linux x86_64 便携 staging | 打包测试 21 项通过。审计整改后已重新完整构建并重定位验收：110 个锁定分发、7 个关键导入与 14 项验收通过，数据库、日志、缓存和运行数据位于隔离根，安装树初始化和退出后均为零变化 |

### 2026-12-14 合并后 CI

PR #6 合并为 `239b862` 后，Windows E2E 暴露会话切换竞态。PR #7（`cc5925e`）修复后合入 `c655be1`，该提交的 [main CI](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49250580257) 7/7 通过：Windows 工作台作业 9m13s，ubuntu 作业 5m16s。失败运行 [49242122808](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49242122808) 作为修复前证据保留。

### 历史验收

下表仅记录各次验收时的结果。PR #6 在 `3a60caf` 上的 [7 项 CI 检查](https://github.com/Venus-Gan/syncore-ylx/actions/runs/48714237971)只覆盖该提交；合并后的最终覆盖见上节。

| 范围 | 结果 |
| --- | --- |
| H2 功能 | F01–F10 原验收覆盖 Expert CRUD、直属多 Conversation、WorkspaceExpert、RunAttempt/Snapshot/Invocation、参与者与请求级 RunComposition、主执行者切换、MemoryCommit 与 `ask_expert` 已接通 |
| 后端与前端 | 后端 499 项、前端 145 项、公共契约 28 项、CLI 99 项通过 |
| 浏览器 | Playwright 42 passed / 1 skipped（视觉快照按设计跳过）；其中 H2 验收 11 条，auto fixture 断言无 `/profiles` 请求和 console/page error |
| 迁移与恢复 | 0018 空库与真实生产只读副本升级到 0028；旧 0022/0024 补表、单 head、迁移前后备份与恢复演练通过 |
| 生产冒烟 | 正常 Host/API 冒烟通过；生产数据库 integrity 通过、外键违规 0 |
| 真实外部 Provider | 2026-12-10 在 0028 隔离数据根补跑通过：Workspace/Expert 真实 Run、HITL、Artifact、checkpoint 与 Snapshot prompt/hash |
| CI 独立复核 | PR #6 运行 48707127593 全绿；Windows 删除失败经 Handle 证据确认为 Vite watcher 目录句柄，修复后全量通过 |
| 删除生命周期复核 | 关闭顺序、关闭失败保留、两类 quarantine 启动重试、SQLite 门禁反例与历史 fake 泄漏均通过；本地后端 499、CLI 99、契约 28、前端 145、Playwright 42 passed / 1 skipped；PR #6 运行 48712743491 全绿，Windows 后端 487 passed / 12 skipped、E2E 42 passed |
| Desktop D0 Linux PoC | Rust 5 项、fmt/Clippy/build 通过；真实 X11 窗口、token/bootstrap、fake Run/SSE、窗口关闭和 SIGTERM 回收通过；不含生产打包或真实 Provider |
| Desktop Linux staging spike | PBS CPython 3.13.11、110 个目标依赖版本与 7 个关键导入通过；重定位、清空环境、空库初始化、静态首页、bootstrap、fake Run/SSE 与 SIGTERM 通过。原摘要排除了字节码，撤回安装树不变的结论 |

证据摘要、可复现命令和边界见[H2 证据索引](work/h2/evidence/README.md)，完整过程记录见[工作台历史](history/agent-workbench/2026-12.md)。

## 4. 未验证与已知风险

- H3 的 ignored/非 Git 写入仍无法完整归因，相关 ChangeSet 保留 `complete=false`，报告为 `unverified`；Windows/macOS Shell、规模性能、真实 PID 回绕和 0028 → 0035 的生产迁移/恢复未验证。
- 0029 只回填与专家定义同版的实例。落后且无法还原配置的旧实例保留原版本和覆盖，阻止新执行，须显式同步。此次仅使用隔离数据，未验证真实生产副本升级到 0029，未升级生产，也未复验真实外部 Provider。
- Windows CI 已覆盖 `c655be1` 的工作台后端与浏览器 E2E；未做 Windows/macOS 桌面端、安装包或真实产品验收，CI 结果不等同于桌面支持。
- Desktop Shell 仅 Linux X11 开发态通过；staging spike 不等同生产 sidecar。Wayland、Windows/macOS、Tauri bundle、生产 Python sidecar、真实 Provider 桌面链路、强杀/崩溃回收、原生权限、安装包、签名、Updater 和完整升级恢复未验证。
- 删除前关闭顺序已通过 HTTP 与 fake runtime port 及 Windows CI 验证，但真实 Octop `aremove_agent` 的内部资源释放仍未单独做 Windows 真实 Octop 验收。
- 团队编排不属于 H2，未实现也未验收。
- 后端全量与 Playwright 串行执行时通过；此前二者并行时出现过一次 `expert_runtime_init_failed`，串行矩阵未复现，保留为环境并发风险。

除上述范围外，不把规划能力、上游 README、空 DTO、导航或 Fake 结果当作已完成事实。

## 5. 活动工作

H4-R1-S3（#22）、H4-R2-C1（#23）和 H4-R3-B1（#28）已集成到 H4 分支，H4-R2-C2（#24）待集成。详见[H4 工作区](work/h4/index.md)。H2 与云灵汐 UI/UX redesign 已随 PR #6 合并（`239b862`），合并后 Windows E2E 竞态由 PR #7（`cc5925e`）修复并合入 `c655be1`，主干 7/7 CI 通过。H3 的 8 张实施票为 GitHub Issues #8–#15，均已在 H3 分支集成验收并关闭，S8 frontier 已清空，并随 PR #16 合并 main。生产 Shell 仅对持有有效冻结 ToolchainGrant 的 Run 开放，`bash`/`execute` 仍禁用；已合并 main（PR #16），尚未部署，也未执行生产迁移。最终结论见[H3 收尾](work/h3/closeout.md)，依赖与验收见[H3 工作区](work/h3/index.md)。

## 6. 维护规则

- 阶段、功能 head、生产 revision、验证结论或活动工作变化时，只更新本文件及其直接证据链接。
- 根 README、roadmap、模块 overview、spec、ADR 和 Runbook 不复制当前 head 或生产 revision；历史切片使用“该切片完成时”表述。
- 修改迁移链后同步更新 `app/backend/src/migration_revisions.py` 与本文件的 `FUNCTIONAL_HEAD`，并运行 `python3 scripts/check_docs.py`。
- 模块功能明细、历史过程与发布记录分别由模块 overview、`docs/history/` 和 `docs/changelog.md` 承担。
