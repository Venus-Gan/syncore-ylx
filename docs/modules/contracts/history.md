# 公共契约模块历史

按时间倒序记录对后续维护有长期价值的变化。Git 保存代码差异，本文件补充变化原因、影响范围、兼容性与验证结论。

## 2026-12-10 — Snapshot prompt 冻结与 Expert 删除契约

- **类型**：HTTP DTO / 路由 / 生成物 / 数据库迁移
- **变更内容**：`ExecutionSnapshotDTO` 增加 `prompt_hash`，默认不再返回完整 `system_prompt`（DB 仍保留供执行/审计）；新增 `DELETE /api/workbench/experts/{expert_id}?confirm=true`（204）。未确认返回 422 `expert_delete_confirmation_required`，未归档/活动 Run/WorkspaceExpert 引用返回 409 `expert_not_archived`/`expert_busy`/`expert_in_use`。
- **兼容性**：`prompt_hash` 为新增只读字段；`system_prompt` 不属于默认 DTO，客户端不应依赖完整提示词响应，完整值仅用于数据库审计。空 `system_prompt` 不再回退 live Expert，执行以 `execution_snapshot_prompt_missing` 失败关闭。`prompt_hash` 在执行前重新计算校验，不一致以 `execution_snapshot_prompt_hash_mismatch` 失败关闭。删除是新增方法，原 PATCH/archive/unarchive 语义保持。Expert DTO 不新增来源字段，Workspace 删除后仍按既有 `working_root` 执行。
- **迁移与回滚**：0028 为 `execution_snapshots` 增加 prompt 列，覆盖 Workspace/WorkspaceExpert/Expert 三 scope 一次性回填；A2UI 开启行追加升级时当前 snippet，无法生成则迁移失败。同时放宽 Expert 来源/工作根 CHECK 以支持 Workspace 删除后的独立定义。降级会删除 prompt 列并恢复旧 CHECK；存在独立 Expert 时拒绝降级。
- **验证**：OpenAPI/TS 重新生成并确认 `ExecutionSnapshotDTO` 不含 `system_prompt`、仍含 `prompt_hash`；F10 后端/迁移/删除/并发回归、F01/F04/F07/F09 head 断言、契约与前端 ExpertSettings/client 测试。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — RunComposition 与 Snapshot 组合投影契约

- **类型**：HTTP DTO / 生成物 / 数据库迁移
- **变更内容**：新增 `RunCompositionDTO`（primary_kind、primary_id、participant_workspace_expert_ids、requested_revision、created_at、hash）；`RunDTO` 与 `ExecutionSnapshotDTO` 增加可空 `composition`。`run.composition_selected` 作为持久 Run 事件，payload 至少携带 run_id、attempt_id、composition_hash 与完整组合；RunEvent Envelope 的既有 run/attempt 关联不变。
- **兼容性**：新增字段均可空或带默认，旧客户端可忽略；旧 Run 通过 0027 legacy 回填或读取时按 scope 回退，不要求客户端迁移。只有缺列/NULL 才回退；非空损坏组合返回 `null` 不可用，不伪造历史。后端不把组合列加入旧 schema 的常规 ORM 查询，0017/0018 只读路径保持可用。
- **迁移与回滚**：0027 为 `runs` 与 `execution_snapshots` 增加 `composition_json` 并回填历史 Run；FUNCTIONAL_HEAD 升到 0027。降级删除组合列，重新升级按 legacy 形状回填，需整体回退代码与生成物。
- **验证**：OpenAPI/TS 重新生成，F09 后端/迁移/API 回归、F04/F06/F07 head 断言、契约与前端 RunTrace 测试。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[执行模型](../../specs/local-harness/execution-model.md)。

## 2026-12-10 — MemoryCommit 长期记忆契约

