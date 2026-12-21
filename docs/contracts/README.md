# 公共契约使用与演进

实际 Schema 位于 `packages/contracts`，本目录记录使用、评审、兼容和迁移规则，不复制字段定义。

公共契约与进程内模块 interface 分层管理：HTTP/IPC/Kafka/日志/SSE Schema 进入本目录与 packages/contracts；application 调用方拥有的 ports 及其错误、顺序和生命周期由[模块设计规范](../architecture/module-design.md)与对应 spec 管理。只更新 OpenAPI 不能证明进程内模块闭环，只定义 Python Protocol 也不能代替跨端兼容检查。

## 当前技术草案

| 契约 | 事实源 | 状态 |
| --- | --- | --- |
| 全链路 ID | [id.schema.json](../../packages/contracts/correlation/id.schema.json) | draft |
| 全链路上下文 | [context.schema.json](../../packages/contracts/correlation/context.schema.json) | draft |
| 日志 Envelope | [log-event.schema.json](../../packages/contracts/logging/log-event.schema.json) | draft |
| HTTP 错误 Envelope | [error-response.schema.json](../../packages/contracts/errors/error-response.schema.json) | draft |
| 工作台 OpenAPI | [workbench-openapi.json](../../packages/contracts/openapi/workbench-openapi.json) | P0；FastAPI 生成 |
| 工作台 RunEvent | [run-event.schema.json](../../packages/contracts/workbench/run-event.schema.json) | P0 |
| 工作台 A2UI Catalog | [workbench-catalog.json](../../packages/contracts/a2ui/workbench-catalog.json) | P0 |

技术草案不包含通用领域模型、领域事件或业务错误码。工作台 P0 契约只服务当前本地切片：HTTP 以 FastAPI 为事实源，SSE 与受信 A2UI Catalog 以 `packages/contracts` 的独立 Schema 为事实源，TypeScript 产物由生成命令统一产出。H1-G6a 的路由拆分与 `application/views.py` 是进程内用例边界，不构成公共 Schema；OpenAPI 仍由 FastAPI 生成，重跑生成无字段或顺序差异。application view 不能替代 `packages/contracts` 的跨端契约。`run.reset` 是有界 delta 缺口后的原子快照帧，消费者不得把它当普通增量或继续拼接旧 draft。

### Run 预算读模型

`GET /api/workbench/runs/{run_id}` 与 `GET /api/workbench/runs/{run_id}/trace` 的可选 `budget` 字段返回同一 Run 跨 Attempt 的 `limits`、`settled`、`reserved` 和 `coverage_gaps`。未设置的限额不返回；`settled` 是已结清用量，`reserved` 是已获准但仍未结清的调用占用。Attempt 的 ExecutionSnapshot 另在 `resolved_capabilities.run_budget` 固化该次限额、定价版本和重复判据版本。

- 模型、普通工具、Shell/文件真实放行和 Invocation 创建先预占，结果或 Attempt 终态释放预占。模型缺少可信 token 预估时保守预占对应维度的全部剩余额度，结算实际 usage 后释放差额；这不承诺单个在途请求绝不超限。
- `missing_usage` 表示模型已结清但没有可信 token 用量；`unreserved_usage` 表示收到无法匹配预占的用量；`missing_call_id` 表示缺少去重身份。
- `sdk_internal_retry_coverage_unknown` 与 `summary_call_coverage_unknown` 声明 Host 尚不能保证观测 SDK 内部重试或摘要调用，不得把当前计数解释为这些内部调用的完整硬限。
- `budget` 是可忽略的向后兼容新增字段，不改变 RunEvent/SSE Schema，旧客户端可继续只读 `usage`。内部账本保存在既有 Run usage JSON 中，无新增数据库迁移。

### 会话控制输入

