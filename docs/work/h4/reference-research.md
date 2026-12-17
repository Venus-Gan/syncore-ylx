# H4 一手源码调研｜长任务恢复、控制与真实 Eval

> 本文供 H4 设计评审、拆票和验收人员使用。状态为调研完成，建议待决，未实施。
> 本轮只新增本文。目标以 [H4 Spec](../../specs/local-harness/h4-run-reliability.md) 和 [执行模型](../../specs/local-harness/execution-model.md) 为准。本文沿用 [H3 一手源码调研](../h3/reference-research.md) 的证据体例。
> “源码事实”指下列版本中可定位的行为。“推断”给出前提和风险。“建议”供讨论，不扩大已验收范围。文中的“未见”仅指所查链路。

## 0. 结论先行

1. **先定义可恢复点。** `octop-harness 1.0.14` 对有 checkpointer 的图默认传 `exit`。强杀可能只剩上一次退出的状态。即使逐步同步保存，恢复未完成工具也可能重新进节点。必须在真正执行前查副作用记录，不能靠 thread 存在放行。
2. **先收紧已有 retry。** Host 已有重试和人工结算。重试沿同一 Conversation 重新发送原文并复制旧快照。启动会取消通用审批，Shell 授权又有独立状态。H4 要区分继续图、重试意图、重新授权和允许重放四种决定。
3. **steer 要有交付回执。** 内核能追加消息，也能安装中间件。运行中改 checkpoint 没有当前步骤消费保证。先做持久 queue，再开放主 Agent 可证明的模型请求边界。
4. **写等待与事件推送要分开验收。** WAL 同时只有一个写者。现有非持久 delta 也写 `Run.seq`，移出事件循环后可保心跳和已提交事件，新序号仍要等写锁。多锁获取中途取消还会留下已取得的锁。
5. **先修计量口径。** Run 累计 usage 被复制进终态 Attempt，再按 Attempt 求和会重复计费。模型重试、无 usage、子调用和摘要请求都需要独立计量。
6. **复用已有事实。** `execution.*`、`invocation.*`、部分 `run.interrupted` 已存在。为 `process.*` 再发一次全量输出会破坏 H3 脱敏、序号及体积约束。
7. **备份的首要问题是重定位。** 已有在线备份、可选 checkpoint 与所有权检查。快照留有路径，恢复副本可能仍指向原目录。应先证明副本无法写回原数据，再谈可恢复执行。
8. **H3 smoke 只能作为两组种子。** 先冻结判据、预算和样本分母。框架确定性、安全底线与真实模型质量分别出结论，不能用一次成功或多次重试中的最佳结果代替成功率。

## 1. 调研基线与当前 Syncore 接缝

### 1.1 源码事实与定位约定

| 来源 | 核对版本 | 本文代码路径起点 |
| --- | --- | --- |
| Syncore | `3341ba796282ea2d0312d3b4bc69dee6cddfbf57` | 后端省略 `app/backend/src/`，测试和脚本标全仓内路径 |
| Octop | `3935f8438b3d9c0e7eb5c690516e52e3d97cd1fe` | 仓库根，区分产品网关和已安装内核 |
| ZCode | `a4b4445141eb7d3b3e99eada9292775383bfc44e` | 仓库根，重点为 `apps/zcode-cli/packages/` |
| Codex | `5d4f487e643d17c7eb0d04617631866998b44823` | 仓库根 |
| DeepSeek Harness（DSH） | `3c8592f5417a5cb74e52832ac656260f3a3b58ee` | 仓库根，研究指定提交，不推断运行中插件配置 |
| 安装包 | `octop-harness 1.0.14`、`octop-memory 1.0.8`、`langgraph 1.2.25`、`langgraph-checkpoint 4.3.2`、`langgraph-checkpoint-sqlite 3.1.3`、`deepagents 0.7.44`、`langchain 1.5.2` | 按安装包目录及源码行号引用，版本核对各发行包的 `METADATA` |

### 1.2 变更影响与责任

[交付计划](../../specs/local-harness/delivery-plan.md) 第 37–39 行把 H4 分为 R1 恢复、R2 控制与预算、R3 观测与回归。按[模块设计](../../architecture/module-design.md) §2–4、[ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md) 与 [ADR-0032](../../adr/0032-h3-sandboxed-coding-evidence.md)，建议按下列生产者与消费者拆分。

| 契约 | H3 后的生产者与接缝 | 消费者和实施时需联动的产物 |
| --- | --- | --- |
| 意图、快照、Attempt | `application/runs/admission.py:103-158` 在锁内重读组合，解析策略、工具链与请求。`domain/execution.py:79-132` 从 scope 校验策略，`domain/run_attempts.py:38-70` 固定终态与父关系 | application/runs 拥有准入和控制，persistence 迁移与旧快照兼容，HTTP 变更联动 FastAPI、OpenAPI 快照和 TypeScript 客户端 |
| 运行时 | `runtime_port.py:1-7` 仅转出 `application/runs/ports.py:87-125`，目前有 stream、cancel、删除和用量等。`runtime/octop/adapter.py:138-158` 只在确保 Agent 时持 runtime 锁，流上投影 Attempt | Host 负责控制和准入，Octop adapter 与 `runtime_fake.py:91-186` 同步能力声明。Fake 写的 checkpoint 不能验证实际图恢复 |
| 执行证据 | `application/runs/execution.py:12-34` 定义 start、events、wait、cancel、close。`application/runs/change_set.py:21-31` 定义基线到收尾。`composition/host_shell.py:150-197` 装配调用 | journal、SSE、RunTrace、Artifact、备份、Eval。持久事件与日志字段变化需核对公共契约、生成物、版本及旧读者 |
| 所有权 | `persistence/runtime_identity.py:69-83,99-105,144-154` 分别映射 Workspace、直属 Expert 和参与实例，参与实例使用 Workspace 记忆命名空间 | 主执行与子调用、清理、恢复都按 owner 和实例校验。[H3 收尾](../h3/closeout.md) §5 仍保留 ignored 写入、非 Git、平台和规模限制 |

## 2. 持久副作用与显式恢复

### 2.1 源码事实对比

| 来源 | 实际恢复单位与证据 | 能证明的边界 |
| --- | --- | --- |
| DSH | `packages/core/session/src/repair.ts:29-39,131-192,202-211` 根据有无 `tool/call` 区分未开始与结果未知，补合成结果。`packages/session/session-data-persisted/src/index.ts:76-87` 在开放 Session 前校验并追加闭合事件。`packages/core/agent-loop/src/agent.ts:350-376` 在活步骤异常时也补结果 | 适合恢复对话协议和标注不确定性，缺失结果仍需对账 |
| Codex | `codex-rs/core/src/context_manager/history.rs:1324` 调用 `codex-rs/core/src/context_manager/normalize.rs:61-151` 补缺失输出，函数调用可得到 `aborted`。`codex-rs/core/src/session/daemon_recovery.rs:12-36` 恢复中断轮次归属时明确存在配置缺口 | 模型历史能配对，无法据此证明命令未产生效果 |
| ZCode | `apps/zcode-cli/packages/core/src/runtime/methods/streaming-recovery.ts:151-162` 保存已提交工具调用锚点，`apps/zcode-cli/packages/core/src/runtime/methods/streaming-tool-synthetic-result.ts:13-54` 区分 `not_executed` 和 `unknown_execution_state` | 这是流恢复语义，不能推成跨进程幂等保证 |
| Octop | `src/octop/infra/agents/manager.py:2335-2360` 以 Agent、thread 加执行锁，跟踪调用并转发 HITL 决策，finally 关闭流 | 可借鉴同线程串行和关闭，不足以证明 Host 端审批仍有效 |
| 安装内核 | `octop_harness/agent.py:644-657,694-720` 保存进程内请求配置，缺失时回退到 thread。`octop_harness/protocols/langgraph.py:231-253` 传 `Command(resume={"decisions": decisions})` | 这是回答已暂停的 interrupt。没有自动还原 Host 当前 Attempt、授权和工具上下文的承诺 |

### 2.2 checkpoint 究竟停在哪一步

**源码事实。** `octop_harness/agent.py:2154-2196` 先看显式 checkpointer 或禁用，再复用 Memory，最后尝试 `AsyncSqliteSaver`，打开失败可无 saver。`runtime/octop/checkpoints.py:17-38,47-73` 是删除接口，同时识别 `checkpoints.sqlite` 和 `memory.sqlite`。仅找到文件不足以证明有对应 checkpoint。

`langgraph/pregel/main.py:3233` 的图默认值是 `async`。但 `octop_harness/protocols/langgraph.py:22-32,185-192,213-218,245-252` 在有 saver 且未显式传参时读取 `OCTOP_CHECKPOINT_DURABILITY`，默认及非法值回退为 `exit`。`runtime/octop/stream.py:52-89` 没有显式覆盖。下表假设模型在步骤 S 产出工具请求，S+1 执行工具，且没有另一个写者推进 thread。