- **类型**：新增 HTTP 契约 / 生成物 / 数据库迁移
- **变更内容**：新增 `GET/POST /api/workbench/memory-commits`、`GET/DELETE /memory-commits/{id}`、`POST /memory-commits/{id}/review|revoke|copy`；新增 `MemoryCommitDTO`、`MemoryCommitCreate`、`MemoryCommitReview`、`MemoryCommitActor`、`MemoryCommitCopy`。owner_kind 枚举仅 expert/workspace，review_status 为 pending/approved/rejected；读取与变更均要求 owner_kind+owner_id，跨作用域读取返回 404。
- **兼容性**：全部为新增路径与 DTO；复制只在源提交已审查通过时创建重新待审副本，不自动同步。OpenAPI/TypeScript 已重新生成。
- **迁移与回滚**：0024 新增 memory_commits 与 owner/revision/幂等/复制索引，仍从 0021 升级；0025 以 0022+0024 双父 merge 后成为唯一 head，旧 0024 库升级到 0025 会补跑 participants/next_composition。回滚需整体回退代码、生成物与对应 revision。0018 contract 仍不可降级。
- **验证**：OpenAPI/TS 生成、contracts 28 项、F07 API/迁移/备份回归、前端 tsc/Vitest/build 与 Playwright。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — ask_expert 调用树与关联日志契约

- **类型**：HTTP DTO / 日志 Schema / 生成物
- **变更内容**：`RunTraceDTO` 新增 `invocations`，元素为 `RunInvocationDTO`（id、run_id、attempt_id、parent_invocation_id、workspace_expert_id、invocation_thread_id、status、usage、error 与时间）；状态包含 `pending/running/succeeded/failed/cancelled/timed_out/interrupted`。结构化日志 Envelope 增加 `run_id`、`attempt_id`、`invocation_id`、`conversation_id` 可选关联字段。OpenAPI 与 TypeScript 已重新生成。
- **兼容性**：`invocations` 默认空列表，旧客户端可忽略；日志字段均为可选，不改变既有必填字段。没有新增数据库迁移，`agent_invocations` 沿用 0021。
- **迁移与回滚**：不新增 Alembic revision；当时集成分支功能 head 为 0024，后续 0025 合并 0022/0024 两条分支，代码回滚只需回退本切片与生成物。
- **验证**：OpenAPI/TS 生成、contracts 测试、F05 后端/API 回归、前端 tsc/Vitest。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[日志 Schema](../../../packages/contracts/logging/log-event.schema.json)、[工作台历史](../agent-workbench/history.md)。


## 2026-12-10 — Run/Attempt 两层与 attempt_id 契约