本地授权后使用 `POST /api/workbench/conversations/{conversation_id}/inputs`。Host 以 [FastAPI](../../app/backend/src/api/routes/conversations.py) 为事实源，导出 [OpenAPI](../../packages/contracts/openapi/workbench-openapi.json) 与 [TypeScript](../../packages/typescript/types/workbench-api.ts)。客户端从 Run 读取 `id`、`active_attempt_id` 和 `seq`，分别提交为 `target_run_id`、`target_attempt_id` 和 `expected_run_seq`，另传独立 `operation_id`、`kind`、`message` 和 `source`。

提交前可先 `GET /api/workbench/conversations/{conversation_id}/inputs/capabilities`。返回当前目标 Run、Attempt、期望版本及 `queue_available`。没有活动目标时三个目标字段为 `null`。`cancelling` 不接受新输入。当前主执行缺少可证明的安全点和交付回执，`steer_available` 为 `false`，`steer_error_code` 为 `steer_unavailable`。预读不落回执，提交时重新校验目标与版本。

| 响应 | 客户端处理 |
| --- | --- |
| 202 `ConversationInputReceipt` | `queue` 可指向 pending、running、waiting_for_approval 的当前 Attempt。`queued` 等待领取，`consumed` 通过 `consumed_run_id` 查询新 Run 或订阅其 SSE，执行结果由该 Run 决定。 |
| 202 `unavailable` | `steer` 仅接受 running 主执行。无交付证明时保存 `steer_unavailable`，用户明确选择排队后再以新操作 ID 和当前版本提交 `queue`。 |
| 404 / 409 | 会话或 Run 不存在时刷新。目标跨会话返回 `control_target_mismatch`，版本、状态或 Attempt 已变化返回 `control_target_conflict`。同一会话内 Run、Queue、Steer、Interrupt、Cancel 和 Retry 共用操作 ID 命名空间。跨类型复用或同键变更内容、来源、目标或期望版本返回 `operation_id_conflict`。 |
| 422 / 503 | 修正请求格式，或写 worker 不可用时稍后以原操作 ID 和相同请求重试。 |