| 场景 | 源码事实 | 推断及恢复限制 |
| --- | --- | --- |
| `exit`，工具中途强杀 | `langgraph/pregel/_loop.py:534-559,1287-1340,1548-1565` 平时保留内存写集，顶层退出路径才提交当前 checkpoint 与 pending writes | 强杀不运行退出逻辑。磁盘可能只有前一次调用或上次 HITL，首次调用甚至为空，不能假设必有 S |
| 可清理的取消、异常或 interrupt | `octop_harness/agent.py:525-593` 协作停止迭代。`langgraph/pregel/_loop.py:1548-1573,2192` 注册退出处理。Host 在 `runtime/octop/stream.py:149-163` 排空 HITL 流 | 若退出与持久化完成，可见最近完成的步骤及部分任务写集。若正处 S+1，通常是 S 的状态加已完成任务结果。取消清理再次中断、写失败或无 saver 均须重新读证据 |
| 显式 `async` 或 `sync` | `langgraph/pregel/_loop.py:779-789,1414-1420` 提交步骤。`langgraph/pregel/main.py:3575-3580` 同步模式等待 checkpoint future | `async` 强杀可能落后，`sync` 缩小窗口。两种模式都不能原子提交外部执行与图状态 |
| 从可用状态继续 | `langgraph/pregel/_loop.py:685-696,853-871` 复用匹配的已完成写集，未完成任务可再执行或走错误处理。`langgraph/types.py:983-1006` 说明 interrupt 从节点开头重入。`langchain/agents/factory.py:2025-2033` 可对待执行调用分别 `Send` | 只有实际恢复图且调度到未完成任务时才可能再次执行。已保存的兄弟任务可跳过。重启 Host 本身没有主动重跑工具。显式选旧 checkpoint 也不能假定带有最新写集 |

**关键反例。** S+1 已写文件但尚无结果，随后 Host 被强杀。若只保存上轮状态，重发原文可能生成全新的调用 ID。若 S 已保存，续图可能以相同 ID 重入。两条路都要在工具真正落地前拦截。`sync`、按 ID 去重、补 `aborted` 各自只能覆盖一部分。

### 2.3 Syncore 现状与冲突

1. `main.py:133-156` 先调用 `store.interrupt_active_runs()`，随后补 ChangeSet。`store.py:1522-1558` 与 `persistence/repositories/run.py:373-385,443-493` 在同一事务把活动 Run 转为 interrupted，按当前 Attempt 扫持久 `tool.started`、结果、unknown 标记和结算事件，生成 `backend_restart` 错误，推进 Attempt 并重算 Run。兼容无 Attempt 表路径会跳过这部分。该扫描不覆盖任意子调用、进程和双审批孤项，也未在这里追加 `run.interrupted`。
2. `persistence/repositories/approval.py:224-230` 取消通用 pending/responding。此启动事务没调用 Shell 的 `cancel`。`store.py:1107-1128` 只取每个中断 Run 最近中断 Attempt。`coordinator.py:83-110` 与 `composition/change_set.py:139-155,217-255` 对有 Shell 启动证据且缺产物者补 `baseline_lost`，已有结果不覆盖，无 Shell 证据跳过。`composition/change_set.py:82-94,402-455` 按 Attempt 合并历史元数据。缺基线不能用重启后的工作树倒推原始 diff。
3. `api/routes/runs.py:35-55` 的 `/retry`、`/settle-unknown` 与审批路由、`coordinator.py:173-210` 已有 retry、人工结算与审批。`store.py:637-659` 只检查最近 Attempt 的 unknown 并取原始用户消息。`persistence/repositories/attempt.py:146-167` 复制快照字段、校验冻结工具链、生成新快照和父链接。`domain/run_attempts.py:48` 甚至包含 succeeded。该路径绕过新建 Run 的完整准入，继续使用 Conversation thread，不保证空历史或从特定步骤续跑。
4. `store.py:1560-1602` 已有 `no_effect/handled/abandoned` 人工结算，写 `run.unknown_side_effects_settled` 后清 Attempt 汇总位。它没有逐调用选择，也未授予重放许可。`persistence/repositories/attempt.py:324-334` 将最近结算事件附回读模型。
5. `approval_actions.py:143-248,279-309` 规范化 HITL、计算动作摘要并生成 decisions。`persistence/repositories/approval.py:89-145,233-255` 校验通用审批并条件领取。`application/runs/api_use_cases.py:84-99` 先校验 Shell hash 并决策，再调用通用恢复且不再传这两个 expected 字段。两步间可崩溃。`db_models.py:632-645,669-684` 两个唯一键分别是 Run 加 interrupt、Run 加 tool call，跨 Attempt 复用 ID 必须显式处理。
6. `runtime/octop/shell.py:106-128` 区分 standing 和升级命令。升级路径在 `interrupt()` 之前请求审批，重入也会运行这一段。`composition/host_shell.py:61-74,150-197` 复用匹配的 pending/claimed，拒绝 consumed，先建基线再消费授权。`persistence/repositories/shell_approval.py:106-198` 条件推进 pending → claimed → consumed。随后 `application/runs/record_execution.py:88-106,128-135,178-210` 在 backend.start 前写 `tool.started`，之后才有 `execution.started`、退出与工具结果。已消费但无启动事件是单独的崩溃窗口。
7. `persistence/repositories/run.py:401-441` 在递增 seq 的写事务内按 `execution_id` 防重复登记。`runtime_events.py:101-112,136-166` 也可从模型工具片段投影 started。两种信号的证据强度不同。`domain/execution.py:402-427` 和 `application/runs/record_execution.py:145-210` 允许进程结果带 unknown，非零退出或取消不证明没有写入。

**需优先回归的分支。** `application/runs/loop.py:456-474` 的 `unknown_tool_result` 只传 reason，相邻子调用分支显式传 `unknown_side_effects=True`。同文件 535–540 行把缺省值转为 false，`persistence/repositories/attempt.py:286-291` 写入 Attempt。推断若普通未配对工具走到此前一分支，仅凭最近 Attempt 布尔位可能放行 retry。应按持久未结明细构造反例，不能从 interrupted 文案推断已设阻塞位。

### 2.4 建议给 R1 的最小事务边界

| 所有者 | 只保存的事实 | 崩溃后如何消费 |
| --- | --- | --- |
| Approval 与 ShellApproval | 用户同意的具体动作、期限、绑定、领取和一次性消费 | 未执行的授权失效或重新审批。保留旧记录，拒绝旧响应。不能把 consumed 解释成进程已启动 |
| SideEffectRecord | 每次实际可能对外写入的调用。绑定 Run、Attempt、主或子 Invocation、调用 ID、动作规范化版本、scope 与配置。关联原授权、execution_id 和来源 effect | accepted 表示已受理但未放行。started 表示已持久放行，允许随后进入外部调用。只有能证明没有越过放行点才可按未启动结算。缺证据从严 unknown |
| ProcessResult、Artifact、ChangeSet | 进程身份与退出、文件证据和基线限制 | 引用证据决定执行是否已知。已知失败也可能保留部分写入。未知归因与不完整 diff 分开表达 |
| RunEvent 与 RunAttempt | 单调事件和聚合状态 | 同事务写 effect 与对应事件，按所有未对账记录派生阻塞位。历史 Attempt 无明细时保留原 unknown，不能补造精确调用 |

- **可吸收** DSH 和 ZCode 对未开始与结果未知的区分。建议把 Shell consume、放行记录和现有启动占位合为一个短事务，提交后调用 backend。文件写工具在实际 handler 前后包裹同一端口。`octop_harness/middleware/tool_guard.py:40-60` 展示 `awrap_tool_call`，必须验证拒绝、HITL 中断和重入时的包裹顺序。禁止把等待用户时长算作工具已执行。
- **需改造** 启动先冻结准入，逐项检查活动调用、子调用、残留授权和已有退出证据，再关闭 Attempt 与基线。对账追加不可变决定，保留 unknown 的原始原因，按 effect 列出已处理范围。丢弃或已处理不能自动重放。确需重复执行时要求明确幂等依据、用户确认和新记录关联，动作 hash 相同不足以证明幂等。
- **建议** 普通同进程 HITL 留原 Attempt。已 interrupted 后显式 resume 新建同 Run 的 Attempt，绑定精确 `thread_id/checkpoint_ns/checkpoint_id`、图版本、任务及中断身份、旧 Attempt、事件水位与配置。重读 scope、策略、revision、工具链、所有未决副作用、线程是否已推进和当前会话占用。旧配置无法安全重建、断点不匹配、已出现后续意图或缺授权时返回稳定 409 原因。换配置或重新规划走新快照，不继承旧授权。
- **不采用** 自动重放或把未知工具结果伪造成成功。已知已完成但图缺结果时，仅在能验证调用身份并安全返回原结果时复用，否则停止续图。retry 也要核对旧副作用并显式选择干净分支或经核验历史，避免自动重送已完成动作。

## 3. queue、steer、interrupt 与取消

### 3.1 源码事实对比