- **类型**：HTTP DTO / SSE Schema / 生成物 / 数据库迁移
- **变更内容**：RunDTO 增加 `active_attempt_id` 与 `attempts`；新增 RunAttemptDTO（含 unknown_settled_at/by/result 审计字段）、ExecutionSnapshotDTO；ArtifactDTO/ApprovalDTO 增加可空 `attempt_id`；新增 `POST /api/workbench/runs/{run_id}/retry` 与 `POST /runs/{run_id}/settle-unknown`（actor/result/note）。SSE Run Event 增加可空顶层 `attempt_id` 和 `run.unknown_side_effects_settled` 类型；TypeScript 生成物已更新。
- **兼容性**：新增字段均有默认/可空，旧客户端继续读取原有 Run 字段；0018/0019/0020 契约不变。Run retry 仅接受已结算且无未知副作用的 Run；结算 API 只接受存在未知副作用的已结算 Run，结算事件记录 actor/result，重试创建新 Attempt/Snapshot。
- **迁移与回滚**：Alembic head 升到 0021，新增 Attempt/Snapshot/Invocation 表并回填历史关联；0021 为普通功能迁移，回滚需整体回退代码、生成物与 0021。0018 仍不可降级。
- **验证**：OpenAPI 快照/Typescript 重新生成、contracts 测试、F04 后端/API 回归、前端 tsc/Vitest/build。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[事件 Schema](../../../packages/contracts/workbench/run-event.schema.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-10 — WorkspaceExpert 生命周期契约

- **类型**：新增 HTTP 契约 / 生成物 / 数据迁移
- **变更内容**：新增 `GET/POST /api/workbench/workspace-experts`、`GET/PATCH/DELETE /workspace-experts/{id}`、sync 与 archive；新增 `WorkspaceExpertDTO`、`WorkspaceExpertCreate`、`WorkspaceExpertUpdate`。`config_overrides` 改为 typed `WorkspaceExpertConfigOverrides`（prompt/model/provider_id/thinking/reasoning_level 均可选，additionalProperties=false），不再暴露任意字典。schema 校验失败与运行时白名单共用稳定错误码 `workspace_expert_config_invalid`。
- **兼容性**：新增路径与 DTO；实例的 archived_at 仅作为参与关系 seam，归档后拒绝加入新 Conversation 由 F03 实现。OpenAPI/TypeScript 已重新生成。
- **迁移与回滚**：Alembic head 升到 0020，新增 workspace_experts 与活跃部分唯一索引；0018 contract 仍不可降级。回滚需整体回退代码、生成物和 0020。
- **验证**：OpenAPI/TS 生成、contracts 断言、F02 生命周期/删除恢复测试、前端确认框/归档 Expert 状态测试与 Playwright 通过。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — Expert CRUD 与直属 Conversation 契约

- **类型**：新增 HTTP 契约 / 生成物 / 数据迁移
- **变更内容**：新增 `POST /api/workbench/experts`（ExpertCreate）、`POST /experts/{id}/archive|unarchive`、`POST /experts/{id}/conversations`（ExpertConversationCreate）；ExpertUpdate 增加可空 description；列表继续只返回用户 Expert。OpenAPI 与 TypeScript 已重新生成。
- **兼容性**：新增路径与字段向后兼容；Expert 名称不唯一，以 ID 标识；default WRC 不进入 Expert API；归档 Expert 的历史 Conversation 继续可读。
- **迁移与回滚**：Alembic head 升到 0019，增加 Expert/Conversation 约束与索引；0018 contract 仍不可降级，0019 为普通功能迁移。回滚需整体回退代码、生成物和 0019。
- **验证**：OpenAPI 快照/Typescript 生成、contracts 测试、后端 Host 边界、前端 Vitest 与 Expert CRUD Playwright。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 出口清理确认无契约差异

- **类型**：数据库 contract 迁移 / 契约一致性
- **变更内容**：09 新增 0018，只能由显式 contract 命令在 E0 备份/E4 报告/恢复演练闸门通过后应用，删除旧 Profile 表、映射、Conversation/Artifact `profile_id` 与迁移期旧列；默认启动只到 0017。OpenAPI、SSE Schema、ExpertDTO、Bootstrap/Snapshot owner 与 Workspace runtime-config 字段未改变。
- **兼容性**：无新增/删除 HTTP 路径或字段；`/api/workbench/profiles` 继续 404；旧表/旧列不进入对外契约。旧库升级后不能降级，恢复只依赖迁移前备份。
- **迁移与回滚**：Alembic head 为 0018；0018 contract 迁移不可逆，需回退时使用备份恢复到新目录，不回滚历史迁移。
- **验证**：OpenAPI/TS 生成物无差异；后端全量、Ruff、前端 tsc/Vitest/build、Playwright、契约与文档检查见提交记录。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 命名收敛确认无契约差异

- **类型**：内部命名重构 / 契约一致性
- **变更内容**：08 删除旧 application Profile 模块、运行端口与组合适配器，统一使用 Expert/Runtime 命名；OpenAPI、SSE Schema、ExpertDTO、Bootstrap/Snapshot owner 与 Workspace runtime-config 字段均未改变。
- **兼容性**：无新增/删除 HTTP 路径或字段；/api/workbench/profiles 自 07 起继续返回 404；旧 agent_profiles、profile_id 与 legacy_profile_expert_map 不进入对外契约，保留到 09。
- **迁移与回滚**：Alembic head 仍为 0017；未改历史迁移。回滚只需回退 08 的代码与文档，无生成物回退。
- **验证**：OpenAPI 快照与 TypeScript 重新生成无差异；contracts 26 项、后端 373 项、前端 tsc/Vitest/build、Playwright 与文档检查通过。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — Expert API 与 Workspace/Expert 所有权契约

- **类型**：破坏性契约变更 / 生成物
- **变更内容**：新增 ExpertDTO/ExpertUpdate 与 /api/workbench/experts；删除 /api/workbench/profiles、ProfileDTO/ProfileUpdate；BootstrapResponse.profiles 改为 experts；ConversationSnapshot.profile 改为 owner；ConversationDTO/ArtifactDTO 删除 profile_id，改为可空但恰好一个非空的 workspace_id/expert_owner_id。Conversation 列表过滤参数改为 workspace_id/expert_owner_id。
- **兼容性**：不保留 /profiles 别名；旧客户端必须改用 /experts 或 Workspace runtime-config。旧数据表和迁移映射保留到 09，不属于 HTTP 契约。
- **迁移与回滚**：不改历史迁移，未新增 Alembic revision；OpenAPI 快照与 TypeScript 已重新生成。回滚需整体回退 07 的后端、前端与生成物。
- **验证**：Host application boundary 07 专项、后端 OpenAPI 快照、前端 tsc/Vitest/build、Playwright Expert 会话可见且无 /profiles 请求。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-08 — Workspace/Conversation 归档契约

- **类型**：契约变更 / 数据迁移
- **变更内容**：WorkspaceDTO 与 ConversationDTO 增加可空 archived_at；新增 ArchiveDTO 与 GET /api/workbench/archive；新增工作区/会话 archive/unarchive 端点；列表端点增加 archived 查询参数；DELETE 行为收紧为仅已归档对象可永久删除；移除 DELETE Workspace 的 delete_agent_home 查询参数。
- **兼容性**：新增字段与端点向后兼容；归档对象默认从列表隐藏，直接 DELETE 未归档对象由 204 变为 409，需要调用方先 archive。
- **迁移与回滚**：0014 只增加可空列和索引，可回滚；OpenAPI 与 TypeScript 生成物已同步。
- **验证**：生成一致性、后端归属与归档用例、前端归档视图用例通过。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)、[ADR-0024](../../adr/0024-archive-and-permanent-delete.md)。