`GET` 同一路径按 `sequence` 返回会话回执。Queue 和 Steer 包含输入正文，[Run 控制](#工作台中断与取消)的 `message` 为空。相同请求重放优先返回原记录的最新消费状态并标记 `idempotent_replay`。`target_attempt_id` 始终是原始目标。Queue 的 `ready_after_attempt_id` 标识当前投递所依赖的 Attempt，前一条自动消费时可能更新。

#### 确认保留的队首

取消、中断、失败、未对账 unknown 或投递回滚后，后续无关 Run 成功也不能代替确认。用户在空闲且未归档的会话中核对最早的 `queued` 回执，显式调用 `POST /api/workbench/conversations/{conversation_id}/inputs/{input_id}/confirm`，无需请求体。

- 202 返回 `consumed` 与 `consumed_run_id`，仅启动指定输入。重复确认同一回执返回 `idempotent_replay=true`，不会领取下一条。其他保留项需逐条确认。
- 404 表示回执不存在或不属于该会话。409 `control_target_conflict` 表示目标不可确认，例如非队首、Steer、会话有活动执行或已归档。409 `run_unknown_side_effects` 需要先按 `ready_after_attempt_id` 定位所属 Run 并完成对账。对账本身不会触发投递。
- 503 `queue_promotion_failed` 或写 worker 不可用时重新读取回执，按同一 ID 重试。

旧客户端可忽略新增回执字段。RunEvent 保持兼容。升级与回退见[0037 迁移](../runbooks/0037-persistent-queue.md)。

### 工作台中断与取消

[Run 路由](../../app/backend/src/api/routes/runs.py)使用工作台本地授权，路径前缀为 `POST /api/workbench/runs/{run_id}`。新客户端用[生成类型](../../packages/typescript/types/workbench-api.ts)发送 `RunControlRequest`。每次用户操作生成独立的 `operation_id`，同一请求重试时保留原值。

```json
{"attempt_id":"用户操作时看到的 Attempt ID","operation_id":"op_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","source":"web"}
```

`source` 支持 `web`、`desktop`、`headless` 和 `automation`，默认 `web`。可传 `expected_run_seq` 做额外版本校验，省略时记录受理事务所见的水位。`RunControlResult` 保留当前 Run 的 `RunDTO` 字段，并增加 `control_receipt`。顶层 `operation_id` 属于原 Run，回执的 `operation_id` 属于该次控制。

| 操作 | 请求体 | 响应与处理 |
| --- | --- | --- |
| `/interrupt` | 必填 | 200。停止新增调用，等待在途工作退出，保留 `interrupted` 原因和队列。 |
| `/cancel` | 可省略 | 200。资源结清后返回 `cancelled`。关流、调用或证据结算不完整时两种停止均返回 `interrupted`，回执含 `run_unknown_side_effects`，先[对账](#shell-逐项对账)。 |
| `/retry` | 可省略 | 202。以最新终态 Attempt 为目标，复核会话占用和对账结果。回执 `accepted` 与新 Attempt 同时提交，`result_attempt_id` 标识新执行。 |

纯文本已经显示完毕时，运行时可能仍在清理最后一段流。停止会等待清理。若宽限期结束后被迫打断流拉取，或清理抛出异常，即使随后关闭流未报错，也按 `interrupted` 和 `unknown_side_effects=true` 处理。此时不能直接 Resume。

控制回执与[会话输入](#会话控制输入)共享顺序，可经 `GET inputs` 查询。受理后停止回执为 `cancelling`，最终回执随终态提交。先受理的停止决定结算方式，重复停止等待同一结果。已结束的目标保留原终态。同键同内容重放返回原回执和 `idempotent_replay=true`，不再执行操作。即使 Run 已有更新的 Attempt，回执仍指向原目标。

终态 RunEvent 与 Run/Attempt/控制回执在同一 SQLite 写事务中提交；提交后 SSE 才按 Run.seq 广播。发布阶段写 worker 满载或重启不会丢失终态事件，同键重放读取已提交事实，不重复发布或启动副作用。

- 404 表示 Run 不存在，422 表示格式不合法。503 表示写 worker 满载或关闭，恢复服务后用相同请求重试。若停止已受理且仍为 `cancelling`，重试会沿用首次停止意图和已有清理结果，继续结算。关流失败仍须按未知结果处理。若终态已提交，同键重放直接返回原回执。
- 409 `operation_id_conflict` 表示同键改换操作、来源、目标或期望版本。`control_target_conflict`、`run_retry_active` 或 `execution_identity_stale` 时重新读取当前执行，禁止自动改投。`run_unknown_side_effects` 要求先对账。
- 旧客户端可省略操作 ID，由 Host 分配独立 ID。无体 Cancel、Retry 仅在唯一且编号为 1 的 Attempt 上兼容，缺少目标或已有后续 Attempt 时返回 409。旧客户端丢失响应后应先查询状态。先升级 Host，再启用新调用。回退前停用新请求并保留数据库副本，旧 Host 不识别控制回执。沿用 [0037](../runbooks/0037-persistent-queue.md) 和 RunEvent v1。

### 工作台显式恢复

`POST /api/workbench/runs/{run_id}/resume` 使用工作台本地授权。可省略请求体，或传 `{"attempt_id":"当前中断的 Attempt ID"}` 防止操作过期。仅检查最新中断，客户端不能提供历史位置、授权、幂等键或重放指令。

| 响应 | 客户端处理 |
| --- | --- |
| 202 `RunDTO` | 新 Attempt 引用父 Attempt 和新 Snapshot。通过 `approval.required` 或会话快照读取重新签发的审批，用户另行决定。 |
| 404 `WorkbenchErrorResponse` | `run_not_found`，重新读取会话。 |
| 409 `WorkbenchErrorResponse` | `resume_checkpoint_missing`、`resume_checkpoint_changed`、`resume_watermark_changed`、`resume_config_changed` 表示证据不匹配。`resume_status_conflict`、`resume_later_intent`、`workspace_expert_busy`、`resume_invocation_conflict` 表示执行冲突。`run_unknown_side_effects` 需要逐项对账，`resume_result_unverified` 表示无法安全返回原结果。不要自动重试。 |
| 422 `HTTPValidationError` | 检查请求体类型、目标 ID 与多余字段。 |

审批水位后仅允许紧邻同一 Attempt 的一条已知 `run.interrupted` 回执，原因必须为 `interrupt_requested`。其余断点、授权、调用树和逐项对账校验仍全部生效。

原 `retry` 接口仍接受已成功的 Run，按原消息创建新 Attempt。两条路径均注销遗留授权。Replay 需逐项对账、受信执行器提供一致的幂等键并由用户单独确认原调用与本次目标。当前 Shell 和文件写无法保证幂等，因此没有公开重放入口。SSE 和旧客户端兼容，旧审批没有断点证据时显式恢复返回 409。

### 工作台审批目标

`POST /api/workbench/runs/{run_id}/approval` 使用审批卡返回的 `approval_id` 作为 `interrupt_id`，并可提交 `expected_action_hash`。Web 已传两者。通用审批仅在首个 Attempt 的首次审批兼容同时省略两者，之后至少提交一个。目标缺失或中断不符返回 409 `approval_target_mismatch`，摘要不符返回 409 `approval_hash_mismatch`。客户端应重新读取当前审批卡并由用户核对。Shell 仍要求精确的 `expected_action_hash`。请求和响应结构不变。

### Shell 逐项对账

FastAPI [Run 路由](../../app/backend/src/api/routes/runs.py)与 [DTO](../../app/backend/src/schemas.py)生产 HTTP 响应。本地 HTTP 客户端可使用[生成的 TypeScript 类型](../../packages/typescript/types/workbench-api.ts)。沿用工作台授权与请求关联，RunEvent v1 无变化。

- `GET /api/workbench/runs/{run_id}/side-effects` 按受理顺序列出各 Attempt 的 Shell 和文件写调用。`action_summary` 已脱敏，`result_summary` 只含结果字段和产物引用。新调用必须关联主或子 Invocation，`invocation_id` 仍允许历史记录返回空值。旧 Attempt 可返回空列表，未知状态仍以 Attempt 为准。
- `POST /api/workbench/runs/{run_id}/side-effects/{effect_id}/settle` 接收 `actor`、`result` 和可选 `note`，返回该条记录。仅终态 Run 的未对账 `unknown` 可提交一次。跨 Run 或不存在返回 404，非终态、重复或非未知记录返回 409，空白对账人或非法结果返回 422。
- 列表与结算的 404、结算的 409 使用 `WorkbenchErrorResponse`。两种结算入口的 422 兼容业务错误 `error` 和 FastAPI 校验错误 `detail`。例如单项提交空白 `actor` 返回 `error.code=side_effect_settlement_invalid`，非法 `result` 返回 `detail`。生成类型按两种响应的联合声明，客户端按字段区分。
- 旧 `POST /api/workbench/runs/{run_id}/settle-unknown` 遇到未对账明细返回 409 `run_side_effect_settlement_required`。客户端应先逐项结算，再处理残余历史汇总。服务端先升级 [0034](../runbooks/0034-shell-side-effects.md)，旧客户端仍可读取 Run，不能用旧入口跳过明细。

### 工作台执行事件

[RunEvent v1](../../packages/contracts/workbench/run-event.schema.json) 的执行事件由 Host EventJournal 生产，经 Run SSE 交给 Web API 消费。四类新事件都要求关联当前 Attempt、Execution 和工具调用，外层与载荷中的 Attempt 必须相同；Host 还会校验实际归属。启动与退出是持久事实；标准输出和错误输出是有界实时块，不能从历史事件还原文件。块内 sequence 是执行内顺序，重连仍使用外层 Run seq，缺口按 run.reset 处理。

Host 的 execute_tool 在带 execution_id 的 Shell 工具事件中写入 preview。开始时、启动失败或无法核实归属时，正文为空。结算时 stdout 和 stderr 各保留至多 512 个 UTF-8 字节。敏感行、路径和无法判断上下文的截断尾部不进入摘录。preview.truncated 表示执行预览或摘录有省略，preview_bytes 仍计量执行预览，spool 的存储事实独立保留。JSON Schema 的 maxLength 按字符计，生产者额外执行字节上限。

旧事件可以缺少 preview，既有客户端可忽略该字段，无需回填。回滚生产者后仍可读取历史事件。严格穷举类型的客户端应先更新[生成的类型](../../packages/typescript/types/workbench-events.ts)再接收新事件。载荷约束以 JSON Schema 为准，TypeScript 的事件名联合不替代运行时校验。无新增 HTTP 接口；Artifact ID 不是下载授权。

### 受管输出下载

[FastAPI 路由](../../app/backend/src/api/routes/artifacts.py)沿用现有 Artifact GET 和本地令牌。普通文件仍可仅凭原请求下载，响应保留其登记的 `item.content_type`。`execution_spool` 与 `change_set_patch` 均要求显式传入与 Run 一致的 `conversation_id`。服务端检查唯一 owner、Run/Attempt/历史 Snapshot 和 runtime_home 精确映射；execution_spool 另核对已发布执行/工具事实，change_set_patch 核对 change_set_metadata 与 Execution/tool_call 关联。前者返回 `application/octet-stream`，后者返回 `text/x-diff`；模型只接收 ID 和摘要，不能据此自行读取。

不传分页参数时下载全部**已存储**字节。指定 `offset` 或 `limit` 任一项即按零基字节分页，默认起点 0、页长 65536，页长范围 1–65536。普通附件完整下载返回 200 并保留实际媒体类型；两类受管产物完整与分页返回 200 附件，`X-Artifact-Size` 为存储总字节数；末页可短，恰在末尾返回空页。超出末尾或普通附件请求分页返回 416，参数不合法返回 422。授权或校验不通过返回 403，未知 ID 返回 404。200 响应在 OpenAPI 中同时以 `*/*` 覆盖普通附件、以 `application/octet-stream` 描述 execution_spool；change_set_patch 的完整与分页响应为 `text/x-diff`；已登记但文件缺失返回 404，只有 finalize_failed 元数据、无可下载文件返回 409，不伪装为 403 权限错误。见 [OpenAPI](../../packages/contracts/openapi/workbench-openapi.json) 和[生成类型](../../packages/typescript/types/workbench-api.ts)；Web 用 Blob 消费，不按 JSON 或文本解码。

## 草案到采用

1. `draft`：结构和校验测试存在，可以评审和试验，不承诺长期兼容。
2. 使用一个真实技术链路验证 HTTP、IPC 或 Kafka 的传播与日志检索。
3. 评审通过后记录 ADR 或更新既有 ADR 的验证链接，再标记为采用。
4. 采用后优先进行向后兼容的可选字段扩展；破坏性变化使用新版本、迁移说明和相应 history。

## 修改检查

- 运行 `cd packages/contracts && uv run --group dev pytest`。
- 核对所有引用方、生成物和直接消费者。
- 新增字段说明必填性、默认值、时间和 ID 语义；执行事实按[执行模型](../specs/local-harness/execution-model.md)核对 run_id、attempt_id、invocation_id 与事件 seq。
- 跨模块或高风险需求更新[需求追踪表](../specs/local-harness/traceability.md)，核对 spec、生产者/消费者和测试链接。
- 敏感字段、日志脱敏和错误 details 必须经过人工审查。
- 业务术语与[术语表](../glossary.md)保持一致。

模块边界见[contracts 总览](../modules/contracts/overview.md)。