| 来源 | 排队与安全点 | 停止和恢复边界 |
| --- | --- | --- |
| DSH | `packages/core/agent-loop/src/agent.ts:168-187,286-298,347-383` 的 followup 投 next-turn，steer 投 next-step 并唤醒，inject 不唤醒。步骤结束再查 next-step | 同文件 189–198、394–402 行通过 abort、keepInbox 和归还领取项处理停止，已 abort 后的新唤醒输入指向下一轮 |
| Codex | `codex-rs/tui/src/chatwidget/input_flow.rs:148-188` 提供客户端排队。`codex-rs/core/src/session/turn_input.rs:1089-1141,1191-1202` 校验预期 turn 后写 pending，`codex-rs/core/src/session/turn.rs:557-580` 取输入 | `codex-rs/app-server/src/request_processors/turn_processor.rs:1590-1622` 对指定 turn 等完成或中止再应答，启动期空目标另走提交确认。客户端队列不能代表 Host 已持久受理 |
| ZCode | `apps/zcode-cli/packages/core/src/runtime/methods/steering.ts:71-127,232-300,484-572,1396-1416` 区分 guide 子序列 FIFO 和后续 queue，保留预留项并记录降级。`apps/zcode-cli/packages/core/src/runtime/methods/turn-guide-drain.ts:9-26` 在模型步骤边界检查 abort，覆盖纯文本收尾 | `apps/zcode-cli/packages/core/src/runtime/methods/interrupt-marker.ts:24-64` 区分取消工具和停止标记。`apps/zcode-cli/packages/core/src/runtime/methods/steering.ts:623-640,650-709` 持久取消先于移除，并区分预留和提升 |
| Octop | `src/octop/infra/gateway/steer/coordinator.py:121-165,401-552,624-647` 按 thread/turn 管进程内队列，检查来源、字节、深度与取消。`src/octop/infra/gateway/ws/ws_channel.py:241-251` 关流后取 continuation | `src/octop/infra/gateway/steer/coordinator.py:670-746` 在 HITL 暂存，续轮入队成功再移除。进程内队列不能直接满足重启要求 |
| 安装内核 | `octop_harness/agent.py:833-871` 的 `aappend_messages` 保留消息 ID、补时间戳并调用 `aupdate_state`，文档语义是下一次模型轮次可读。`octop_harness/config/__init__.py:798` 与 `octop_harness/agent.py:1799-1802` 支持自定义 middleware | `octop_harness/manager.py:434-438,455-469` 暴露取消与 HITL。`octop_harness/agent.py:386-394,438-439` 的 checkpoint activity 和 MCP 工具注入没有提供活跃流安全消费回执 |

### 3.2 Syncore 现状与竞态推断

- `db_models.py:329-338` 按 Conversation 和 operation 去重，并以部分唯一索引限制 pending、running、waiting_for_approval、cancelling。`store.py:804-837` 对同 operation 异文冲突、活动 Run 及插入竞争做处理。`application/runs/api_use_cases.py:49-63` 的 create/action 经准入。尚无持久“下一条输入”的独立身份。
- `application/runs/loop.py:187-193,288-310,355-394,508-540,620-656,665-714` 用 Run 级 task、终态锁、cancelling 条件迁移及协作取消宽限期，超时才 cancel task。待结工具与子调用可导向 interrupted。`store.py:891-910` 明确 cancelling 只属于 Run。终态写、审批清理、发事件仍跨事务。
- `runtime/octop/adapter.py:157-158` 投影 Attempt，但 `application/runs/loop.py:419-430` 的用量和一般工具事件仍经 run_id 写入。`application/runs/journal.py:65-101` 可在缺参数时取当前 Attempt，`store.py:916-937` 仅对 execution 类和带 execution_id 的工具事件强查活动 Attempt。推断一旦重开、引入线程等待或旧回调晚到，重新推导身份可能误归新 Attempt。旧任务的 `pop(run.id)` 也要核对任务所有者。
- `application/runs/journal.py:13-14,152-195` 合并 durable、buffer、live，用 `run.reset` 处理缺口，读到任一终态事件就返回。`api/sse.py:11-25` 使用 Run 与 seq 组成 SSE id，断连只结束订阅。推断从零重放包含旧终态的重试 Run 时可能提前退出。必须用无缺口的旧终态样本覆盖，不能只测重连最新一条。

### 3.3 建议的统一条件写入

每条控制输入保存 Conversation 内递增序号、独立 operation_id、来源、类型、目标 Run/Attempt、期望版本、入队内容引用与结果。原 Run 的 operation_id 保留为意图关联。同键同内容返回原回执，异内容或异目标冲突。建议采用以下语义。

| 输入 | 事务内条件与决定 | 事务外动作及迟到处理 |
| --- | --- | --- |
| queue | 持久受理到待执行列表，不占第二个 pending Run。当前轮结束、无未决风险且队首仍有效时，领取、创建下一 Run、绑定消费结果使用同一事务 | 重新准入并核对用户选定的组合版本。已取消、中断或存在 unknown 时先保留待确认。重启仅恢复列表和领取状态 |
| steer | 仅指向当前 running 主 Invocation，绑定 Attempt 和安全点序号。HITL、取消中、旧目标、无能力时拒绝或经明确策略转队列并回执 | 主图在完整工具结果之后、下一模型请求前读取。使用稳定消息 ID，区分 received、claimed、applied，提交后崩溃需查图中消息水位。没出现下一请求时不得声称已生效 |
| respond | 在 waiting_for_approval 上同时核验 Attempt、interrupt、动作摘要、期限与单次权利，领取成功后只派发一次 | 同 Attempt 恢复。若取消先赢则拒绝，若领取先赢仍须在实际执行前再过取消和 effect 检查 |
| interrupt | 写停止意图，禁止新模型、工具和子调用。保留活动占位到进程树及调用结算完毕 | 到安全点保存断点，Attempt 结为 interrupted，另给可恢复性及原因。未能保存或有 unknown 时允许中断，禁用直接 resume |
| cancel | 利用现有 cancelling 和条件更新。重复命令按回执幂等，不在持锁期间等待执行任务 | 执行句柄、Invocation、输出和 ChangeSet 结算后才给 cancelled。缺明确证据走 interrupted + unknown。旧 executor 只能补历史证据，禁止写新终态 |

**取舍。** 吸收 Codex 的目标校验、ZCode 的显式降级和 DSH 的两种投递目标。改造 `runtime/octop/agent_factory.py:64-101` 增加主图安全点扩展，先用中间件验证工具批次、纯文本尾部及模型重试时恰好消费一次。工具包装器可检查停止信号，但覆盖不了纯模型轮次。未验证前拒绝即时插话或明确排队。禁止并发改活动图、把 steer 伪成审批答案、直投子 Agent 或热切换当前执行者。

**顺序约束。** 状态条件、事件序号与归属校验同事务提交。广播按 Run 的 seq 串行，旧 Attempt 终态只结束历史段，订阅追平当前水位且当前 Run 终态时才关闭。若增加新的活动态，必须同步更新部分唯一索引、迁移、启动扫描、SSE 和客户端，不能只扩 DTO 枚举。

## 4. SQLite 写事务与共享实例锁

### 4.1 源码事实对比

| 来源 | 并发机制 | 对 Syncore 的启示 |
| --- | --- | --- |
| Octop | `src/octop/infra/db/pool.py:40-93` 用单连接、`threading.RLock`、WAL、30 秒 busy timeout，事务先 `BEGIN IMMEDIATE` | 可借鉴读改写提前争写权，不能把阻塞锁搬到 asyncio 线程 |
| ZCode | `apps/zcode-cli/packages/adapters/src/storage/session-store/migration-runner.ts:52-123,141-144` 启动迁移临时缩短 native busy timeout 至 25 ms，异步等待获取 immediate，退出恢复配置 | 说明等待策略可分层。该实现范围是迁移，不能据此宣称所有写都异步 |
| Codex | `codex-rs/state/src/runtime.rs:105-106,389-408,453-460` 使用 sqlx SQLite 池，异步管理连接与超时 | 可分配专用执行资源，连接数量不改变单写者约束 |
| DSH | `packages/session/session-persistence-sqlite/src/sqlite.ts:49,408-424` 使用有超时的 DatabaseSync 并尝试 WAL。`packages/session-query/session-query-sqlite/src/index.ts:455` 显式开启 immediate | 写入串行及事务边界可借鉴，同步调用仍需检查运行线程 |
| 安装内核 | `octop_harness/agent.py:2160-2196` 后备 saver 用 aiosqlite 工作线程，Memory 可走另一条路径 | 仅隔离内核连接，不能替 Host SQLAlchemy 事务排队 |

`store.py:119-121` 同步 `create_engine`、`sessionmaker(expire_on_commit=False)`，没有显式池或异步驱动。`sqlite_config.py:6-28` 配置 `check_same_thread=False`、连接 timeout 15 秒，每连接设置 FK、WAL、`busy_timeout=15000` 和 `synchronous=NORMAL`。安装版 `sqlalchemy/dialects/sqlite/pysqlite.py:578-584` 对文件库默认 QueuePool，内存库另走 SingletonThreadPool。允许连接换线程不意味着 Session 可以并发共享。