## 2026-12-06 — Provider SQLite 与 SecretStore 状态契约

- **类型**：契约 / 数据迁移 / 安全
- **变更内容**：Provider DTO 统一 secret_configured 并移除末四位 preview；新增 SecretStore 状态读取路径；模型未知元数据不再伪填默认上限；OpenAPI/TS 同步。
- **兼容性**：secret_ref 仅作不透明引用，敏感 header 与密钥不进 DTO/SQLite/导出；旧 Provider/Conversation/Run 引用经 0012 校验迁移。
- **验证**：contracts 26 项、四种状态 HTTP 回归、Provider 设置页和完整浏览器通过。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-06 — Conversation Run 状态投影契约

- **类型**：契约变更
- **变更内容**：ConversationDTO 增加 active_run_status/latest_run_status，供导航展示真实活动与最近终态。
- **兼容性**：additive optional，无 Run 为 null，无数据库迁移。
- **验证**：contracts 26 项及后端多场景/批量查询测试通过；前端 badge 另行接入。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-06 — 本地 token 获取契约

- **类型**：契约 / 安全
- **变更内容**：OpenAPI/TypeScript 新增 GET /api/workbench/local-token 响应，业务请求使用 X-Syncore-Token，响应 no-store。
- **兼容性**：health 可匿名，其他既有业务路径增加本机 token 校验；token 不进入 URL 或普通 DTO 字段。
- **验证**：contracts 25 项及后端安全矩阵通过；浏览器消费另行验收。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-06 — 工作台公开 Run usage、A2UI 与 Artifact 归属