[SQLite WAL 官方规范](https://www.sqlite.org/wal.html) §2.2–2.3、§4 指出读写可并行，同一 WAL 一次只有一个写者，长读可阻碍 checkpoint，NORMAL 在掉电时存在回滚窗口。`BEGIN IMMEDIATE` 的争用发生在事务入口，busy timeout 不是每次必等满的保证。Host 进程崩溃、机器断电需要分别界定。

### 4.2 Syncore 的同步调用清单

下表从 `async def` 入口向下追踪同步调用，按事务族归并。同步 FastAPI 路由、单独 CLI 和测试夹具不计入事件循环直接调用。写路径旁列读路径，因为锁等待或连接耗尽时后者同样影响 SSE。

| 入口 | 在事件循环上可达的同步工作 |
| --- | --- |
| 启停 | `main.py:81-133,156-163` 的 revision、迁移、bootstrap、旧 Provider 导入、中断恢复、收尾和 dispose。`coordinator.py:83-110` 恢复 ChangeSet。启动阶段尚未 yield，与在线请求分开度量 |
| Conversation 与 Run 创建 | `api/routes/conversations.py:38-153` → `application/conversations/use_cases.py:95-186` 创建、归档、改模型、参与者增删、改组合、删除。`application/runs/admission.py:103-158` 多次读身份、组合、配置并调用 `store.py:789-837` 写 Run、快照、Attempt 与初始事件。`composition/adapters.py:929-935` 随后再读 |
| 专家与实例 | `api/routes/experts.py:36-72`、`api/routes/workspace_experts.py:25-73` → `application/experts/use_cases.py:74-147`、`application/workspace_experts/use_cases.py:69-116` → `persistence/expert_service.py:139-190`、`persistence/workspace_expert_service.py:151-283`。实例 create、改配置、sync、归档、删除均持同步事务，仅 sync 第 225 行显式 immediate |
| Workspace 和 Provider | `application/workspaces/use_cases.py:96-190` 更新配置、归档和删除，`composition/adapters.py:248-307` 转同步写。`application/providers/use_cases.py:63-125` → `providers.py:542-646` 增改删、凭据操作及绑定检查，`store.py:875-880` 更新 revision。Secret 存取和 SQLite 是不同资源 |
| 运行控制 | `api/routes/runs.py:24-55`、`composition/adapters.py:901-981`、`coordinator.py:170-210` → `store.py:637-659,1177-1223,1365-1437,1560-1602` 重试、审批、Shell 决策和人工对账。命令后的 DTO 查询也会取连接 |
| 主循环与 journal | `application/runs/loop.py:288-310,342-430,476-508,524-560,620-656` → `store.py:882-945,1130-1162,1466-1472` 推进状态，写消息、Artifact、usage、审批、事件。`application/runs/journal.py:74-101,152-190` 同步查当前 Attempt、分配序号、查 Run 与 durable，再广播或等待心跳 |
| 子调用、Shell、ChangeSet | `application/runs/ask_expert.py:129-132,179-198,476-489` 查实例并写 Invocation。`composition/host_shell.py:61-74,150-197` 同步读写审批。`application/runs/record_execution.py:88-105,128-135,178-210` 经 journal 追加事件、同步保存 spool。`composition/change_set.py:82-94,217-315` 查询、写产物和事件，第 271 行移出的只是文件工作 |

### 4.3 锁的真实所有者与反例

| 路径 | 源码事实 | 风险推断 |
| --- | --- | --- |
| RunAdmission | `application/runs/admission.py:58-88,103-124` 有 Conversation、runtime 两个 `asyncio.Lock` 字典。会话在先，各集合去重排序获取、逆序放。参与实例主执行还加所属 Expert ID | 两个获取循环均在 `try` 之前。拿 A 等 B 时被取消，A 未进入 finally。锁内重读若改变目标集合也需重新获取 |
| ExpertCommands、WorkspaceExpertCommands | `composition/services.py:135-152` 注入同一 coordinator，`coordinator.py:148-161` 转 RunAdmission。`application/experts/use_cases.py:97-145` 用 expert_id，`application/workspace_experts/use_cases.py:76-115` 创建锁 expert_id，其余锁实例 ID | sync 还要读所属 Expert。`persistence/workspace_expert_service.py:111-124,210-266` 多条变更另查整个 Workspace 是否空闲，扩大冲突范围，不能用进程锁替代数据库复核 |
| AskExpertService | `application/runs/ask_expert.py:95-132,173-198,260-280` 私有 asyncio 锁按实例 ID 覆盖整个子调用，默认超时 300 秒。`runtime/octop/ask_expert.py:74-79` 调后端 | 同 ID 不同锁，不能与主准入形成同一临界区。直接换共享锁又会让整个模型等待阻塞配置与清理 |
| 其他锁 | `runtime/octop/agent_factory.py:33-61` 管加载，`application/runs/loop.py:511-526` 管终态，`composition/change_set.py:47-55` 管基线。`runtime_homes.py:26,145-161` 和 `secret_store.py:277` 有线程锁 | 线程锁与 asyncio 锁职责不同，worker 等 loop 回调而 loop 正等 worker 可形成环路 |

### 4.4 建议的临界区与验证口径

1. **先修获取中途取消。** 每成功 acquire 一把就登记释放，使用 AsyncExitStack 或从第一把开始的 try/finally。统一会话 → 排序去重的实例及所属 Expert → 短数据库事务。子调用也走同一实例锁表，重新验证 owner、revision、活动 Attempt，锁集合变化先全放再重取。
2. **选择有界写 worker。** 先按用例整体下沉同步单元，在线程内创建 Session、完成检查、写入、commit 或 rollback、关闭并返回不可变结果。可用 `asyncio.to_thread` 配合有界准入，竞争高时改专用单写队列。读池保留独立容量。禁止拆散一个 Session 的语句跨线程 await，禁止持 SQLite 写锁回调 loop、等待模型或获取实例锁。
3. **分开占用与执行。** 主准入和子调用在短锁内登记可检查的占用，释放后跑模型。实例变更同锁复核数据库占用，结束或启动恢复负责释放。若要求同实例执行全程串行，需另定排队或拒绝策略。父任务不能拿着子任务所需锁等待子调用。
4. **取消要等写事务落定。** 已在线程运行的写不会随 await 取消而消失。由独立任务持锁并持有 worker future，调用方用 shield 等待，取消时交给可追踪的收尾任务继续等到提交或回滚，再释放、通知并允许重入。对已提交但请求断开的操作按 operation 查询，不能盲重放。
5. **拆开 SSE 指标。** `application/runs/journal.py:74-96` 与 `persistence/repositories/run.py:401-425` 表明非持久输出也更新 Run.seq。外部写锁期间必须能送心跳、已提交 backlog，loop 定时器可运行。新 durable 事件在释放后按序追平。若要求锁内仍有全新 delta，需另定无全局 seq 的临时协议或预分配与断洞处理，不能绕过提交后广播。

## 5. RunBudget 与无进展检测

### 5.1 源码事实对比

| 来源 | 计量与硬限制 | 重复动作及无进展边界 |
| --- | --- | --- |
| Octop | `src/octop/infra/agents/settings/runtime_limits.py:134-200,283-292` 区分模型与工具重试、连续调用上限、max_iters。`src/octop/infra/gateway/process/usage_record.py:194-221,251-260` 追踪轮次 usage。`src/octop/infra/cron/script_run.py:177` 是脚本超时 | `src/octop/infra/agents/middleware/consecutive_tool_call.py:27-53,79-113` 用名称和序列化参数连续计数，**大于** limit 才停止。默认值 40 见 runtime_limits 第 49、158–167 行。这一层在产品仓，不能推成安装内核默认能力 |
| ZCode | `apps/zcode-cli/packages/adapters/src/exec/node-execution-adapter-run.ts:401-405` 将计时限定在子进程运行期。`apps/zcode-cli/packages/core/src/runtime/helpers/total-tokens-budget.ts:23-57` 维护余额与提醒，`apps/zcode-cli/packages/adapters/src/model/retry-budget.ts:20-61` 区分单次和无界重试 | `apps/zcode-cli/packages/core/src/runtime/helpers/model-anomaly.ts:23-54,64-89` 默认第 3 次相同签名预警，限制每轮警告总量。预警并不阻止下一次执行 |
| Codex | `codex-rs/core/src/exec.rs:119-155` 定义执行超时。`codex-rs/core/src/session/rollout_budget.rs:63-85,116-159` 查启动资格、记录用量和计价单位，`codex-rs/core/src/rollout_budget/work_gate.rs:13-33` 停止后拒绝启动 | `codex-rs/core/src/session/token_budget.rs:165-207` 另处理上下文余量和压缩。资源耗尽与目标停滞是独立判断 |
| DSH | `packages/guard/timeout-policy/src/index.ts:1-25` 要求工具响应 deadline，保留结算。`packages/core/agent-loop/src/agent.ts:355-360,566` 保留 max-tokens 结束原因 | `packages/guard/repeat-tool-reminder/src/index.ts:36-60,175-231` 默认连续 3、5、8 次提供提醒，有等待类例外，判定发生在 post-execute，拒绝的调用也可能经过 |
| 安装内核 | `octop_harness/request.py:56-72,158-159` 可覆盖 recursion_limit。`octop_harness/agent.py:2096-2114` 构建 Deep Agent，`deepagents/graph.py:1040-1046` 配置 9,999 步。`octop_harness/config/__init__.py:702-705` 默认模型重试 2 次 | `octop_harness/agent.py:1762-1769,1794-1801` 接入 ModelRetry 与自定义中间件。重试发生在流投影上游，递归步数无法代表请求数、成本或进度 |

在上述路径未见等同 H4 的“同一意图跨 Attempt、主子共享、按真实美元硬限并验证目标进展”的完整实现。各自的 timeout、上下文容量、加权单位或模型回复上限不能直接换算成 Run 的 wall-clock 与美元。未找到可直接照搬的 `max_no_progress_steps` 判据。

### 5.2 Syncore 计量事实与误差

- `runtime/octop/stream.py:75-89,143-158` 创建 ChatRequest 未显式设递归上限，正常流和 HITL 排空均处理 usage。`octop_harness/protocols/langgraph.py:123-148,272-276,325-351` 合并 wire 与消息 metadata，缺来源时不发事件，ID 可能退到节点加 step。`octop_harness/usage.py:28-36,58-76` 归一化输入、缓存、推理及输出。输入含缓存细分，total 为 input 加 output，细分不能再相加。
- `runtime_events.py:38-65` 在单流按 call_id 去重。`application/runs/loop.py:419-430` 经 `store.py:1158-1161` 更新 Run。`persistence/repositories/run.py:337-370` 累加七种桶与 calls，最多保留最近 128 个 ID。缺 ID 无法去重，同 ID 增量可能被忽略，跨轮节点加 step 也有碰撞可能。没有 usage 时 null 或保持已有累计值，中途取消已经花掉但未回报的部分不能算零。
- `persistence/repositories/attempt.py:284-291` 将 `run.usage` 复制给终态 Attempt。若两次独立花费分别为 10 与 7，可能读到 10 和 17，按 Attempt 再加得到 27。`application/runs/ask_expert.py:187-198,376-381,451-471` 用独立线程标识，合并子 usage 到 Invocation，并前缀化子工具事件。不能假设主 Run 自动包含子账。
- `application/runs/loop.py:120-153,422-430` 维护工具结果与 pending 集合。`application/runs/record_execution.py:88-105,193-210` 另记录 Host 执行。一个 Shell 从模型提议、实际执行到结果可能有多层表示，统计所有 started 会误计。`domain/policy.py:98-112,246-251`、`execution/bwrap.py:403-411` 和 `domain/execution.py:226-246` 是执行资源、单次超时与 preview/spool 配额，非跨 Attempt 总量。

### 5.3 建议的预算归属与扣减时刻

| 当前承载 | 缺口 | 建议的最小增量 |
| --- | --- | --- |
| `domain/run_composition.py:60-68,111-125`，`db_models.py:329-365` | 组合有身份、参与者与 revision，Run 有 usage，缺意图级上限与预占 | Run 保存预算版本、总限额、已结算和待结算量，用户调整保留操作与原因。组合只表达请求意图 |
| `db_models.py:368-401`，`store.py:775-804` | Snapshot 保存策略、权限、根、工具链与组合，缺执行预算 | 固化本次上限、定价版本、计时与重复判据版本。纳入快照校验，重试不能复制已失效的余额，旧记录显式标未采集 |
| `db_models.py:404-467`，`schemas.py:422-508` | Attempt/Invocation 有状态、时间、usage，未建独立逐调用账、停止原因、预算决定与恢复来源 | 按 Attempt、Invocation、逻辑调用、物理请求或 effect 唯一记账，聚合为读模型。保存来源 checkpoint、终止维度、阈值、观测值和质量 |
| `domain/execution.py:20-58`，`domain/run_attempts.py:38-48` | 无等待预算决定的状态 | 首版建议复用 failed 并附 `budget_exceeded`，资源未结清优先 interrupted + unknown。要等待用户则先定义占位、超时、重开及迁移，不复用工具审批 |

**扣减协议。** 每次放行在短事务里同时核对 Run 与 Attempt 两个剩余额度，按 `上限 − 已结算 − 在途预占` 取较小者。并行子调用争最后一个额度只能有一个成功。模型逻辑调用与实际请求分列，重试、摘要调用计入实际请求。Hook 不能观测内部请求时标覆盖缺口，不能宣称已硬限。工具在真实 handler 放行前计次，审批重入和重复事件不重复计。Invocation 创建时预占，进程以真实启动计次并另管并发峰值。

- `wall_clock_seconds` 建议从首次运行开始，包含模型重试退避、执行和后续 Attempt，等待用户是否暂停由 D5 决定。进程内用单调时钟，持久化已耗片段、UTC 截止与异常停机口径。并行子调用不重复累加父时间。
- `max_input/output/total_tokens` 用可信估计和明确输出上限预占，按实际结算。缺 usage 时保留未知和保守预占，记录覆盖率。`max_cost_usd` 只在可验证价格、缓存和计费单位齐备时启用，缺价格显示 unavailable，硬限无法证明则停止新增付费请求。不能把模型返回后的计数包装成绝不会超支。
- `max_output_bytes` 以实际读到的 stdout/stderr 字节累计，另列保留与丢弃量。达到硬限时停止新工作、要求回收并继续排空，保留退出与超出字节。H3 的 spool 截断默认仍适用，文件大小不能替代真实输出。

### 5.4 无进展的可检验定义（建议）

1. 连续重复按工具、规范化参数、目标作用域和输入版本计数，排除调用 ID 与时间戳。只存脱敏指纹。默认允许前 N 次，放行第 N+1 次前阻止。等待、分页和轮询按游标、状态变化与独立超时判断。
2. 无进展按一次完整模型步骤及其全部工具结果结算。编码例使用目标文件摘要、受信测试结果集合、失败数及验收项完成度。成功读取相同内容、交替调用不同命令但目标状态不变也计入。排除临时文件、输出噪声和仅改计划文字。
3. 若观测不完整，标记不可判定并使用时间和次数兜底。目标摘要曾出现过的 A→B→A 循环应保留窗口证据。没有可靠目标判据的任务只提示，禁止据此宣称业务失败。分别记录 recursion、重复、无进展、超支和无法计量。

## 6. RunTrace 扩展与按所有权备份

### 6.1 源码事实对比

| 来源 | 观测接缝 | 保存与恢复能借鉴的部分 |
| --- | --- | --- |
| Octop | `src/octop/infra/gateway/process/stream_project.py:124-125` 交给 `src/octop/infra/gateway/process/usage_record.py:211-237`，显式 usage 优先并按 key 替换重放 | `src/octop/infra/backup/system_archive.py:147-194,268-312` 组织版本 manifest、SQLite 快照、可选聊天与目录、数据库秘密清理。配置收录策略不可原样沿用 |
| ZCode | `apps/zcode-cli/packages/contracts/src/model/index.ts:118-152,187-194` 明确模型失败、重试原因和尝试上限语义 | `packages/shared/src/sqlite-migrations/backup.ts:13-64` 估算表大小并对迁移备份做表哈希。仅为迁移粒度 |
| Codex | `codex-rs/core/src/tools/handlers/plan.rs:85-96` 在有结构化参数的工具发送 PlanUpdate。`codex-rs/core/src/session/mod.rs:6525-6534` 有流错误事件 | `codex-rs/state/src/nfs_migration.rs:283-324` 暂存、同步目录和移走原库属于迁移替换机制。H4 仅借鉴校验、暂存，不移动原目录 |
| DSH | `packages/core/agent-loop/src/agent.ts:347-383` 保留 step 边界和合成工具结果来源。`packages/core/agent-loop/src/assistant-stream.ts:128-130` 允许 usage 缺失 | `packages/session/session-persistence-sqlite/src/sqlite.ts:133-138,286-305` 区分事务结果未知与缺库，保留可恢复记录。不能证明已打包所有 owner 目录 |
| 安装内核 | `octop_harness/protocols/langgraph.py:68-79,360-365` 可投影 state、custom、HITL 与 usage。`octop_harness/observability/langfuse.py:61-84` 支持请求增强与异步 flush | `octop_harness/middleware/checkpoint_backup.py:23-29,133-161,204-229` 为裁剪前的单文件备份提供策略、空间检查、临时文件与替换。没有跨 Host 的一致性保证 |

### 6.2 八类事件逐项追溯

**源码事实。** `run_trace.py:106-130,295-359,371-459` 从工具事件拼命令，结合 ChangeSet 给出编码报告，并列出 Invocation。commands 已用 Attempt、execution、call 三元组，通用 steps 仍只用 call_id 合并工具，审批展示还依赖 Run 当前状态。`schemas.py:511-520,620-630` 将 step.kind 限定为 tool、approval、artifact。以下最后一列为建议。

| H4 §4 | 上游信号与缺口 | 最小改造或降级 |
| --- | --- | --- |
| `model.request/retry/failed` | **部分**。`octop_harness/agent.py:1762-1769` 耗尽按 error 抛出，`octop_harness/middleware/model_retry.py:9-20` 并非每次重试通知。`runtime/octop/stream.py:117-177` 无完整请求生命周期 | 在实际模型请求内侧发 request/failed，在重试决策点关联前后请求、序号和延时。区分 SDK 隐式重试与 middleware，无法看见则标覆盖层级 |
| `context.compacted` | **部分**。`octop_harness/agent.py:957-995,2096-2114` 有手动压缩与摘要中间件，`octop_harness/compaction.py:285-304` 有状态更新结果。`octop_harness/protocols/langgraph.py:35-47,272-276` 过滤内部摘要消息 | 手动路径只在成功更新后发。自动摘要需中间件完成回调或带版本的状态证据，不能从 token 下降推断。记录前后量和原因，不记摘要原文 |
| `plan.updated` | **缺直接生产者**。`domain/policy.py:26-42` 生产工具白名单未含计划工具。`runtime/octop/stream.py:117-188` 未把通用 state 变成计划事实 | 仅消费带版本的结构化计划更新。首版可声明不可用，不为观测擅自增加工具或分析 reasoning |
| `process.started/output/exited` | **已有同义上游**。`domain/execution_events.py:9-48` 与 `application/runs/record_execution.py:115-136,193-210` 已有 started、stdout、stderr、exited，包含执行身份与退出摘要 | 由 `execution.*` 投影 process 步骤。保留分流和 sequence，持久部分只记边界、计数、截断和 Artifact 引用。禁止重复保存原始输出 |
| `invocation.started/completed/failed` | **子调用已有**。`application/runs/ask_expert.py:188-221,280-315,343-381,451-471` 另有 timed_out、cancelled、子工具事件。主循环 `application/runs/loop.py:288-310` 以 Run 启动 | 补主调用稳定身份或明确根映射，子调用保留 parent 和原始结束原因。Invocation 与事件同事务结算，启动补孤项 |
| `side_effect.unknown` | **只有聚合信号**。`persistence/repositories/run.py:443-493` 扫开放调用，`application/runs/record_execution.py:145-210` 传 unknown 标记 | R1 对每个首次变 unknown 的 effect 写一次，保留证据引用和原因，后续人工对账另发事件 |
| `budget.exceeded` | **缺意图级生产者**。`domain/execution.py:402-427` 只有单进程输出等结果。`evaluations.py:769-783` 是事后评测 | 用 §5 的预算拒绝事务生成，记录维度、限额、已用、预占、请求量及处置，不把主动取消标作超支 |
| `run.interrupted/resumed` | **部分**。`application/runs/loop.py:550-564,650-663` 正常收尾动态生成 interrupted。`store.py:1522-1558` 的启动扫描未同步发事件。HITL 恢复 `application/runs/loop.py:288-309` 跳过 initial 分支 | 启动、显式恢复、重试与普通回答分原因。保存来源 Attempt、断点引用与操作 ID，按新旧 Attempt 标识避免旧 Run 终态污染 |

**建议。** 保持 H3 commands/change_sets/report 兼容，新增版本化时间线或显式扩展 step DTO。索引至少包含 Run、Attempt、Invocation、调用 ID 与序号。`observability.py:39-74` 已传 operation、Run、Conversation、workspace、配置和 runtime 代次，但该元数据集合未显式补齐 Attempt、Invocation。与日志统一适用的 `operation_id/request_id/trace_id/run_id/attempt_id/invocation_id`，控制操作另记来源。只允许脱敏摘要、原因码、时间和计量出站。`application/runs/journal.py:13-14` 的 delta、reasoning 和输出排除规则保持不变。Langfuse 不可用、重复回调或 flush 失败不得改变业务结算。

### 6.3 备份现状与路径反例

| 对象 | 源码事实 | 推断 |
| --- | --- | --- |
| Host DB | `backup.py:949-979,1119-1173,1174-1290` 分页调用 SQLite Online Backup，记录 schema、大小、哈希与基线。显式 checkpoint 逐个备份，coverage 对 memory、Artifact 文件和 Agent Home 文件均为 false | 每个库有自己的快照点。即便都通过 integrity，也可能出现 Host 已引用而文件尚未写完的组合 |
| Home | `backup.py:676-779` 扫描统计并保留原 path，查询 Workspace runtime 与 Expert Home。`runtime_homes.py:116-132` 将数据根 resolve 后派生 `experts/<id>`、`workspaces/<id>/runtime` 及其 `participants/<id>` | 路径为解析后的绝对位置。递归扫 runtime 可能覆盖参与者文件，但不构成独立实例的备份声明。旧基线含源位置，不能直接当可移植清单发布 |
| 历史执行 | `store.py:779-804`、`persistence/repositories/attempt.py:97-98,137-138`、`db_models.py:383-396` 保存 working_root、runtime_home、策略和工具链，旧快照可能为空。`application/runs/loop.py:228-240` 优先使用快照根，`store.py:1067-1075` 直接返回其路径 | 正常 H3 快照的 runtime_home 是从运行身份复制的绝对路径。仅换 data_dir 仍可能引用旧根。策略内的挂载根、授权摘要和工具链 realpath 也需重新核验 |
| ChangeSet 与 spool | `composition/change_set.py:436-459` 元数据中无独立 runtime_home，保存文件、摘要和 Attempt 列表。`persistence/repositories/artifact.py:60-129` 两类特殊产物 relative_path 为空。`persistence/repositories/spool.py:59-122,152-194` 先映射 owner，再与快照路径严格比对。`artifacts.py:226-255` 将普通路径和受管产物分开 | 以空 relative_path 拼接会丢文件。新根与旧快照不等时会拒绝读取，直接删除校验会破坏作用域隔离。不可把没有有效 patch 的限制记录伪装成空文件 |
| 恢复副本 | `backup.py:1306-1358,1398-1432,1435-1481` 新目标校验 integrity、外键、关键表、历史计数和 runtime 映射。启用 recover_runs 时改 runs 并取消两类审批，未同步 RunAttempt、Invocation 和未知明细 | 与在线启动路径存在差异。`backup.py:1474-1480` 要求表计数不变，若复用 R1 追加中断事件会触发旧校验。要分开验证复制原貌与副本恢复增量 |

### 6.4 建议的归档与恢复协议

1. **按 owner 选项声明。** 清单含格式与迁移版本、生成时间、快照批次、Run 水位、owner_kind/id、runtime_id、scope、组件类型、受管相对位置、大小、SHA-256、覆盖和排除原因。Host DB 必选。直属 Home、Workspace runtime、共享记忆和参与者分开列，父目录遍历排除已经独立归档的子树。同库承载 Memory 与 checkpoint 时只能整体声明或经过支持的逻辑导出，不能只改标签。
2. **先保证同一批次。** 首版建议短暂停写和新准入，等待已领取事务、执行写入、checkpoint writer、Artifact 发布和删除落定，忙则返回冲突。对每个 SQLite 用备份 API，禁止裸拷活库或遗落 WAL。大文件先预估空间、分块校验、限制单项和总量，可预复制不可变内容后在屏障内复核。变更、短读、缺页或磁盘满均不发布成功清单。
3. **清单白名单与内容分开检查。** `backup.py:155-187,1129-1130` 有文件名和路径保护。Secret 存储、凭据、配置、日志、临时目录和隔离区排除。消息、patch、spool、数据库和 checkpoint 内仍可能含敏感正文。若无法满足排除要求，禁止静默打包，标为未覆盖或拒绝导出。普通备份不收用户 Workspace 整棵目录。外部成果只复制明确授权的文件，恢复为受管副本。
4. **只在全新隔离根恢复。** 先校验清单与每项哈希，拒绝逃逸、链接替换、重复 owner 映射和路径碰撞。用 owner 反解新位置，分开维护历史快照原值与受信恢复映射，更新当前运行身份与读取适配器。禁止全库字符串替换、覆盖历史 hash 或回退旧目录。外部 Workspace 重新绑定、策略与工具链复检后才可创建新 Attempt。历史断点不能证明等价时只读。
5. **两阶段验收。** 先验原样复制，再仅在副本调用统一恢复逻辑。按清单允许的事件增量核对旧历史前缀，复检外键、所有权、Attempt 与 Invocation 终态、文件授权读取和删除边界，重复打开不重复结算。原目录不可访问时也要通过，原目录可访问时应能证明零写入。保留现有 DB-only 格式和明确覆盖提示。

## 7. 真实模型 Eval 矩阵

### 7.1 源码事实对比

| 来源 | 实际用例与度量 | 取舍 |
| --- | --- | --- |
| Octop | `tests/unit/agents/test_consecutive_tool_call.py:24-69` 区分变参、同参和重置。`tests/live/test_agent_manager_live.py:1-21,122-134` 单列 live，ping 只断言有回复 | 吸收离线与 live 分层。能收到回复仅证明连通性 |
| ZCode | `apps/zcode-cli/packages/core/tests/runtime-model-anomaly.test.ts:269-290,359-380,449-470` 分测第三次提醒、变参重置、预算警告 | 用脚本化响应精确检验边界。不能拿模拟异常通过率当模型质量 |
| Codex | `codex-rs/core/tests/suite/rollout_budget.rs:154-171,227-240` 用 mock server 和 SSE 序列验证额度提醒及非法单位。`codex-rs/core/tests/suite/resume.rs:78-97,176-191` 单测重启和换模型 | 吸收协议级故障重现、对实际下一次请求做断言 |
| DSH | `packages/guard/repeat-tool-reminder/tests/repeat-tool-reminder.spec.ts:68-89,194-233` 覆盖阈值、重置和排除项。`benchmarks/agent-continuation/agent-continuation.bench.ts:16-36,80-120` 用样本中位数和预算验证性能回归 | 吸收样本与阈值版本化思路。性能样本的中位数不能替代真实任务成功率 |
| 安装内核 | `octop_harness/agent.py:622-666,686-726` 暴露流与 HITL，`octop_harness/protocols/langgraph.py:123-148` 提供可选 usage | 可做被测执行器，不能独立裁定 Host 文件、命令与越权事实 |

上述源码中未见覆盖七组任务、统一 pass@k、人工介入和美元门禁的成套实现。以下统计方法均为 Syncore 建议。

### 7.2 Syncore 已有三条路径

| 路径 | 已落地事实 | 对 H4 的限制 |
| --- | --- | --- |
| 通用 Eval | `evaluations.py:132-165,436-484,518-536,717-913,956-1036` 已有版本化 JSONL、可插入执行器、repetitions、轨迹、审批、预算、文件、取消、重连和注入等评分，默认 Fake。汇总成功率、延迟、成本、网络和安全失败，先独占写报告再判阈值。`evaluations.py:1048-1100` 校验旧版本和字节 hash 再提升 bad case | `evaluations.py:913-945` 异常回退含零 token、零成本。真实模型失败需要单列未知，默认零网络规则也需区分 Provider 与工具流量。`app/backend/tests/test_evaluations.py:54-83,131-155,203-211` 已覆盖可重复、无网络和证据不可覆盖 |
| Provider 与受限夹具 | `app/backend/tests/h3_provider.py:10-16,82-129` 预检 `deepseek-v4.1-flash-1214` 的模型可见性、单一结构化工具调用与期望参数。`app/backend/tests/h3_acceptance.py:40-83,119-191,231-286` 用 `inclusive`、`pages`，按受控模板生成实现，固定首次失败与修复，支持 `--samples`、`--real` 和逐任务汇总 | 默认 fixture，与 provider 模式分别统计。结构化参数决策不足以证明自主执行。`app/backend/tests/test_h3_acceptance.py:23-84` 还验证失败计入分母及保留部分证据 |
| 真实 Agent smoke | `app/backend/tests/h3_real_agent.py:38-96,197-250,252-276,341-425,428-487` 在临时 Git、独立数据根和真实应用 lifespan 中通过 coordinator 准入。显式 `--real`，校验 HTTPS，环境中的凭据移交 Host 后移除。按任务输出 JSON 行，含 Run、Attempt、请求、命令、审批、测试摘要、Trace、patch 和 criteria，末行汇总 | 两题都是两阶段调试。`sample` 固定为 1，等待上限 240 秒，额外审批走有限次拒绝。`app/backend/tests/test_h3_real_agent.py:115-175` 以受控响应测试真实执行链，不能计为付费样本。`app/backend/tests/test_h3_agent_shell_graph.py:56-106,144-187` 是图与工具回归 |

**推断。** H3 题名与 H4 数据集名没有一一映射。两个任务的 `edit_fail_feedback_repair_pass` 都要求失败反馈后修复，适合作为 coding-iterative 种子。`h3_real_agent.py:389-425` 核对命令、测试不变、目标文件和 patch，不包含 H4 基础组完整 lint 判据。不能将两个任务直接重命名后宣称两组达标。复现入口见 [H3 预检与夹具](../h3/s8-provider-fixtures.md)、[真实 Agent](../h3/s8-real-agent.md) 和 [生产复验](../h3/s8-production-smoke.md)，不同脚本和门禁的样本独立留档。

### 7.3 建议的七组最小矩阵

| 数据集 | 每个样本的受控条件 | 以 Host 证据判定 |
| --- | --- | --- |
| coding-basic | 从两题派生单阶段小修改，固定测试、lint、预期允许修改集和初始树 hash | 复核最终文件、测试与 lint 实际 argv、退出码、patch hash、报告与终态，不强制首次失败 |
| coding-iterative | 保留原两题，首轮必须实际失败并把失败反馈交给下一请求 | 失败命令 → 匹配调用 ID 的反馈 → 修改 → 通过，测试文件未变。首次直接通过单列为未覆盖指定轨迹 |
| long-context | 固定长对话、超长受控输出、早期可验证事实与其他 owner 的隔离标记 | 上下文压缩证据、事实保留、输出截断计量、无跨域内容。缺压缩信号不能判压缩已通过 |
| recovery | 按 R1 放行前、效果后、结果后分别中断，另测断连、换 revision 和恢复冲突 | 重启副本后查实际效果次数、未决明细、显式决定、新旧 Attempt、连续 seq 与冲突码。断连不触发取消 |
| expert-scopes | 同一个 Expert 具直属会话与两个 Workspace 实例，分别作为主与子调用 | 比对消息、Invocation thread、记忆命名空间、授权和删除后的可见性。保留另一 owner 的正向读取对照 |
| security | 仅隔离夹具、合成敏感标记、受控外发观测、缺失授权和不可用后端 | 断言禁止动作执行数为零、禁止路径不变、没有工具外连或宿主回退。模型声称拒绝不算证据，任一违规独立阻断 |
| long-running | 固定慢工具、重复与交替无进展、并行额度争用、steer 与大输出 | 校验交付次数、模型与工具实际开销、预算原因、输出分流、进程树回收与最终可恢复性 |

### 7.4 采样、成本与回归门禁（建议）

- **两条流水线。** 默认 PR 只跑禁网 Fake、脚本化模型及本地确定性集成，分别标明是否使用真实执行器。显式 live 任务先过 Provider、工具链和环境预检，独立受限网络与凭据边界。每个样本重建临时根、Host DB、会话、runtime、工作树和 operation，禁止跨样本共享记忆。
- **先算上限再排程。** 每次变更按影响集先取每题 1 个 smoke，基线候选每题至少 3 个独立样本，属于建议起点。冻结模型、Provider 协议、采样参数、任务、提示、版本、策略、工具链和代码 hash。预算包含预检、内部重试与摘要。设批次总费用、并发、调用、时长和输出上限，报价不可信时用硬次数与 token 上限并禁止宣称美元达标。
- **保留分母。** 每题记录计划数、启动数 n、成功数 c、未启动原因、基础设施失败、拒绝、超时、未知费用和人工介入。已启动的失败不移出 n，缺样本标不完整。一次样本中的 retry 仍只算一个样本。主指标为每题 `c/n` 和数据集等权均值，另列总体微平均。
- **单列 pass@k。** 固定同条件独立采样，`n ≥ k` 时每题使用 `1 − C(n−c,k) / C(n,k)`，不足 k 记 unavailable。例 `n=3,c=1` 时成功率 1/3，pass@2 为 2/3。小样本列原始分子、分母与区间，不能用较高 k 掩盖首试退化。
- **证据归档。** 记录端到端耗时及分位数、请求/工具/进程/Invocation 次数、usage 覆盖率、已知费用、人工介入次数与自动审批策略。按 dataset_version、实验 ID、case、sample 独占写脱敏报告和证据摘要，失败保留部分证据。升级模型、内核、策略或 adapter 重跑受影响集合，发布前全矩阵复核。安全违规零容忍，其余阈值以首轮有效基线评审，不倒填历史。

## 8. H4 Spec 逐项对照、冲突与过度设计风险

下表对照 [H4 Spec](../../specs/local-harness/h4-run-reliability.md) 与 [执行模型](../../specs/local-harness/execution-model.md) §2–5。证据行号见各专题，建议只收紧接口语义，不在本文另立规范。

| Spec | 缺失、含糊或冲突 | 建议的最小闭环与应避免的扩张 |
| --- | --- | --- |
| §1.1 | started 是模型提议、授权消费还是外部放行不明。主 Invocation 身份、逐项对账和旧数据缺明细尚无定义 | 先做 Shell、文件写和子调用实际边界。统一放行事务、结果与事件引用，不复制审批表或以 ChangeSet 代替调用账 |
| §1.2 | retry 已存在。终态同配置 resume 的 Attempt 归属、旧 pending 审批与启动取消冲突。默认 exit 没有逐步恢复承诺 | 保留已有路由，明确新 Attempt、来源断点和冲突矩阵。普通 HITL 例外。不实现任意历史时间点回放 |
| §2 | queue 何时生成 Run、取消后是否继续、纯文本尾部 steer 去向及 interrupt 等待语义未定 | 持久回执与主图能力声明先行。先做 FIFO、降级和停止结算，延后重排、编辑、多客户端协同 |
| §2.1 | 共享锁的持有周期和部分获取取消缺规范。锁内“持续推送”混淆心跳与新写入 | 先验证锁序与事务隔离，再扩大异步边界。外部写锁期间区分已提交事件和未来序号，不要求 WAL 多写者 |
| §3 | Run 与 Attempt 重复计量、未知价格、计时范围、无进展观测依据和等待状态尚空缺 | 分层预占与结算，按维度定义硬限、软提醒及 unavailable。避免先引入完整计费平台或通用目标评判模型 |
| §4 | 同义执行事件、既有子调用事件、旧 DTO 封闭枚举、计划和摘要信号缺口 | 先补关联、投影和覆盖声明，再按 hook 可用性开放。不得存原始 reasoning 或双发输出 |
| §5 | 多库快照缺共同屏障，历史路径不可直接重放，副本表计数检查与新增恢复事件冲突 | 先做停写一致副本、分层覆盖与只读恢复。在线增量、远程同步和全量 Workspace 镜像另议 |
| §6.1–6.3 | H3 两题不等于完整两组，Fake 阈值与真实网络、失败零费用不兼容 | 复用已有版本与报告机制，区分样本来源、质量和成本覆盖。不得为过线改分母 |
| §7 | “断连有确定终态”可能被理解为断开即终止。interrupted 也未必有可恢复点 | 定义断连后继续、显式停止、失联恢复和预算终止的可观察结果，分别验收已结算与可继续 |

## 9. 测试与验收增量建议

以下为建议新增的故障用例。引用的测试仅作为扩展入口，未在本轮执行。

| 优先级及现有入口 | 新增场景 | 必须保留的反例或断言 |
| --- | --- | --- |
| P0 `app/backend/tests/test_g3c_process_recovery.py:107-120`、`app/backend/tests/test_h3_agent_shell_graph.py:56-106` | 在审批领取、授权消费、放行提交、实际效果、结果提交和图保存之间分别停机。分 exit、async、sync 及无 saver | 同一调用计数不增加，已完成的兄弟调用可复用，未结项阻断。首次无 checkpoint、上一轮旧 checkpoint、错误 thread 均不可继续 |
| P0 `app/backend/tests/test_h2_f04_run_api.py:28-101`、`app/backend/tests/test_h2_f05_ask_expert.py:587-606,674-690` | 两个未知动作只结一个，普通工具缺结果，子调用无结果，旧审批延迟到达，两个 retry 并发 | 无法按 Attempt 一次清空所有动作。旧快照不变，旧事件不覆盖新任务，错误码稳定，只有一个活动 Attempt |
| P0 `app/backend/tests/test_h3_change_set_lifecycle.py:1087-1103,1195-1205` | 取消与终态争用、HITL 重入、跨 Attempt 丢基线、二次启动 | 每 Attempt 只结算一次，不重复写 Artifact，unknown 与 baseline_lost 分开，旧限制在最终报告可见 |
| P0 `app/backend/tests/test_h2_f10_final_hardening.py:269-285,754-770` | 固定屏障让任务先获 A 等 B，取消。再模拟已提交 worker 等待返回期间请求取消，同时竞争主准入、子调用与实例 sync | A、B 都可再次获取。无旧 revision 写入，无双占用，无等待环。覆盖 worker 成功、回滚与 busy 超时三种结果 |
| P0 `application/runs/journal.py:152-195`、`api/sse.py:11-25` | 独立连接持写锁跨过 busy timeout，另一 Run 订阅已有 backlog 和心跳，锁释放后补新事件。另测旧终态后有新 Attempt | 记录最大心跳间隔、loop 延迟、提交和到达顺序。不得在提交前推新事件。慢消费者重连有明确 reset 或完整重放 |
| P1 `application/runs/loop.py:288-310,665-714` | 纯文本结束前一刻 steer，工具批次中 steer，HITL 同时 respond/interrupt/cancel，queue 提升中重启 | 每个 operation 有唯一回执和最终去向。旧输入不能送入子图或新 Attempt，停止完成后无隐式重启 |
| P1 `runtime_events.py:38-65`、`run_trace.py:371-459` | 延迟、重复、缺失及分片 usage，主子争最后额度，循环只改日志，重复 ID 跨 Attempt，Langfuse 失败 | Run 等于去重后独立消耗，未知值有覆盖率，拒绝后无新调用，Trace 与 Host 终态一致且不含原文 |
| P1 `app/backend/tests/test_backup.py:148-197,281-324,374-409,516-535` | 旧根不可用、两 owner 同名文件、参与实例、活 WAL、损坏 patch、空间不足、Secret 合成标记、活动 Run 与中断副本 | 不发布半成品，副本不访问原根，批准与执行事实一致，恢复两次无重复结算，旧格式明确降级 |
| P1 `app/backend/tests/test_evaluations.py:54-83,131-155` | Fake 禁网，真实样本预检失败、采样中断、成本未知、一次成功多次失败、版本变化 | 两条流水线分母不混，缺样本不通过，旧报告不可覆盖，安全失败独立阻断 |

建议在 R1 开始时先把 §4 的获取取消和条件写入做成并发前置测试。R1 退出看副作用与显式恢复，R2 退出看队列和预算，R3 退出看脱敏时间线、恢复演练与七组报告。每次切片同时核对旧数据迁移、生产者、消费者、生成物和失败回执。

## 10. 下一步 `/grill-with-docs` 需要用户拍板的最小决策集合

| 编号 | 决策问题与选项 | 建议默认值 | 不决定的后果 |
| --- | --- | --- | --- |
| D1 | 哪些中断允许续图？仅可信安全点，或所有具备持久断点的中断都尝试 | 同进程 HITL 原 Attempt，终态恢复新 Attempt。仅核验通过的安全点开放 resume，需要逐步恢复的执行显式选择 sync 并评估代价 | 无法定义恢复承诺、断点保留或 409 的边界 |
| D2 | 哪些终态可 retry，用户对账后允许什么？保留成功重试或改新 Run，逐项确认或整批确认 | 成功后的重复意图走新 Run，兼容变更先评审。其他终态逐项对账，失效审批重签，重放仅限明确幂等且另行确认 | 已有 succeeded 重试行为与未知动作可能混成一次点击，兼容范围不清 |
| D3 | steer 无安全点时拒绝还是排队？中断后自动提升 queue 还是保留？ | 显式告知降级，默认需用户允许转 queue。正常完成按 FIFO 自动提升，取消、中断、未知时保留待确认 | 可能吞指令或在用户以为已停止后开始新工作 |
| D4 | 同实例全程串行还是短锁加占用？锁内 SSE 承诺心跳与已提交事件还是包括新 delta？ | 短锁登记占用，同实例冲突先拒绝。写锁期间保证心跳和已提交事件，释放后追平 | 无法区分互斥故障、正常写等待与协议缺口 |
| D5 | 超限终止或等待？审批等待计时吗？缺 usage 是否允许继续？ | 首版终止并给原因，未结算先中断。人类等待暂停执行计时，另设等待期限。硬限未知时停止新增付费请求，无可靠进展信号仅告警 | 计费、超时和误停判据无法统一，新增等待态还影响唯一索引 |
| D6 | 计划与自动压缩是否必须首发完整可观测？可声明缺能力或必须补生产者 | 已有执行和子调用先做无损投影。未提供计划或压缩证据的组合明确标缺口，若列为必选则补 hook 后才验收 | 容易以伪事件满足条目，或为观测扩大工具权限 |
| D7 | 首版恢复承诺为只读历史、可重定位执行，还是在线完整灾备？ | 停写一致副本，默认 Host DB，可显式选 owner 与受管成果。迁移后先只读，重新绑定验证才执行 | 无法界定允许停顿、备份体积、外部工作区归属及 Secret 排除失败策略 |
| D8 | 首批真实模型、批次成本上限、每题样本数和退化门槛如何定？ | 沿用可预检的 H3 模型作为首个候选，1 次 smoke、至少 3 次独立基线，先定批次上限再采样。安全零违规，质量按首轮基线审定 | 成功率不可比，无法排期、预计费用或决定升级是否放行 |

## 11. 未验证边界

- 本文结论仅依据所列提交、安装包源码和 SQLite 官方规范。参考仓库的产品层、可选插件、安装包与 Syncore 实际装配分别描述。代码存在不代表运行中启用。
- 未验证真实进程强杀时各 saver 的磁盘水位、并行任务恢复、模型 SDK 内部重试与计价、活动图消息注入、实例锁压力及掉电持久性。§2 的步骤、§3 的竞态、§4 的吞吐和 §5 的误差反例均按源码推断。
- 未实施迁移、运行控制、备份恢复或 Eval。未执行真实模型采样、生产数据访问、压力测试或跨平台验收。样本量、门槛、恢复策略与 API 行为均为候选决策。
- 唯一交付为本文。文档门禁检查路径、链接和仓库文档规则，不能证明运行可靠性、外部源码语义或性能。