- **类型**：契约变更
- **状态或版本**：P0；additive 扩展
- **变更内容**：OpenAPI/TypeScript 增加 Run usage/a2ui_enabled、Workspace a2ui_enabled 与 Artifact root_kind/relative_path/content_hash；补齐真实 payload 校验。
- **兼容性**：旧 Run usage 为 NULL，旧 Artifact 默认 agent_home；没有删除既有字段。
- **验证**：contracts 24 项、重复生成一致性和 TS 类型检查通过；生产端真实工具与下载证据见工作台历史。
- **关联链接**：[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-06 — RunEvent 增加 reset 快照恢复

- **类型**：契约变更
- **状态或版本**：P0；向后兼容新增事件类型
- **背景与原因**：有界 live delta 出现缺口时，旧 Schema 无法要求服务端发送完整恢复快照。
- **变更内容**：RunEvent 新增 run.reset，payload 必须具备 reason、latest_seq 和包含 conversation/runs/last_seq/draft/approval 的 Host 快照；同步 TypeScript 生成物。
- **影响模块**：agent-workbench 后端生产、Web 后续消费、packages/typescript。
- **兼容性**：既有事件和 envelope 不变；旧消费者无法恢复缺口时必须升级，不得把 reset 当普通增量。
- **验证**：公共契约 23 项、生成一致性和 TS 类型检查通过；后端 gap/终态/慢订阅者测试见工作台历史。
- **关联链接**：[RunEvent Schema](../../../packages/contracts/workbench/run-event.schema.json)、[工作台历史](../agent-workbench/history.md)。

## 2026-12-03 — 增加工作台 P0 契约与生成链

- **类型**：功能 / 契约变更
- **状态或版本**：P0
- **背景与原因**：本地工作台需要统一的 HTTP、SSE 和 A2UI 生产/消费边界，避免前后端各自维护字段。
- **变更内容**：新增 RunEvent JSON Schema、受信 WorkbenchTable Catalog、FastAPI OpenAPI 快照及 TypeScript 生成命令。
- **影响模块**：`agent-workbench` 后端、Web、`packages/typescript` 和 CI。
- **兼容性**：首次实现，无旧客户端；后续变更需保留事件序号与 envelope 兼容语义。
- **迁移与回滚**：无数据迁移；生成物随事实源重新生成。
- **验证**：公共契约测试增至 22 个并通过；OpenAPI 生成一致性在完整后端验证后登记。
- **关联链接**：`workbench/run-event.schema.json`、`a2ui/workbench-catalog.json`、`scripts/generate-contracts.mjs`。

## 2026-12-03 — 建立公共技术 Envelope 草案

- **类型**：功能 / 契约变更
- **状态或版本**：`schema_version=1`，draft
- **背景与原因**：需要统一日志、错误响应和全链路 ID，但项目具体业务语义尚未明确，不能提前定义领域模型。
- **变更内容**：新增共享 ID、全链路上下文、日志 Envelope 和 HTTP 错误 Envelope；增加 JSON Schema 注册表和 18 个校验测试。
- **影响模块**：后续客户端、FastAPI、Worker、Tauri IPC 与 CI；当前没有业务消费者。
- **兼容性**：首次草案，不承诺旧版本兼容；正式采用后的变更需要兼容评估。
- **迁移与回滚**：无数据库或业务数据迁移；删除草案文件即可回退，不影响运行系统。
- **验证**：18 个测试通过，覆盖合法实例、非法字段、UTC、ID 格式、敏感键名和共享引用。
- **关联链接**：模块 `overview.md`、`docs/contracts/README.md`、ADR-0003、ADR-0004。