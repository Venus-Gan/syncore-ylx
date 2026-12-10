# Agent 工作台历史

按时间倒序记录对后续维护有长期价值的变化。Git 保存代码差异，本文件补充变化原因、影响范围、兼容性与验证结论。

## 2026-12-10 — CI 跨平台与密钥扫描修复

- **类型**：CI / 测试 / 构建脚本
- **状态或版本**：修复 PR #6 的首轮 CI 失败；产品代码与迁移未改
- **背景与原因**：PR 首轮 ubuntu 全过、Windows 后端与 gitleaks 失败。Windows 8 项失败均为测试假设 POSIX 语义：5 项断言目录/文件 0700 权限位、1 项 SQLite 连接未显式关闭导致删旧 Home 触发 `WinError 32`、1 项 CLI 子进程输出中文在 cp 代码页下 `UnicodeEncodeError`；gitleaks 的 2 条命中是 `test_h2_f07_memory_commits.py` 里的假幂等键 `f07-isolation-key` 被 `generic-api-key` 误报，均非遗漏真实凭据。
- **变更内容**：`conftest.py` 新增 `POSIX_ONLY`（win32 跳过）与 `assert_private_mode`（Windows 跳权位断言），F01/F02 与 ticket04 的 6 个权限测试改为受控跳过；ticket04 的旧 memory SQLite 改为显式 `close()`；`test_h2_ticket09_contract.py` 子进程加 `PYTHONIOENCODING=utf-8` 与 `encoding="utf-8"`，`scripts/h2_contract_apply.py` 启动时把 stdout/stderr 重配为 UTF-8 以保证稳定 JSON 输出；新增 `.gitleaks.toml` 仅豁免测试假键，并在 CI 扫描命令中显式引用。
- **影响模块**：`app/backend/tests`、`scripts/h2_contract_apply.py`、`.github/workflows/checks.yml`、`.gitleaks.toml`；不改后端源码、契约、迁移或前端。
- **兼容性**：POSIX 上 6 个权限测试仍完整执行（Linux 全量通过证明）；Windows 跳过的是无对应语义的 mode 断言，不降低产品约束。密钥豁免用正则限定到具体假键字面量，不放宽默认规则。
- **验证**：`ruff check`/`format --check` 通过；F01/F02/contract 定向 32 项通过；ticket04 23 项通过；后端全量 `pytest -q` 全部通过（退出码 0）；`docker gitleaks --config .gitleaks.toml` 输出 no leaks found。
- **关联链接**：[checks.yml](../../../.github/workflows/checks.yml)、[gitleaks 配置](../../../.gitleaks.toml)

## 2026-12-10 — 真实外部 Provider 在 0028 上补跑通过

- **类型**：验收 / 真实 Provider / 数据迁移 / 文档
- **状态或版本**：分支 `feat/agent-workbench-h2-expert-migration`；验收时 HEAD 为 `2073a77`，隔离数据根经 `--initialize-empty` 初始化到 0018 后由 Host 启动升级到 `0028_h2_snapshot_prompt`
- **背景与原因**：H2 终审报告明确真实外部 Provider 本轮未重跑，旧受控 E4 不作为本次 PASS 依据；生产根 Provider 元数据仍为 1/0，未在生产发起真实模型 Run。缺少当前版本的真实外部 Provider 证据。
- **变更内容**：使用外部 OpenAI-compatible Provider（`https://api.codesonline.dev/v1`，模型 `deepseek-v4.1-flash`）在隔离数据根完成验收：模型发现、最小真实补全、普通 Workspace Run、Expert 直属 Run、`write_file` HITL approve、Artifact 下载与 hash 校验、checkpoint/memory、ExecutionSnapshot prompt/hash。凭据只在进程环境与 SecretStore 中使用，验收后删除；证据不提交仓库，明文密钥备份已删除。
- **影响模块**：仅验收与文档；代码、契约、迁移、生成物未改。
- **兼容性**：未触碰生产数据根（`~/.syncore-ylx`）与生产 Provider；隔离数据根位于 `.e2e-data/real-provider-0028`，不影响现有迁移备份。
- **验证**：10 项检查全部 passed（provider_discovery、provider_chat、workspace_run、expert_run、artifact_integrity、ownership、snapshot_prompt、checkpoint_memory、migration、credential_cleanup）。Workspace Run 与 Expert Run 均 succeeded；两次 Run 各 1 次审批；Workspace Artifact 仅 `workspace_id`、Expert Artifact 仅 `expert_owner_id`；Workspace runtime 与 Expert Home 各 3 条 checkpoint；Snapshot `system_prompt` 非空且 `prompt_hash` 匹配。本地验收报告保存在仓库外 `.e2e-data/real-provider-0028/`，不提交。
- **未验证/边界**：OpenAI Responses 与 Anthropic Messages 本轮未重跑（H1 前已分别通过 Provider/Runtime、HTTP/SSE 与真实 UI 验收；本轮只针对 OpenAI Chat 补当前提交证据，用户确认该网关支持三协议但不要求重复）；真实外部网络/浏览器工具属 H5 范围，本轮不验证；真实 Langfuse 本轮未重跑（此前本地栈成功/取消 smoke 已通过）；Windows/macOS 未覆盖；生产根未执行真实模型 Run。
- **关联链接**：[H2 Runbook](../../runbooks/h2-expert-migration.md)、[Agent 工作台总览](overview.md)

## 2026-12-10 — H2 功能完成，生产根升级到 0028

- **类型**：功能完成 / 生产迁移 / 最终验收
- **状态或版本**：生产根从 0018 升级到 `0028_h2_snapshot_prompt`；F01–F10 完成；H2 功能层收口
- **背景与原因**：迁移完成后仍有 Expert CRUD/直属会话、WorkspaceExpert、参与者/next_composition、RunAttempt/Snapshot/Invocation、ask_expert、主执行者切换、MemoryCommit、RunComposition 和最终前端验收未完成。
- **变更内容**：按 F01–F10 完成功能层；0028 冻结 Snapshot prompt/hash、覆盖 WorkspaceExpert 活动 Run 更新/归档守卫、Expert DELETE 与 Workspace 来源解耦；F08 完成 11 条隔离数据根 Playwright；生产根先整根备份，再 0018→0028，正常 Host/API 冒烟通过，随后创建升级后整根备份与带 checkpoint 的 DB 基线。
- **验证**：最终独立总审 PASS，P0/P1=0；后端 493、前端 145、Playwright 42+1、契约 28、CLI 86；0018 空库/真实生产只读副本→0028、旧 0022/0024 补表、单 head、备份/恢复、正常 Host/API 冒烟和 H2 11 条均通过；生产 DB integrity ok、外键 0，3 Workspace/4 Conversation/1 Run/1 Message 保留，Snapshot prompt 35405/hash 64。
- **未验证/边界**：真实外部 Provider、Windows/macOS 未验证；团队编排不属于 H2；当前备份基线只保证 Host DB 与显式 checkpoint，整根备份另行保留。
- **关联链接**：[H2 Runbook](../../runbooks/h2-expert-migration.md)、[H2 Spec](../../specs/local-harness/h2-expert-scopes.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)

## 2026-12-10 — H2-F10 最终 P1 加固

- **类型**：数据库迁移 / 执行快照 / 并发守卫 / 资源删除 / API 契约 / 前端 / 测试 / 文档
- **状态或版本**：新增 `0028_h2_snapshot_prompt`；FUNCTIONAL_HEAD 升到 0028，唯一 head 为 0028。F04 的 RunComposition 项此前由 F09 完成，本票补齐其 Snapshot prompt 冻结后续项。
- **背景与原因**：最终总审发现 ExecutionSnapshot 未冻结 prompt，HITL 恢复会从 live Expert 重组；workspace_expert Run 未进入 Expert 活动 Run 守卫；Expert 缺少永久 DELETE，Workspace 永久删除被 `experts.source_workspace_id` 死锁。
- **变更内容**：
  - 0028 为 `execution_snapshots` 增加非空 `system_prompt` 与 `prompt_hash`。准入把 Runtime 实际使用的完整 prompt（含 A2UI 后缀）写入 Snapshot；loop 与 Runtime Adapter 的 request_from_run 只消费 Snapshot prompt，HITL/retry 不再读取 live Expert。Snapshot prompt 为空时 loop 将 Run 结算为 failed，RuntimeRequest/Fake/Octop 稳定返回 `execution_snapshot_prompt_missing`，不回退 live Expert。
  - 历史 Snapshot 在升级时覆盖 Workspace/WorkspaceExpert/Expert 三类 scope，从当前 WRC/Expert/WorkspaceExpert override 一次性回填；A2UI 开启的行追加升级时当前 A2UI snippet，历史逐字后缀不可恢复作为明确降级策略，无法生成 snippet 时迁移失败关闭。retry 复制上一 Snapshot 的 prompt/hash。
  - 独立 Expert 的来源 Workspace 已删除时，准入不再按空 `workspace_id` 查询 Workspace，而是用保留的 `working_root` 构建 sandbox/Snapshot；回归覆盖“删来源 Workspace→创建直属会话→POST Run 202→Snapshot.working_root 保留”。
  - `has_active_for_expert` 同时覆盖直属 Conversation 与 `run_attempts → execution_snapshots(scope_kind=workspace_expert) → workspace_experts.expert_id`；PATCH/archive 在 Expert 锁内 409 `expert_busy`。WorkspaceExpert 准入同时持有实例与所属 Expert 锁，关闭“检查无活动 Run→写 Snapshot”窗口。
  - `update_next_composition`、`attach_participant`、`detach_participant` 与 Run 准入统一使用 Conversation 串行锁；准入在会话锁内重新解析当前组合，再按目标身份获取实例/Expert 锁，覆盖“准入等待期间 Workspace→WorkspaceExpert 切换”，不再只用初始 Workspace 锁创建 WorkspaceExpert Run。
  - `prompt_hash` 不仅是审计字段：执行前重新计算 Snapshot prompt 的 SHA-256，与冻结值不一致时以 `execution_snapshot_prompt_hash_mismatch` 失败关闭。
  - RunDTO/ExecutionSnapshotDTO 默认只返回 `prompt_hash`，不再返回完整 `system_prompt`；完整 prompt 仍保存在 `execution_snapshots` 供执行与审计，避免约 35k 的内部 A2UI 提示词进入默认 API 与前端类型。
  - 新增 `DELETE /api/workbench/experts/{id}?confirm=true`：必须已归档、无活动 Run、无 WorkspaceExpert 引用；稳定错误码为 `expert_delete_confirmation_required`、`expert_not_archived`、`expert_busy`、`expert_in_use`。删除清理直属 Conversation/messages/Run/RunEvent/Attempt/Snapshot/Invocation/Approval/Artifact、Expert-owned MemoryCommit 与 Expert Home，保留 Workspace、WorkspaceExpert 共享记忆与用户文件；Home 先隔离，事务失败恢复。
  - Workspace 永久删除不再被 `experts.source_workspace_id` 阻断；同一事务解除来源指针，保留 Expert 定义、`working_root` 与 Home。0028 同步放宽 Expert 来源/工作根 CHECK，并在降级前拒绝存在独立 Expert 的库。
  - 前端已归档 Expert 增加“永久删除”确认对话框；OpenAPI/TypeScript 重新生成；favicon 用最小 `data:` link 消除 404。
- **影响模块**：0028 迁移、migration_revisions、db_models、AttemptRepository、RunRepository、Store、ExpertService/ExpertCommands/路由/适配器、RunAdmission/ExecutionLoop/Runtime Adapter、WorkspaceService、schemas/views/records、F10 后端回归、F01/F04/F07/F09/ticket09 迁移断言、前端 ExpertSettings/App/SettingsPage/client、OpenAPI/TS、H2 文档。
- **兼容性**：0028 前的 Snapshot 由迁移一次性回填，旧 Run 仍可读/恢复；0028 后的执行不读 live Expert，空 prompt 不再回退。默认 Run/Snapshot DTO 移除 `system_prompt`，只保留 `prompt_hash`；需要完整 prompt 时走数据库审计，不通过默认 API 暴露。删除是新增方法；Workspace 删除语义从 409 改为 204 并解除来源，属于本次明确修复。降级删除 prompt 列并恢复旧 Expert 约束；独立 Expert 存在时需人工确认。
- **验证**：F10 专项 13 项覆盖 prompt/hash 冻结与 hash 不符失败、HITL 忽略 live Expert、空 prompt 失败关闭、三 scope A2UI 回填、workspace_expert 活动 Run 409、准入锁、准入等待期间 attach/组合切换、删来源后 Expert 直属 Run、Expert 删除确认/引用/清理、Workspace 删除解耦与单 head。后端全量 493、contracts 28、CLI 86、前端 145 与 Playwright 42 passed/1 skipped 通过；Ruff、tsc、Vite build、OpenAPI/TS 零漂移、文档/UI/边界/内部架构通过；0018 空库与真实生产只读副本升级 0028（integrity ok、外键 0、prompt 已回填），0028 备份恢复 integrity ok、外键 0。
- **并发矩阵**：后端全量与 Playwright 改为串行执行；本轮串行后端 493 项、Playwright 42 passed/1 skipped。此前二者并行时出现一次 `expert_runtime_init_failed`，串行矩阵未复现，保留为环境并发风险，不以重试或跳过掩盖。
- **未验证项**：团队编排、真实外部模型与 Windows/macOS 不在本票范围。
- **关联链接**：[0028 迁移](../../../app/backend/migrations/versions/0028_h2_snapshot_prompt.py)、[F10 后端测试](../../../app/backend/tests/test_h2_f10_final_hardening.py)、[Expert 路由](../../../app/backend/src/api/routes/experts.py)、[ExpertSettings](../../../app/frontend/src/app/ExpertSettings.tsx)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F09 请求级 RunComposition 与 Snapshot 参与者投影

- **类型**：功能 / 数据库迁移 / 领域模型 / API 契约 / SSE 事件 / 前端展示 / 测试 / 文档
- **状态或版本**：新增 `0027_h2_run_composition`；FUNCTIONAL_HEAD 升到 0027，唯一 head 为 0027。Run 创建时冻结请求级 RunComposition，Run 与 ExecutionSnapshot 共享该投影；团队编排仍未实现。
- **背景与原因**：0022 的 `next_composition` 是可编辑草稿，F06 在准入时多次读取 live 草稿解析主执行者；Run/Snapshot 没有参与者 roster 与请求级组合事实，历史 Run 无法证明当时执行的是哪一组参与者，草稿并发或后续修改也可能污染请求边界。
- **变更内容**：
  - 新增 domain `RunComposition`：主执行者 kind/id、去重有序参与者、requested_revision、created_at 与 SHA-256 hash；严格校验专家主执行者属于参与者、revision 为正整数，读取历史 JSON 时重算 hash，legacy 形状只允许空参与者的历史回填。
  - 新增 0027：为 `runs` 与 `execution_snapshots` 增加 `composition_json`，按历史 Run 的 scope_kind/scope_id/runtime_revision/created_at 回填 legacy composition（空参与者），所有历史 Snapshot 同步写入同一组合。降级删除两列，重新升级再次按 legacy 形状回填，不伪造参与者。
  - 准入在运行身份锁内从 `Conversation.next_composition` 与 `conversation_participants` 冻结组合；参与者必须已加入当前 Conversation、同 Workspace、实例与 Expert 未归档，专家主执行者仍走实例 runtime Home/revision 校验。Run/Snapshot 与执行路径不再在创建后回读 live 草稿。
  - 创建 Run 与首个 Attempt 后写入 `run.composition_selected` 持久事件，payload 含 run_id、attempt_id、composition_hash 与完整组合；Run seq 与事件序号保持一致。
  - 幂等重放先于组合解析：同 operation_id 直接返回原 Run 并补齐 Attempt，不因 Expert/WorkspaceExpert 随后归档而失败；消息冲突校验保持原语义。
  - `RunDTO`、`ExecutionSnapshotDTO` 增加 `RunCompositionDTO | null`，Conversation Snapshot 的 runs 同步返回；只有旧 schema 缺列或 0027 行为 NULL 时才按 scope 回退 legacy。非空的损坏组合返回不可用，不静默伪造历史。0027 组合列不映射为 ORM 常规列，避免 0017/0018 只读 schema 的查询失败。
  - retry 创建的新 Attempt/Snapshot 继承 Run 的冻结组合；取消只结算 Attempt/Run 状态，不重写组合。历史 Attempt 继续保留各自快照。
  - 前端 RunTrace 在历史/活动过程详情展示冻结主执行者、参与者数量与组合 hash 前缀；后续草稿切换不改变已创建 Run 的展示。
- **影响模块**：0027 迁移、migration_revisions、domain/run_composition、store、Run/Snapshot 仓储、Application Run/Snapshot View、schemas、composition/records、RunEvent、后端 F04/F06/F07/F09 测试、frontend RunTrace/styles、OpenAPI/TypeScript、H2 spec/execution model/roadmap/overview/runbook/changelog。
- **兼容性**：0018–0026 历史库结构不改写，只增量加列并回填 legacy 组合；旧 Run 仍可读，参与者为空不表示当时没有草稿。历史 Run/Snapshot 不随后续 next_composition 变化。备份必需表不变，因为 0027 不新增表；降级会丢弃组合列，需在维护窗口整体回退代码、生成物与 revision。
- **验证**：新增 9 项 F09 后端测试，覆盖领域 hash/严格校验、普通 Workspace、参与者 roster、F06 专家切换、ask_expert 父 Run、草稿变更不影响旧 Run、legacy 回填、0026↔0027 升降级、已归档 Expert 的同 operation_id 幂等重放、损坏组合不回退 legacy、retry/cancel 后 Run/Attempt 组合不变；相关 F04/F06/F07 迁移 head 断言与事件序列回归同步更新。后端全量 480 项、Ruff check/format、前端 tsc/144 项 Vitest/build、contracts 28 项、Playwright 31 passed/1 skipped、OpenAPI/TS 零漂移、备份/迁移、边界（16 legacy / 0 NEW / 0 STALE）与文档检查通过。
- **未验证项**：团队/多专家编排、SetupRequest、依赖解析、真实外部模型与跨平台矩阵不在本票范围；Playwright 未新增 F09 专属场景。
- **关联链接**：[0027 迁移](../../../app/backend/migrations/versions/0027_h2_run_composition.py)、[RunComposition 领域](../../../app/backend/src/domain/run_composition.py)、[F09 后端测试](../../../app/backend/tests/test_h2_f09_run_composition.py)、[RunTrace](../../../app/frontend/src/features/conversation/RunTrace.tsx)、[执行模型](../../specs/local-harness/execution-model.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F08 前端最终整合与 H2 验收矩阵（审查修订）

- **类型**：前端整合 / 端到端验收 / 迁移验证 / 缺陷修复 / 文档
- **状态或版本**：F08 done。先合入 F09/0027 的请求级 RunComposition，再按审查意见强化验收；F04 的 RunComposition 项由 F09 完成，F08 不重复宣称。
- **背景与原因**：首轮 F08 的浏览器错误/旧接口 fixture 不是自动 fixture，7 条用例并非每条都真正执行断言；多 Workspace、checkpoint、归档历史、config sync、删除清理与组合冻结也缺少真实执行级证据。审查同时要求修正“7 条统一断言”的夸大表述。
- **变更内容**：
  - `browserErrors` 与 `profileRequests` 改为 `{auto: true}`，全部 11 条 H2 Playwright 用例都实际执行无 console/page error、无 `/profiles` 断言。
  - 新增/强化验收：普通 Workspace 组合与 participants；Expert 直属多会话真实 checkpoint 行；参与→主执行者切换→Run/Snapshot 组合 hash 冻结；多 Workspace 各自实际 Run 并比对 Snapshot `runtime_home/memory_namespace` 与各自 `.octop/checkpoints.sqlite` 行；归档后 `GET /runs/{id}` + Attempt/Snapshot 回读；MemoryCommit UI/API/DB owner 隔离；活动 Run 下参与者/next_composition 409；config_overrides 与显式 sync 只影响后续 Run；实例永久删除清理 runtime/checkpoint 并保留 Expert/Workspace 记忆；390px 与 `#/settings/memory` 直链刷新。
  - E2E 专用 Fake Runtime 增加 `SYNCORE_FAKE_CHECKPOINTS=1` 下的真实 checkpoint SQLite 行，并将 `config_hash` 补齐 provider/model/thinking/revision/a2ui 字段，与真实 Provider 指纹语义对齐；默认生产路径不写该测试文件。
  - `RunTrace` 展示请求组合主执行者、参与者数量与 hash 前缀；F09 的 `RunDTO/ExecutionSnapshotDTO` 与 Conversation Snapshot runs 暴露 `composition`，历史 Run/Snapshot 不随后续草稿变化。
- **影响模块**：`app/frontend` App/RunTrace/H2 E2E、`app/backend` fake runtime 与 E2E 启动脚本、H2/工作台/迁移文档与票 04/08。
- **兼容性**：不改变产品 API、生产 runtime 行为或数据库结构；checkpoint 写入仅在 E2E 环境变量下启用。Fake config hash 只影响测试 runtime 的指纹，使 model/revision 变化可观测。
- **验证**：后端全量 480 项、公共契约 28 项、CLI 86 项、前端 144 项 Vitest、tsc 与 Vite build 通过；Playwright 全量 42 passed / 1 skipped（视觉快照按设计跳过），H2 11 条全过；Ruff、OpenAPI/TS 零漂移、文档/UI/交付边界/内部架构（16 legacy / 0 NEW / 0 STALE）通过。
- **迁移与恢复**：0018 空库升级到 0027；真实生产库副本（0018）升级到 0027，`integrity_check=ok`、外键 0、单 head；旧 0022/0024 补表矩阵、post-09 备份与临时恢复通过。原生产数据根仍只读复制，未被改写。
- **未验证项**：真实外部 Provider、Windows/macOS 未在本轮重跑；F05 失败/超时/未知副作用分支仍由后端 API/单元回归覆盖，未在浏览器 E2E 重复；团队编排未实现。
- **关联链接**：[H2 E2E](../../../app/frontend/tests/e2e/h2-acceptance.spec.ts)、[F09 历史](#2026-12-10--h2-f09-请求级-runcomposition-与-snapshot-参与者投影)、[H2 spec](../../specs/local-harness/h2-expert-scopes.md)。

## 2026-12-10 — H2-F06 WorkspaceExpert 主执行者切换

- **类型**：功能 / 数据库迁移 / 执行身份 / API 行为 / 前端展示 / 测试 / 文档
- **状态或版本**：新增 `0026_h2_workspace_expert_main`；FUNCTIONAL_HEAD 升到 0026。WorkspaceExpert 可直接担任下一 RunAttempt 主执行者；完整 RunComposition、切换事件与团队编排未实现。
- **背景与原因**：0022 已保存 participants 与 next_composition 草稿，F05 已实现 Run 内 ask_expert 子调用，但下一 Run 仍总按 Conversation 所有权使用 Workspace 默认 Agent。需要把草稿真正解析为实例执行快照，同时保持 Conversation 所有权、历史 Attempt 和 Workspace 权限上限不变。
- **变更内容**：
  - 新增 0026：SQLite 表重建放宽 `runs.scope_kind` CHECK 到 `workspace_expert`，保留列、`uq_run_operation`、活动 Run 部分唯一索引与外键；迁移后执行 `foreign_key_check`。降级只在无 `workspace_expert` Run 时恢复旧 CHECK，否则明确拒绝。备份必需表与 0018 contract 语义不变。
  - `RuntimeIdentity` 新增 WorkspaceExpert 解析：实例 ID 作为 runtime/scope ID，实例 `runtime_home`、Workspace 根、固定 `expert_revision`、config_overrides 后的 prompt/provider/model/thinking/reasoning，以及与普通 Workspace 相同的 memory namespace；Expert 直属仍使用独立 Expert namespace。
  - Run 准入按 Conversation 所有权与当前 next_composition 选择执行者；WorkspaceExpert 需同 Workspace、实例/Expert/Workspace 未归档且 runtime Home 可用。活动 Run 修改组合返回 `conversation_busy`，归档 Expert 的主执行者写入返回冲突。
  - 准入 `prepare_request` 与 ExecutionSnapshot 使用同一个 Workspace 共享 memory namespace，因此 prepared `config_hash` 与实际 Attempt Snapshot 一致；ask_expert 子请求也在 prepare 前注入父 Run namespace，避免同类重建。
  - ExecutionSnapshot 固化 `scope_kind/scope_id/runtime_id/working_root/runtime_home/memory_namespace/policy/model/revision/config_hash`；执行循环只消费 Snapshot，并仅对 `scope_kind=workspace` 的主 Agent 挂载 `ask_expert`。Run 的 config_hash 指纹加入 scope。
  - Conversation Snapshot 的 owner 仍按 Conversation 所有权投影，不因执行者切换变成 WorkspaceExpert；历史 Run/Attempt/Snapshot 完全保留。取消、HITL 恢复、重试继续使用原 Snapshot 的执行身份。
  - 前端切换 primary 时不再清空活跃参与者；RunTrace 过程详情展示历史 Attempt 的 scope/runtime/model。OpenAPI/TS 无新增 DTO 或字段。
- **影响模块**：0026 迁移、migration_revisions、domain/ownership、persistence/runtime_identity、application/runs/expert/admission/loop、runtime_fake/octop provider fingerprint、store/conversations、H2 与迁移测试、App/ConversationComposition/RunTrace/styles。
- **兼容性**：0018–0025 历史结构与会话数据不改写；普通 Workspace 与 Expert 直属路径保持原有所有权和 memory namespace。已有 next_composition 仅在主执行者非空时改变后续 Run 的执行者，历史执行事实不变；没有 WorkspaceExpert 历史的库可降级 0026。
- **验证**：新增 8 项 F06 后端回归（含 prepared namespace/config_hash、0025→0026 历史数据升级、API 活动 Run 冲突、旧 Snapshot memory 兼容与降级保护）与 3 项前端相关 Vitest；后端全量 471 项、前端 143 项、contracts 28 项、Playwright 31 passed/1 skipped、Ruff/OpenAPI 零漂移与文档/边界检查通过，见总览验证段。
- **未验证项**：完整 RunComposition 持久对象/切换事件、Run 内多专家编排、团队、真实外部模型与跨平台矩阵不在本票范围。
- **关联链接**：[0026 迁移](../../../app/backend/migrations/versions/0026_h2_workspace_expert_main.py)、[F06 后端测试](../../../app/backend/tests/test_h2_f06_workspace_expert_main_switch.py)、[组合保留测试](../../../app/frontend/src/features/conversation/composition.test.ts)、[RunTrace](../../../app/frontend/src/features/conversation/RunTrace.tsx)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2 F03/F05/F07 候选集成

- **类型**：集成 / 验证 / 文档
- **状态或版本**：候选分支从 `21b3a2e` 依次合并 F07 `d420136` 与 F05 `17b4092`，保留 0025 双父 merge、分支感知备份、Workspace 永久删除硬清理记忆，以及 `ask_expert` 未结算子工具中断。
- **验证**：后端 463 项、Ruff check/format、前端 tsc/140 项 Vitest/build、Playwright 31 passed/1 skipped、contracts 28 项、OpenAPI/TS 生成无漂移、文档/边界/内部架构通过；F05 专用回归验证 Invocation/Run interrupted、Attempt `unknown_side_effects=true` 且无 `run.completed`。
- **边界**：未实现 RunComposition、直接主执行者切换、专家互调；未启动 F06。

## 2026-12-10 — H2-F03 ConversationParticipant 与 next_composition

- **类型**：功能 / 数据库迁移 / API / 契约 / 前端展示 / 测试 / 文档
- **状态或版本**：新增 `0022_h2_conversation_participants`；FUNCTIONAL_HEAD 升到 0022。参与者关系与下一轮组合草稿可用；ask_expert、直接切换主执行者、RunComposition 与 MemoryCommit 未实现。
- **背景与原因**：Workspace 已有 Expert 实例，但 Conversation 无法登记参与关系，也不能在无活动 Run 时声明下一轮主执行者/参与者；直接在 Run 时读取当前配置会缺少历史与冲突边界。
- **变更内容**：
  - 新增 `conversation_participants`：id、conversation/workspace_expert 外键、固定 role、created_at；`(conversation_id, workspace_expert_id)` 唯一，索引与 ON DELETE CASCADE；`conversations.next_composition` 增加可空 JSON。
  - next_composition 规范化为 `primary_workspace_expert_id` 与去重有序的 `participant_workspace_expert_ids`；主执行者必须属于参与者，空草稿存 NULL。读取时丢弃未知键与失效 ID，写入时严格校验。
  - 新增参与者查询/attach/detach 与 next-composition PATCH API；校验 Workspace Conversation、同 Workspace、实例未归档、Conversation 未归档，活动 Run 返回 `conversation_busy`。重复 attach/detach 幂等。
  - ConversationDTO 与 Snapshot 返回 participants 摘要（实例、Expert 名、归档状态）与 next_composition；检查器「计划」页提供摘要、主执行者选择与参与者勾选器。
  - 实例归档保留参与关系供历史读取，但从所有草稿中移除；实例删除移除参与关系；Conversation 与 Workspace 删除清理参与者。
- **影响模块**：0022 迁移、ConversationParticipant ORM、Conversation repository/service、application conversation ports/use cases/views、HTTP schemas/routes、composition records/adapters、WorkspaceExpert 归档/删除清理、OpenAPI/TS、InspectorPanel/ConversationComposition/App/client/styles。
- **兼容性**：0022 为增量功能迁移，不改写 0018/0019/0020/0021 结构；旧 Conversation 的 next_composition 为 NULL、participants 为空，普通 Workspace 仍可执行。参与者不是 Conversation 所有者，归档/删除不删除 Expert 或 Workspace 共享状态。
- **验证**：新增 5 项 F03 迁移/API 回归，覆盖 0021→0022 升级与降级、唯一约束/外键、attach/detach 幂等、活动 Run 冲突、Workspace/归档边界、next_composition 规范化、快照摘要、实例归档/删除与 Conversation/Workspace 清理；后端 439 项、Ruff check/format、前端 tsc/137 项 Vitest/build、Playwright 31 passed/1 skipped（含组合选择器真实浏览器流程）、OpenAPI/TS、contracts 27 项、迁移、边界、内部架构与文档检查通过；合并集成分支 7b17343 后，F03/F05/F07 联合验证为后端 456 项、前端 139 项 Vitest、contracts 28 项与同一组检查通过。
- **未验证项**：ask_expert 子调用、直接切换主执行者、RunComposition、MemoryCommit、真实外部模型与平台矩阵未在本票验证。
- **关联链接**：[0022 迁移](../../../app/backend/migrations/versions/0022_h2_conversation_participants.py)、[F03 后端测试](../../../app/backend/tests/test_h2_f03_participants_composition.py)、[组合组件](../../../app/frontend/src/features/conversation/ConversationComposition.tsx)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F07 MemoryCommit 与长期记忆写入

- **类型**：功能 / 数据库迁移 / application 用例 / API / 契约 / 前端 / 测试 / 文档
- **状态或版本**：新增 `0024_h2_memory_commits`；FUNCTIONAL_HEAD 升到 0024。Expert/Workspace 长期记忆可显式提交、审查、撤销与软删除；参与者与 RunComposition 未实现。
- **背景与原因**：此前长期记忆只有目标设计，Host 没有可审计的显式提交事实。需要把 owner、来源 Conversation/Run/Attempt、actor、内容 hash、revision、审查与撤销收束到 application 边界，并明确 WorkspaceExpert/checkpoint 不能写入长期记忆。
- **变更内容**：
  - 新增 `memory_commits`：owner_kind 仅 `expert`/`workspace`，来源链、actor、SHA-256、owner 内唯一 revision、review_status、supersedes/copied_from、幂等键、审查/撤销/软删除 actor 与时间；约束拒绝 WorkspaceExpert 与非法 actor/review 状态。
  - 新增 `application/memory_commits` 用例与窄 ports；持久化校验 owner 存在、来源 Conversation 归属、Run/Attempt 链一致、同 owner supersedes、幂等键重放内容一致，并由应用计算内容 hash。
  - 新增 `/api/workbench/memory-commits` 列表/创建/读取/审查/撤销/复制/删除；读取与变更都要求显式 owner 参数，跨作用域读取返回 404。跨作用域复制只能从已审查通过且未撤销/删除的源提交创建新的待审副本。
  - 删除为软删除，保留内容 hash 与来源链；撤销记录 actor/时间。备份必需表在 revision≥0024 时包含 `memory_commits`，所有权摘要按 owner 统计审查/撤销/删除状态，恢复保留 owner 与来源链。
  - 设置页新增“长期记忆”入口，支持按当前 Workspace/Expert 列出、提交、通过/拒绝、撤销与删除；OpenAPI/TypeScript 同步。
- **影响模块**：0024 迁移、db_models、application/memory_commits、persistence/memory_commit_service、composition、API/schemas、backup、OpenAPI/TS、SettingsPage/MemorySettings/styles、H2 spec/runbook/roadmap/changelog。
- **兼容性**：0021 结构未修改；0022 与 0024 均从 0021 分叉，0025_h2_participants_merge 以双父合并两条分支，当前唯一 head 为 0025；不存在 0023 迁移。旧 0024 库升级到 0025 时由 Alembic 补跑 0022 的 participants/next_composition，不会丢失已有 memory_commits。历史备份不要求新表；0018 后普通启动继续升级到 0025，0017 及更早仍停在 contract 闸门。检查点/runtime 不自动产生提交。
- **验证**：新增 16 项 F07 API/迁移/备份/runtime 排除回归和 2 项前端 MemorySettings 组件回归；覆盖唯一 head 0025、0021→0022→0025 与 0021→0024→0025、旧 0024 补 participants、ORM/迁移索引一致、Workspace 永久删除同事务清理 owner 记忆、并发同幂等键回读、分支感知备份必需表和前端软删除。最终后端全量 462 项、前端 140 项、Playwright 31 passed/1 skipped、contracts 28 项、Ruff、OpenAPI/Schema、文档/边界/内部架构检查通过。详见总览验证段。
- **未验证项**：参与者、RunComposition 与记忆注入运行时上下文尚未实现；真实外部模型与 Windows/macOS 未在本票重跑。
- **关联链接**：[0024 迁移](../../../app/backend/migrations/versions/0024_h2_memory_commits.py)、[F07 API 测试](../../../app/backend/tests/test_h2_f07_memory_commits.py)、[F07 迁移测试](../../../app/backend/tests/test_h2_f07_migrations.py)、[H2 spec](../../specs/local-harness/h2-expert-scopes.md)。

## 2026-12-10 — H2-F05 受控 ask_expert 子调用

- **类型**：功能 / API / 契约 / 前端展示 / 测试 / 文档
- **状态或版本**：不新增迁移；F05 复用 0021 `agent_invocations`，集成分支功能 head 为 0024。Workspace 主 Agent 的受控 `ask_expert` 可用；WorkspaceExpert 直接担任下一 Attempt 主执行者、参与者/RunComposition 仍未实现。
- **背景与原因**：WorkspaceExpert 已有独立 runtime Home 与 Workspace 共享记忆，但主 Agent 没有受控子调用入口。不能直接打开 Octop 自动 subagent，否则会绕过 Workspace 边界、产生侧栏会话或把子执行者错误提升为主执行者。
- **变更内容**：
  - 新增 application `AskExpertService`：只接受 Workspace 主 Agent 的显式 Host 上下文；校验实例活跃、属于当前 Workspace、Expert/Workspace 未归档、runtime Home 可用；同实例调用串行化。未登记 ID、跨 Workspace、归档与嵌套调用均有稳定错误码。
  - 新增 runtime `ask_expert(workspace_expert_id, task)` 工具：模型参数只有目标 ID 和任务文本；run/attempt/conversation/workspace/memory 上下文只从 LangGraph `ToolRuntime.configurable` 注入。仅 Workspace 主请求挂载，子调用请求明确不挂载，不能继续派生。
  - 子调用创建 `AgentInvocation`，使用实例 `runtime_home`、`workspace_expert_id` 作为独立 runtime identity、独立 `invocation_thread_id` 和父 Run 的 Workspace memory namespace；不创建 Conversation，不写私有长期 memory。
  - 事件写入父 Run 调用树：`invocation.started/completed/failed/cancelled/timed_out` 及子工具事件；顶层携带父 `run_id/attempt_id`，payload 携带 `invocation_id/parent_invocation_id/workspace_expert_id`。子文本只作为 tool result 返回主 Agent，不污染父 Run 消息 delta。
  - 取消父 Run 时取消子工具并结算 Invocation；超时落 `timed_out`；子工具已接受但结果丢失落 `interrupted`，父 Run 同步 `interrupted` + `unknown_side_effects`，禁止自动重放。成功收尾前再次检查子流 `pending_tools`；即使子流正常结束，只要存在未结算 `tool.started`，也先取消子 runtime 并按未知副作用结算，不能记为 succeeded。
  - `GET /runs/{id}/trace` 增加 `invocations` 调用事实列表（含 parent/thread/status/usage/error）；前端 RunTrace 渲染最小专家调用树。结构化日志增加 `run_id/attempt_id/invocation_id/conversation_id` 关联字段，日志契约与 OpenAPI/TS 同步。
- **影响模块**：application/runs/ask_expert、runtime/octop/ask_expert、AgentFactory/StreamProjector、Run loop/coordinator/store/Attempt repository、Run trace API/DTO、frontend RunTrace/styles、logging contract、OpenAPI/TS、H2 spec/runbook/overview/changelog。
- **兼容性**：复用 0021 的 `agent_invocations` 表，无 DDL 变化；`RunTraceDTO` 只新增默认空列表，旧客户端可忽略。ask_expert 默认只在 Workspace scope 注入，Expert 直属与子调用不可用；不改 Workspace/Sandbox policy，不接受模型传入的权限或记忆参数。
- **验证**：新增 8 项 F05 回归，覆盖成功回传、Invocation 关联与独立 thread、Workspace memory 继承、无侧栏会话、嵌套/未登记/跨 Workspace/归档拒绝、真实 Octop 工具仅工作区挂载、父 Run 取消整树结算、超时、异常与子流正常结束但工具未结算的未知副作用、trace/日志关联；前端 RunTrace 3 项 Vitest 与 tsc 通过。同步集成分支 21b3a2e 后后端全量 456 项、前端 139 项 Vitest/build、契约 28 项通过。
- **未验证项**：WorkspaceExpert 直接担任主执行者、参与者/RunComposition、专家互调与多级 Invocation 树未实现；真实外部模型下的 ask_expert 工具调用未在本票重跑。
- **关联链接**：[F05 后端测试](../../../app/backend/tests/test_h2_f05_ask_expert.py)、[AskExpertService](../../../app/backend/src/application/runs/ask_expert.py)、[Octop 工具](../../../app/backend/src/runtime/octop/ask_expert.py)、[H2 Spec](../../specs/local-harness/h2-expert-scopes.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。


## 2026-12-10 — H2-F04 RunAttempt、ExecutionSnapshot 与 AgentInvocation 基础

- **类型**：功能 / 数据库迁移 / 状态机 / API / 契约 / 前端展示 / 测试 / 文档
- **状态或版本**：新增 `0021_h2_run_attempts`；FUNCTIONAL_HEAD 升到 0021。Run/Attempt 两层事实、Attempt 关联与历史回填可用；参与者、RunComposition、ask_expert 与 MemoryCommit 未实现。
- **背景与原因**：Run 之前只有兼容快照列，没有不可变执行事实；审批、Artifact、事件与子调用无法稳定关联到某次具体执行，也无法区分普通 HITL、取消、恢复和重试。
- **变更内容**：
  - 新增 `execution_snapshots`、`run_attempts`、`agent_invocations`。每个 Attempt 唯一引用一个 Snapshot；`(run_id, attempt_no)` 唯一，部分唯一索引保证每个 Run 只有一个活动 Attempt。
  - Snapshot 唯一定义 scope、模型、policy/policy_hash、capabilities、runtime_revision、config_hash、working_root/runtime_home 与 memory namespace；执行循环改为只消费 Attempt Snapshot，Run 旧列保留为历史兼容投影。
  - Run 状态由全部 Attempt 汇总（cancelling 为资源结算宽限期）；普通 HITL 留在同一 Attempt，取消结算当前 Attempt，重启恢复与显式重试创建新 Attempt/Snapshot。重启恢复会读取持久 tool 事件：存在未结算 `tool.started` 或 unknown 标记时，Run/Attempt 置 `unknown_side_effects=True` 并带 `backend_restart` 原因；retry 拒绝，只有人工结算后才允许。
  - RunEvent、Approval、Artifact 增加可空 `attempt_id` 并回填历史；SSE 顶层与 payload 携带 attempt_id；AgentInvocation 预留 run/attempt/parent/workspace_expert/thread/status/usage/error 基础。
  - 0021 从 0020 升级并回填历史 Run、审批、产物与事件；0017 pre-contract 只读快照兼容旧 schema；备份必需表按 revision 条件扩展。
  - 新增 `POST /api/workbench/runs/{id}/retry` 与 `POST /runs/{id}/settle-unknown`；人工结算把 actor/result/note/时间写入 `run.unknown_side_effects_settled` 事件，再清除 Attempt 的 unknown 标记，并在 RunAttemptDTO 暴露 unknown_settled_at/by/result。RunDTO 增加 active_attempt_id/attempts 与 Snapshot 投影；前端运行轨迹显示“第 N 次执行”。
- **影响模块**：domain/run_attempts、db_models、Attempt repository、store、Run admission/execution loop/journal、Approval/Artifact/RunEvent、Run API/DTO、OpenAPI/TS、前端 RunTrace；0021 迁移；备份与 H2 pre-contract 兼容。
- **兼容性**：0018/0019/0020 未修改；旧 Run 列与 DTO 字段保留，新增字段向后兼容。0018 之后普通启动升级到 0021；0017 及更早仍停在 contract 闸门。未知副作用不自动重放，重试只接受已结算 Run。
- **验证**：新增 10 项 F04 回归；后端全量、Ruff check/format、前端 tsc/134 项 Vitest/build、Playwright 30 passed/1 skipped、OpenAPI/TS、契约、备份/恢复、边界与内部架构检查通过。0017 历史仓储用例只补可空 `attempt_id` 列以兼容新 ORM，不改变 0017 所有权断言。详见总览验证段。
- **未验证项**：参与者、RunComposition、ask_expert 调用树与 MemoryCommit 未实现；Windows/macOS 与真实外部模型未在本票重跑。
- **关联链接**：[0021 迁移](../../../app/backend/migrations/versions/0021_h2_run_attempts.py)、[F04 后端测试](../../../app/backend/tests/test_h2_f04_run_attempts.py)、[F04 API 测试](../../../app/backend/tests/test_h2_f04_run_api.py)、[执行模型](../../specs/local-harness/execution-model.md)。

## 2026-12-10 — H2-F02 WorkspaceExpert 生命周期

- **类型**：功能 / API / 数据库迁移 / 前端 / 契约 / 测试 / 文档
- **状态或版本**：新增 `0020_h2_workspace_experts`；WorkspaceExpert 加入、typed 配置覆盖、显式同步、归档与确认删除可用；参与者、RunComposition 与 MemoryCommit 未实现，RunAttempt 由 F04 接续完成
- **背景与原因**：0019 只完成 Expert 定义与直属 Conversation；Workspace 需要为 Expert 建立固定版本、独立 runtime 且只使用 Workspace 共享记忆的参与实例。
- **变更内容**：
  - 新增 `workspace_experts`：workspace/expert 外键、固定 `expert_revision`、JSON 存储的 typed `config_overrides`、受控 `runtime_home`、归档时间；活跃 `(workspace_id, expert_id)` 部分唯一，归档释放唯一键。
  - 新增 `/workspace-experts` 列表/创建/读取/配置更新/同步/归档/删除 API；创建校验 Workspace 活跃、Expert 存在且未归档，并建立 0700 `workspaces/<workspace-id>/runtime/participants/<instance-id>`。不创建私有长期 memory namespace。
  - Expert 更新只改自身 revision，实例保持旧 revision，只有显式 sync 才升级；所属 Workspace 有活动 Run 时更新、同步、归档与删除返回冲突。
  - 归档实例退出活跃列表但详情仍可读；永久删除要求先归档并二次确认，后端先把 runtime 隔离重命名，DB 提交后才清理，事务失败恢复原目录；只清理实例 runtime 与 `conversation_participants` seam，保留 Expert Home、Workspace runtime、共享记忆和用户文件。
  - `config_overrides` 改为 typed `WorkspaceExpertConfigOverrides`（prompt/model/provider_id/thinking/reasoning_level），未知字段在 schema 与运行时白名单均返回稳定错误码。
  - 设置页新增当前 Workspace 实例添加、同步、归档与确认删除；归档 Expert 的活跃实例禁用 revision 同步并显示原因；OpenAPI/TypeScript 同步，普通启动功能 head 前移到 0020。
- **影响模块**：0020 迁移、WorkspaceExpert ORM/application/persistence/API/composition、Workspace runtime 路径、ExpertSettings/SettingsPage/App/client/styles、OpenAPI/TS、spec/roadmap/changelog/runbook。
- **兼容性**：0020 为增量功能迁移，不改写 0019 结构；0018 仍不可降级。归档不删除历史或共享状态；同一 Expert 可跨 Workspace 建立相互隔离的实例。
- **验证**：新增 7 项生命周期与迁移测试，覆盖固定 revision、typed config/稳定错误码、0700 runtime、活跃唯一、归档释放唯一键、Workspace 活动 Run 冲突、归档历史、删除边界、删除事务失败恢复与多 Workspace 隔离；F01 迁移/启动回归更新到 0020。后端全量、前端全量、Expert E2E、OpenAPI/TS、契约、边界、内部架构与文档检查通过。
- **未验证项**：参与者与加入 Conversation、RunComposition、ask_expert、MemoryCommit 未实现，RunAttempt 由 F04 接续完成；归档后禁止加入新 Conversation 仅保留 `archived_at` seam，实现属于 F03；Windows/macOS 与真实外部模型未在本票验证。
- **关联链接**：[0020 迁移](../../../app/backend/migrations/versions/0020_h2_workspace_experts.py)、[F02 后端测试](../../../app/backend/tests/test_h2_f02_workspace_expert_lifecycle.py)、[Expert 设置](../../../app/frontend/src/app/ExpertSettings.tsx)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F01 Expert CRUD 与专家直属 Conversation

- **类型**：功能 / API / 数据库迁移 / 启动策略 / 前端 / 契约 / 测试 / 文档
- **状态或版本**：新增 `0019_h2_expert_crud`；Expert 创建/读取/更新/归档/恢复与直属多 Conversation 可用；WorkspaceExpert、参与者、RunAttempt 与 MemoryCommit 未实现
- **背景与原因**：0018 之后 Expert 只有列表/读取/更新，用户无法创建 Expert 或直属 Conversation；普通启动又只识别到 0018，后续功能迁移没有安全的应用路径。生产库已在 0018，需要在不放宽 0017 contract 闸门的前提下应用 0019+。
- **变更内容**：
  - 新增 0019 表重建与索引：`experts.kind` 限定 builtin/custom，`source_workspace_id` 与 `working_root` 必须同时存在或同时为空；名称显式不唯一，以 ID 标识；为名称/归档/来源和 `(expert_owner_id, updated_at)` 直属会话查询建立索引。
  - 新增 `POST /experts`、archive/unarchive、`POST /experts/{id}/conversations`。创建 Expert 从来源 Workspace（缺省当前 Workspace）派生 working root，建立 0700 `experts/<id>` Home 与受控 journal；default WRC 不进入 Expert API。
  - 展示字段 name/description 不改变 `runtime_revision`，prompt/provider/model/thinking/reasoning 变化才递增；活动 Run 只阻止执行配置 material change，名称/描述可更新；归档阻止新直属会话与新 Run，历史会话/快照仍可读。
  - 专家直属 Conversation 复用现有 Run 执行、取消、HITL、Artifact 与恢复路径；`GET /conversations` 支持 `expert_owner_id` 过滤，禁止同时按 Workspace 与 Expert 过滤；归档 Expert 的会话保留在专家历史列表中。
  - 普通启动策略：revision 位于 0017 及更早仍停在 contract 闸门；revision>=0018 时继续升级到功能 head（当前 0019）。直接 Alembic head 的 0018 闸门保持不变。
  - 设置页新增最小 Expert 管理（列表、创建、编辑、归档/恢复、新建/打开直属会话）；OpenAPI 与 TypeScript 同步。
- **影响模块**：`app/backend/src/experts.py` 对应的 `persistence/expert_service.py`、experts/application routes、store/repository、run admission、migrations_runner/main、0019；`app/frontend/src` 的 ExpertSettings/SettingsPage/App/client/styles 与 E2E；OpenAPI/TS 生成物；H2 spec、overview、Runbook 与 changelog。
- **兼容性**：0019 是普通功能迁移，不改写 0018 已删除结构；0018 仍不可降级。Expert 名称不唯一是有意策略；归档不删除 Home 或历史数据。已有 0018 库启动会自动升级到 0019，0017 旧库不会自动跨过闸门。
- **验证**：新增 4 项迁移/启动回归与 9 项 Host/异步/权限回归，覆盖生产型 0018 数据升级、0017 闸门、约束/索引、创建/Home/来源根、名称重复、Provider 绑定、revision、活动 Run、归档历史、直属多会话、Run/HITL/Artifact/取消与 Home/memory 隔离。后端全量、Ruff、前端 tsc/129 项 Vitest/build、Expert CRUD + 全量 Playwright、OpenAPI/TS、契约、边界、内部架构与文档检查见最终记录。
- **未验证项**：WorkspaceExpert、参与者、RunComposition/RunAttempt、MemoryCommit 未实现；真实外部模型与 Windows/macOS 未在本票验证。
- **关联链接**：[0019 迁移](../../../app/backend/migrations/versions/0019_h2_expert_crud.py)、[F01 后端测试](../../../app/backend/tests/test_h2_f01_expert_crud.py)、[F01 迁移测试](../../../app/backend/tests/test_h2_f01_migrations.py)、[Expert 设置](../../../app/frontend/src/app/ExpertSettings.tsx)、[H2 Runbook](../../runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2 真实生产根迁移到 0018

- **类型**：生产迁移 / 验收 / 备份恢复 / 浏览器
- **状态或版本**：生产数据根已从 0014 迁移到 `0018_h2_contract_cleanup`；旧表/旧列/旧映射/旧 Home 已删除
- **背景与原因**：真实生产根仍停留在 0014，包含 3 Workspace、4 Conversation、3 default Profile、1 failed Run、1 Message 和 b579 Profile 的 2 条 checkpoint；受控 E4 已证明代码路径，但生产根仍需独立停写、备份和 contract。
- **变更内容**：先完整复制生产根并校验 hash；升级到 0015 后用 01 版代码创建原始 E0 v2；升级到 0017 并 `--prepare`；在 0017 创建生产 pre-contract v3；恢复到独立目录并重定位 3 个真实 Workspace/Home；pre-contract Host 验证 4 个真实 Conversation、Message、failed Run、checkpoint、`/experts` 和 `/profiles` 404，Playwright Workspace 页面通过；生成 acceptance/recovery 并执行 0018；创建 post-09 v3 并独立恢复。
- **影响模块**：agent-workbench 生产 SQLite、Agent Home、备份与恢复；仓库跟踪代码未改，测试数据未写入生产。
- **兼容性**：生产已进入不可逆 0018；恢复只能使用迁移前完整备份/E0 v2 或 post-09 备份。生产无用户 Expert/Artifact，因此 Expert 数据路径由受控 E4 覆盖；生产 Provider 元数据仍为 `context_window=1/max_output_tokens=0`，未跑生产真实模型短对话。
- **验证**：最终 revision=0018；3 Workspace、4 Conversation、1 Message、1 failed Run、0 Artifact、0 Expert、3 WRC；旧 `agent_profiles`/`legacy_profile_expert_map`/`profile_id` 列/旧 Home 删除；integrity ok、外键 0；pre-contract 与 post-09 独立恢复通过；生产根在 restore/Playwright 前后 hash 一致。
- **未验证项**：生产无 Expert/Artifact，生产真实模型短对话因 Provider 元数据异常跳过；Windows/macOS 未迁移。
- **关联链接**：[H2 Runbook](../../runbooks/h2-expert-migration.md)、[0017 迁移](../../../app/backend/migrations/versions/0017_h2_rewrite_history_ownership.py)、[0018 迁移](../../../app/backend/migrations/versions/0018_h2_contract_cleanup.py)

## 2026-12-10 — H2 受控真实 Provider E4 通过

- **类型**：验收 / 迁移 / 真实 Provider / 浏览器 / 数据恢复
- **状态或版本**：受控 0015 数据集 + 真实 Provider；0017 pre-contract E4 与 0018 contract 通过；生产真实数据根尚未迁移
- **背景与原因**：此前只有 tmp_path + Fake/受控 Provider 验收，不能证明真实模型调用、Artifact 落库、checkpoint/memory 与恢复副本。真实 E4 首先复现了 0017 阶段新 Artifact 未写旧 `profile_id` 的 P0，修复后才能通过。
- **变更内容**：生成含 default/Expert/Conversation/Run/Artifact/checkpoint 的 0015 数据集，创建原始 E0 v2；升级到 0017 并 `--prepare`；在 0017 pre-contract Host 上使用真实 Provider 分别执行 Workspace 与 Expert Run；生成 0017 pre-contract v3 快照，恢复到独立目录并重定位所有 Home；在副本完成历史、Artifact、Expert API、`/profiles` 404、Playwright 双入口和恢复副本真实短对话；生成 acceptance/recovery 证据并执行 0018，最后创建 post-09 v3 备份并独立恢复。
- **影响模块**：agent-workbench、迁移 Runbook、备份/恢复、前端 E2E；生产 `~/.syncore-ylx` 未读写，未提交测试数据或密钥。
- **兼容性**：验证对象是受控 0015 数据集，不是生产数据根；真实生产迁移仍需按 Runbook 执行 E0、pre-contract 快照、E4 与 contract。
- **验证**：Workspace Run 61.9s / 30883 tokens、Expert Run 13.2s / 31329 tokens、恢复副本短对话 5.6s 均成功；两枚真实 Artifact 下载 200；checkpoint 各增至 3；六项 E4 checks 全部 passed；0018 后旧表/旧列/旧映射/旧 Home 删除，Conversation=2、Message=6、Run=4、Artifact=4、Expert=1、WRC=1，外键 0；post-09 恢复通过。
- **未验证项**：真实生产数据根、真实用户历史数据量/权限、Windows/macOS 未迁移验证；真实模型输出质量不属于迁移验收。
- **关联链接**：[H2 Runbook](../../runbooks/h2-expert-migration.md)、[0017 迁移](../../../app/backend/migrations/versions/0017_h2_rewrite_history_ownership.py)、[0018 迁移](../../../app/backend/migrations/versions/0018_h2_contract_cleanup.py)

## 2026-12-10 — H2 E4 P0：迁移期 Artifact Profile 可空修复

- **类型**：修复 / 数据库迁移 / 持久化 / 回归测试 / 文档
- **状态或版本**：修复 0017 pre-contract schema；Alembic revision 不变，不修改 0001–0015，不提前应用 0018
- **背景与原因**：真实 E4 的普通 Workspace 与 Expert 两次 Run 都完成了模型调用和 `write_file` 审批，但新 Artifact 落库时触发 `NOT NULL constraint failed: artifacts.profile_id`。0016 仍保留旧 `profile_id`，0017 又未放宽该列，而当前 `ArtifactRecord`/`ArtifactRepository` 只写 `workspace_id`/`expert_owner_id`；因此任何 0017 pre-contract 阶段的新 Artifact 都必然失败，E4 无法通过。
- **变更内容**：
  - 0017 在历史所有权校验和 Run 身份重写后重建 `artifacts`：保留 `id/profile_id/run_id/name/relative_path/content_type/size/created_at/root_kind/content_hash/workspace_id/expert_owner_id` 与旧行 `profile_id` 值，仅将 `profile_id` 改为可空；`profile_id`、`run_id`、`workspace_id`、`expert_owner_id` 索引和四个外键全部保留。
  - `ArtifactRepository` 不改写旧列；0017 pre-contract 阶段的新 Artifact 只写归属列，查询结果为 `profile_id=NULL`，与 0018 删除旧列的出口一致。
  - 0017 降级到 0016 时，先用 Run 所属 Conversation 的 `profile_id` 回填 0017 新写入且为 NULL 的 Artifact；无法回填时失败关闭，否则重建表恢复 `profile_id NOT NULL` 和索引/外键。
  - 新增 Host 边界回归，覆盖 0017 表结构、旧值保留、当前 `ArtifactRepository` 的 Workspace/Expert 写入、`profile_id=NULL`，以及降级回填与新行重升级保留。
- **影响模块**：`app/backend/migrations/versions/0017_h2_rewrite_history_ownership.py`、`app/backend/tests/test_h2_ticket03_history_ownership.py`；0018 contract 与 Artifact 写路径行为不变；H2 overview、Runbook、changelog。
- **兼容性**：Alembic revision 仍为 0017，0018 仍负责删除 `profile_id`；HTTP/OpenAPI/TypeScript 与前端无变化。已经标记为 0017 且仍是旧 `NOT NULL` schema 的数据库不会因代码更新自动重建，必须从 0015/E0 备份重新迁移，或重新生成 0017 pre-contract 快照后再作为 contract 证据。
- **验证**：新增 3 项回归先在旧 0017 上稳定复现 `sqlite3.IntegrityError`，修复后通过；ticket02/03/09、Artifact、Store 相关 58 项通过。后端全量 404 项、contracts 26 项、Ruff check/format、0017→0016→0015 降级、0015→0017→0018 受控 contract、文档/链接、交付边界与内部架构（16 legacy / 0 NEW / 0 STALE）通过。
- **未验证项**：未重跑真实模型 E4，未操作真实用户数据根，未应用 0018；真实 pre-contract 恢复与浏览器验收仍需按新的 0017 schema 重做。
- **关联链接**：[0017 迁移](../../../app/backend/migrations/versions/0017_h2_rewrite_history_ownership.py)、[Host 边界回归](../../../app/backend/tests/test_h2_ticket03_history_ownership.py)、[H2 Runbook](../../runbooks/h2-expert-migration.md)

## 2026-12-09 — H2 code review 修复：pre-contract 验收、Run scope 与闸门收口

- **类型**：修复 / 迁移 / 运行身份 / API / 前端 / 测试 / 文档
- **状态或版本**：0017 pre-contract 启动模式与 0018 受控 contract 已实现；仅 tmp_path 临时数据根 + Fake/受控 Provider 验证，真实 Host/E4 未执行
- **背景与原因**：review 发现普通启动在空库自动跨 0018、E4 无法在 0017 执行、直接 Alembic head 可绕过证据、Run 只保存裸 runtime_id、0018 retention 只改列名、前端仍依赖 Bootstrap experts，以及若干重复 port/仓储职责/稳定错误码问题。
- **变更内容**：
  - 新增 Settings.h2_precontract_acceptance（环境变量 SYNCore_H2_PRECONTRACT_ACCEPTANCE）；仅 0017 恢复副本可启动 API/浏览器/历史读取，不应用 0018、不删旧 Home。普通启动（含空库）一律停在 0017 并要求显式 contract。
  - 新增 `h2_contract_apply.py --initialize-empty`：扫描除 alembic/SQLite 内部表外的全部业务表（含 retention、A2UI、approval、run_events、Provider 配置表），任一表有行即失败关闭；已是 0018 时也先验空，空库返回明确 no-op。空库夹具与 E2E 准备改走该入口；少数构造历史 schema 的测试只通过命名明确的 `apply_contract_upgrade_for_test` 跳过证据，该 helper 不进入生产或 CLI 路径。
  - run_migrations 默认目标改为 0017；env.py 在执行前拦截直接 alembic upgrade head，0018 upgrade() 在 DDL 前再次检查 contract_authorized。run_contract_migrations 在 DDL 前登记旧 Home manifest、成功后立即清理，清理失败保留 manifest 可重试。
  - 0017 给 runs 增加 scope_kind/scope_id 并从 Conversation 所有权回填；RuntimeIdentity、Run 创建/恢复、Artifact、Snapshot 使用显式 kind/id，不再按 WRC→Expert 查询顺序推断。0017 同时落 experts.source_workspace_id/working_root。
  - 0018 不再只在列名上改 retention：旧 Expert profile_id 值按 legacy_profile_expert_map 映射到新 expert_id，default 值保持不变；补值级回归。
  - 0018 兼容 review 前的旧 0017 开发库：缺少 runs.scope_kind/scope_id 或 experts.source_workspace_id/working_root 时先补列并回填，再做 contract 预检；补列失败/映射缺失仍失败关闭，并补兼容回归。旧 0017 不能直接跑 pre-contract E4，pre-contract 启动会以 `h2_precontract_schema_legacy` 拒绝。
  - Playwright pre-contract 改为从 0017 pre-contract 快照 `restore_backup` 到独立目录，复制/重定位 Agent Home 与 Workspace，改写副本 DB 的 WRC/Expert/mapping/Workspace 路径（含 experts.working_root）；验收前后断言生产数据根、Host DB、Workspace 与 Home 内容 hash 不变，并断言副本无生产路径残留。
  - 三个重复 ProviderBindings port 合并为 application/providers/ports.py；Expert provider 查询/解绑/修订递增移入 ExpertRepository；runtime_identity 过时 docstring 删除；U+FFFD 注释修复。
  - RuntimeHomeError/RuntimeDataMigrationError 增加稳定 code；contract CLI 对 ContractGateError、RuntimeDataMigrationError、LegacyHomeCleanupError、BackupError 等统一输出 {status, code, message}。
  - effective_expert 改为显式 frozen dataclass；revision 常量集中到 migration_revisions.py 并按有序列表比较；非迁移测试中的 Profile 变量/夹具命名清理。
  - 前端 client 新增 listExperts/getExpert/updateExpert，App 运行时调用 /experts 并使用结果，Bootstrap experts 仅作失败兜底；Playwright 断言浏览器实际请求 /experts。
- **延后项**：
  - M-1 RuntimeConfigPatch Data Clumps：跨 schema/route/use case/port/adapter/store/repository，属于接口重构；本轮仅完成稳定性修复，未在不改变行为前提下安全收敛，明确延后。
  - M-3 backup.py 拆分：1421 行涉及 manifest/schema/所有权/Home hash/恢复/基线多个关注点；拆分需要独立回归面与发布窗口，本轮继续以现有测试保护，明确延后而非声称已修。
  - M-2 Expert/Workspace 绑定回退校验重复：两处 validation 对 provider 清空、default_model 与 reasoning 的边界语义并不完全一致；抽取公共函数需要先统一行为并扩大回归面，本轮明确延后，不声称已修。
- **影响模块**：main/config/migrations_runner/contract_gate、0017/0018、runtime_identity/store/run/artifact、application provider/expert/workspace ports、repositories、contract CLI、前端 App/client/E2E、ADR-0030、H2 spec/Runbook、本 overview/history。
- **兼容性**：0018 仍不可降级；空库不再自动到 0018，空库夹具与 E2E 准备显式调用受控入口，构造历史 schema 的测试只使用命名 test-only helper；Run scope 列新增于未发布的 0017，不修改 0001–0015。
- **验证**：后端全量 pytest、ruff、前端 tsc/Vitest/build、Expert + 隔离 pre-contract Playwright、OpenAPI/TS 重新生成；新增空库/旧库停 0017、显式空库初始化、旧 0017 补列兼容、pre-contract 快照 restore_backup 独立副本 API/浏览器历史读取与生产 hash 隔离、直接 Alembic CLI head 拦截、清理重试、E4 副本隔离、scope 回填、retention 值映射、/experts 调用回归。真实 Host/E4、真实用户数据根和真实外部模型未验证。
- **关联链接**：[Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)、[验收测试](../../../app/backend/tests/test_h2_ticket09_acceptance.py)、[contract 测试](../../../app/backend/tests/test_h2_ticket09_contract.py)、[pre-contract E2E](../../../app/frontend/tests/e2e/precontract.spec.ts)。

## 2026-12-09 — H2-09 临时数据根 Host 边界验收与受控出口

- **类型**：数据库 contract 迁移 / 运行身份收敛 / 文件清理 / 备份恢复 / 验收 / 文档
- **状态或版本**：已实现 09 受控出口；Alembic head 升到 0018；显式 contract 命令通过证据闸门后删除旧 `agent_profiles`、`legacy_profile_expert_map`、Conversation/Artifact `profile_id`、WRC legacy 列与 WorkspaceRetention 旧 profile 字段；默认启动不应用 0018、不删除旧 Home
- **背景与原因**：08 之后代码和 API 已使用 Expert，但数据库、备份白名单与运行身份仍保留迁移期映射和旧表；Expert 直属 Snapshot 仍从 `legacy_profile_expert_map.source_workspace_id` 推导 Workspace，导致删除映射后无法解析。09 必须先完成 Host 边界验收，再把来源 Workspace/受管工作根落到稳定字段，最后删除旧结构与旧 Home。
- **变更内容**：
  - 新增 0018 contract 迁移：为 `experts` 增加 `source_workspace_id` 与 `working_root`，从旧映射回填并校验；以表重建删除 Conversation/Artifact 的 `profile_id`、WRC 的 `legacy_profile_id/legacy_agent_home`、WorkspaceRetention 的 `profile_id`，加入 Conversation/Artifact “恰好一个所有者”检查约束；最后删除旧表与映射。SQLite 父表重建期间关闭 FK，末尾执行 `foreign_key_check`；失败整批回滚，0018 降级明确不可逆。
  - 普通启动只升到 0017。检测到旧 Profile/映射/WRC legacy 数据时，启动在服务前失败并输出人工 contract 指引；不应用 0018、不复制运行数据、不删除旧 Home。后续 review 修正了当时“空库可直接初始化 0018”的豁免：空库与旧库一样停在 0017。
  - 新增显式 `scripts/h2_contract_apply.py`：`--prepare` 只执行 04 文件复制到 0017；`--apply` 在 DDL 前校验 E0 v3 manifest、E4 报告（P0/P1=0、引用同一 backup_id、六个验收项 passed）、恢复演练（同一 backup_id、0017、完整性与外键通过）及当前 Home hash，并把当前 Host DB 与 E0 备份的六张稳定旧表（agent_profiles/conversations/runs/messages/artifacts/legacy_profile_expert_map）按 schema、行数和内容摘要绑定；E0 后任何稳定表写入都会失败。全部通过才应用 0018。清理失败保留 manifest，再次 `--apply` 只重试清理。
  - 0018 成功后才安全删除登记旧 Home；路径仍只接受精确 canonical `agents/<id>`，整批预校验，缺失/尾斜杠/逃逸/symlink/删除失败均保留并报错。
  - 新建 Workspace 不再创建旧 default Profile 镜像，默认会话直接以 `workspace_id` 建立；同时修复 journal 目录并发创建时 `mkdir` 与 `exists` 之间的竞态，保持 symlink 失败关闭。
  - `RuntimeIdentity` 改用 `experts.source_workspace_id/working_root`；Artifact 下载在 Run 缺 runtime_id 时失败关闭；Workspace 删除守卫直接查 Expert 来源字段，不再依赖映射。
  - 旧 Home 清理只接受数据根内精确 canonical 的 `agents/<profile-id>`，整批预校验；缺失、尾斜杠、路径逃逸、symlink 或删除失败均保留并报错，manifest 支持后续重试。
  - 备份必需表白名单移除 `legacy_profile_expert_map`，所有权摘要改为 Expert 来源 Workspace 分组；新增 post-09 备份/临时恢复回归。
  - Expert 更新 revision 语义固定为：prompt/provider/model/thinking/reasoning_level 变化递增，名称等展示字段不递增。
  - `scripts/migrate_legacy_workbench.py` 改为只读检查与备份恢复指引，不再写入已删除旧表。
- **影响模块**：`app/backend/src/main.py`、store/workspaces/conversations/runtime identity/repositories、`legacy_contract.py`、0018 迁移、备份与后端测试；H2 spec、Runbook、glossary、changelog、工作台 overview/history 与 ADR-0030 状态。
- **兼容性**：破坏性出口。旧库升级后 `/profiles`、旧表、旧列和旧 `agents/<profile-id>` 不再存在；降级不可恢复，只能使用迁移前备份恢复到新目录。Expert CRUD、WorkspaceExpert、RunComposition 等 H2 功能未在本票实现。
- **验证**：新增 09 contract/验收回归，覆盖默认启动不越 0017、CLI `--prepare` 直接调用、缺备份/缺验收/P0 报告/无效 manifest 在 DDL 前失败、E0 后新增 Message/删除映射导致当前库绑定失败、有效证据才升级并清理、cleanup pending 无闸门不重试、0018 缺映射/活动 Run 回滚及表重建后注入 DDL 失败整批回滚；旧库升级、历史消息/Run/Artifact、备份恢复与旧 Home 安全均在 tmp_path 临时数据根验证，未操作真实 `~/.syncore-ylx`。后端全量、Ruff、前端 tsc/Vitest/build、Playwright、OpenAPI/TS、文档/链接、交付边界与内部架构检查见提交记录。
- **未验证项**：真实用户数据根上的停写迁移/恢复演练与真实外部模型未执行；所谓 09 验收是 tmp_path 临时数据根上的 Host 边界测试，使用 Fake/受控 Provider，不代表真实模型质量，也不构成真实 E4 报告。
- **关联链接**：[0018 迁移](../../../app/backend/migrations/versions/0018_h2_contract_cleanup.py)、[旧 Home 清理](../../../app/backend/src/legacy_contract.py)、[09 验收测试](../../../app/backend/tests/test_h2_ticket09_acceptance.py)、[contract 测试](../../../app/backend/tests/test_h2_ticket09_contract.py)、[H2 Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-08 Profile 到 Expert 命名收敛

- **类型**：宽重构 / 命名 / 测试 / 文档
- **状态或版本**：已实现专家定义相关代码、端口、视图、仓储入口和测试夹具的 Expert/Runtime 命名收敛；Alembic head 仍为 0017，不新增迁移，不改数据库表/列、HTTP/OpenAPI/TS 契约、旧 Home 或旧映射
- **背景与原因**：07 已完成 Expert API/DTO 硬切，但 application 层仍保留旧 Profile 用例与视图，运行端口继续使用 RuntimeProfileView/effective_profile/locked_profiles，Store 和 ORM 也暴露 AgentProfileRecord 业务类型；代码搜索无法区分“当前专家定义”与“只供迁移的旧表”，容易在 09 前重新扩散旧命名。
- **变更内容**：
  - 删除 application/profiles 与 profile_view.py；application/runs/profile.py 改为 expert.py，ProfileView 移除，RuntimeProfileView→RuntimeExpertView、effective_profile→effective_expert、ProfileLocks→RuntimeLocks、locked_profiles→locked_runtimes；Conversation/Provider 的 Profile 端口与运行方法改为 Expert/Runtime 语义。
  - AgentProfileRecord 冻结为 LegacyProfileRecord；Workspace、Conversation、Artifact 的旧关系/旧列在 ORM 显式命名 legacy_*，数据库列仍为 agent_profiles.profile_id 等原名；Store 旧入口改为 legacy_default_profile_for_workspace/get_legacy_profile/list_legacy_profiles/update_legacy_profile，并标注只供迁移校验与 09 清理。
  - 组合根删除旧 ProfileStoreAdapter/ProfileRuntimeAdapter/profile_view 映射；Runtime/Fake/Octop 适配器、Provider 引用、评估夹具与后端测试的 profile 参数统一为 expert/runtime；评估输入字段 agent_profile 改为 runtime_config。
  - scripts/migrate_legacy_workbench.py 保持只支持 0001_initial 的现有行为，显式标注为冻结遗留导入器，09 再决定删除或重写；旧 /profiles 404 守卫改名为 removed_legacy_profile_api，路径字符串作为历史契约保留。
  - 前端在 07 后已无业务 Profile 类型，只保留历史 /profiles 断言；overview、glossary、ADR-0030 当前落点、H2 Runbook、架构/README/roadmap 与契约历史同步命名和残留说明。
- **影响模块**：app/backend/src/application、composition、persistence、runtime/octop、store/workspaces/conversations/providers、runtime_request、evaluations；app/backend/tests；scripts/migrate_legacy_workbench.py；docs 与模块 overview/history。
- **兼容性**：HTTP、OpenAPI、SSE 与生成 TypeScript 无业务差异；旧 agent_profiles、profile_id、legacy_profile_expert_map、Old Home 与旧 ID 映射全部保留到 09；旧错误码 profile_not_found/profile_busy 与错误响应字段不变。09 仍需删除旧表、旧 Home、旧映射并完成真实验收。
- **验证**：后端全量 373 项；Ruff check/format；contracts 26 项；前端 tsc -b、124 项 Vitest、Vite build；Playwright 27 passed / 1 skipped；OpenAPI 与 TypeScript 重新生成无差异；架构边界与内部架构 16 legacy / 0 new / 0 stale；文档链接检查通过。
- **未验证项**：当前环境 pnpm install 因 store 操作锁 EROFS 失败，前端验证复用根 worktree 已安装依赖而未重新安装；未在真实用户数据根执行 09 删除/恢复演练。
- **关联链接**：[Expert 运行模块](../../../app/backend/src/application/runs/expert.py)、[冻结 ORM](../../../app/backend/src/db_models.py)、[Store](../../../app/backend/src/store.py)、[历史所有权回归](../../../app/backend/tests/test_h2_ticket03_history_ownership.py)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-07 Expert API 硬切并移除 /profiles

- **类型**：API / DTO / 前端 / 契约 / 所有权读模型 / 测试 / 文档
- **状态或版本**：已实现 /api/workbench/experts 迁移所需列表/读取/更新；删除 /api/workbench/profiles 及注册；Alembic head 仍为 0017，不新增迁移，旧表/旧 Home/旧映射保留到 09
- **背景与原因**：05 之后普通 Workspace 已走 WRC 写路径，但 Bootstrap、Snapshot、Conversation 与 Artifact 仍通过旧 Profile 投影表达所有者，Expert 没有新的读写 API；前端也仍保留旧 Profile 类型与快照字段。历史 Expert 直属会话若继续依赖旧投影，会在 /profiles 删除后失去入口。
- **变更内容**：
  - 新增 ExpertDTO/ExpertUpdate、application/experts 用例/端口、ExpertRepository 与 GET /experts、GET/PATCH /experts/{id}；default WRC 不进入列表，更新保持活动 Run 冲突（expert_busy）。
  - 删除 api/routes/profiles.py 与路由注册；对所有 HTTP 方法统一返回 404，OpenAPI 与生成 TypeScript 不再包含 /profiles 或 ProfileDTO。
  - Bootstrap 返回 experts；Snapshot 用 owner（kind/workspace_id/expert_owner_id/运行配置字段）替代单数 profile；Conversation/Artifact DTO 删除 profile_id，改为真实 workspace_id 与 expert_owner_id。Expert 直属会话在统一 Conversation 列表中保留。
  - 读模型与安全语义改走新所有权：Conversation 列表按 owner 查询；Workspace/Expert 活动 Run 冲突分别按 conversations.workspace_id / expert_owner_id；Provider 引用、活动 Run 与 revision 失效改查 Expert/WRC；Workspace 归档/删除按 conversations.workspace_id 清理，运行 Home 删除限定应用数据根内受控目录。
  - 前端类型、client、conversation store、App/Sidebar、Vitest 与 E2E 夹具同批切换；侧栏在当前工作区范围下仍展示 Expert 直属会话，按工作区分组时单独成“专家 · 名称”只读组。
  - 后续安全修正：运行 Home 删除守卫只接受 data_root/agents/<id>、data_root/workspaces/<workspace-id>/runtime、data_root/experts/<expert-id> 三类精确 canonical 路径，拒绝数据根、中间目录、尾斜杠、symlink 与路径逃逸。
- **影响模块**：app/backend/src/api、schemas.py、store.py、workspaces.py、providers.py、persistence/repositories、application/experts、application/workbench、composition；app/frontend/src 与 tests/e2e；OpenAPI/TS 生成物；工作台 overview/history、契约 history、changelog 与 H2 Runbook。
- **兼容性**：这是破坏性硬切，不保留 /profiles 别名或旧 DTO 字段；旧调用方必须改用 /experts 或 Workspace runtime-config。旧 agent_profiles、旧 Home 与旧映射不删除。迁移期若 Workspace 仍是用户 Expert 的来源归属，永久删除返回 workspace_has_experts，避免直属会话失去运行目录；该限制随 09 的 Expert 归属收敛移除。
- **验证**：新增 7 项 Host application boundary 回归与 9 项运行 Home 安全边界回归；后端全量 373 项、Ruff check/format、OpenAPI 快照与 TS 生成一致性；前端 tsc -b、124 项 Vitest、生产构建；Playwright 全量 28 项中 27 项通过、1 项既有跳过，新增 Expert 直属会话可见且浏览器无 /profiles 请求的用例。
- **未验证项**：真实用户数据根上的 Expert 直属 Conversation 浏览器流程、Workspace 含 Expert 来源时的永久删除迁移、09 的旧结构删除。
- **关联链接**：[07 专项测试](../../../app/backend/tests/test_h2_ticket07_expert_api.py)、[Expert 路由](../../../app/backend/src/api/routes/experts.py)、[Bootstrap DTO](../../../app/backend/src/schemas.py)、[侧栏](../../../app/frontend/src/app/Sidebar.tsx)、[运行 Home 安全测试](../../../app/backend/tests/test_h2_ticket07_workspace_home_safety.py)、[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-05 普通 Workspace runtime-config 读写切片

- **类型**：API / 持久化写路径 / Provider 引用 / 前端设置 / 契约 / 测试 / 文档
- **状态或版本**：已实现普通 Workspace runtime-config GET/PATCH 与设置入口；Alembic head 仍为 0017；`/profiles` 路由和 DTO 保留到 07，但 default 不再属于专家列表且不能经 Profile 更新
- **背景与原因**：0016 已建立 `workspace_runtime_configs`，但普通 Workspace 的 default 配置仍由旧 Profile 写路径和过渡镜像维护；启动时 `ensure_workspace_runtime_config` 还会把旧 Profile 字段反向同步回 WRC，导致新写入口即使接上也容易被旧数据覆盖。设置页只有 Provider/外观，没有普通 Workspace 的提示词、模型与推理入口；Provider 删除也只保护活动 Run，可能静默解除 WRC 当前绑定。
- **变更内容**：
  - 新增 `GET/PATCH /api/workbench/workspaces/{workspace_id}/runtime-config` 与独立 `WorkspaceRuntimeConfigDTO`/`WorkspaceRuntimeConfigUpdate`。GET 返回提示词、Provider/模型、thinking、reasoning、`runtime_revision` 和时间；PATCH 支持这些允许字段及可选 `expected_revision`，revision 只在 material change 时递增，陈旧 revision 返回 `runtime_config_conflict`。
  - 写路径切换：WRC 成为普通 Workspace 唯一可编辑事实源；`ensure_workspace_runtime_config` 只补缺失行，不再用旧 Profile 覆盖已有配置；`store.update_profile` 不再镜像 WRC。default Profile 的 `/profiles/{id}` PATCH 返回 `profile_managed_by_workspace`，`GET /profiles` 过滤 default，Expert 列表不再混入运行配置。
  - 冲突语义：活动 Run 阻止 material change 并返回 `runtime_config_busy`，相同值的重复 PATCH 幂等且不增 revision；归档 Workspace 的 GET/PATCH 均返回 `workspace_archived`；新 Run 仍通过运行身份解析读取 WRC，历史 Run 的 ExecutionSnapshot 字段不因后续配置更新而变化。
  - Provider 引用：`WorkspaceRepository.profiles_for_provider` 同时覆盖 Profile 与 WRC 的 `runtime_id`，Provider 删除在活动 Run 之外新增 Profile/WRC 当前绑定保护，返回 `provider_in_use`；会话级覆盖仍可按旧语义解绑，历史 Run 快照保留。
  - 前端：全屏设置新增“工作区运行配置”页和侧栏入口，编辑提示词、Provider、模型、思考模式与 Reasoning；App/Sidebar 的模型回退从 default Profile 改为当前 WRC，客户端新增 runtime-config 方法并移除 `updateProfile` 调用路径。同步 OpenAPI 与生成的 TypeScript。
- **影响模块**：`app/backend/src/api/routes/workspaces.py`、`schemas.py`、`store.py`、`persistence/repositories/workspace.py`、`persistence/runtime_identity.py`、`application/workspaces`、`application/profiles`、`composition`、`providers.py`；`app/frontend/src` 的 App、Sidebar、SettingsPage、WorkspaceRuntimeSettings、api client/types、styles；OpenAPI/TS 生成物；后端 05 专项与受影响回归、前端 Vitest 与 Playwright；工作台 overview/history。
- **兼容性**：`/profiles` 路由仍存在以服务 07 前非 default 迁移投影，但普通 Workspace 不再能经其修改配置；Bootstrap 的 `snapshot.profile` 仍使用旧 Profile 所有者投影（07 再切），模型回退由前端改用 WRC。旧 `agent_profiles`、旧 Agent Home、旧映射不删除；06 的备份白名单与备份 helper 仍待切换。
- **验证**：新增 8 项 Host application boundary 回归，覆盖 GET/PATCH 与 revision、幂等重复、新 Run 使用 WRC、历史 Run 快照不变、活动 Run material change、归档冲突、未知 Workspace fail-closed、default 不出现在专家列表且不可经 Profile 更新、Provider 引用 WRC 时删除被拒、旧 Profile 不反向覆盖 WRC。05 分支后端全量 354 项；合并 06 后集成分支全量 357 项；05 专项在 `deepseek-chat` 与 `deepseek-v4.1-flash` 两种默认模型下均通过；Ruff check/format 通过；前端 `tsc -b`、122 项 Vitest、生产构建通过；Playwright 全量 26 项通过、1 项跳过，新增设置页 runtime-config 保存用例。
- **未验证项**：未实现 07 的 Expert API/前端 DTO 硬切；06 的备份白名单、恢复 helper 与旧备份兼容未切换；未在真实用户数据根和真实模型上执行浏览器验收。
- **关联链接**：[05 专项测试](../../../app/backend/tests/test_h2_ticket05_runtime_config.py)、[Workspace 路由](../../../app/backend/src/api/routes/workspaces.py)、[WRC 持久化](../../../app/backend/src/persistence/repositories/workspace.py)、[运行配置设置页](../../../app/frontend/src/app/WorkspaceRuntimeSettings.tsx)、[OpenAPI 快照](../../../packages/contracts/openapi/workbench-openapi.json)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-06 迁移后备份白名单与恢复链路

- **类型**：数据迁移 / 备份恢复 / 测试 / 文档
- **状态或版本**：已实现 06 备份白名单切换；Alembic head 仍为 0017，不新增数据库迁移；旧表、旧 Home 和旧映射继续保留到 09
- **背景与原因**：01 的 manifest v2 仍要求 `agent_profiles` 并用旧 Profile/旧 Home 解释 runtime_id；02/03/04 已把运行身份切到 WRC/Expert，继续用旧白名单会让迁移后的备份把历史 Run/Artifact 所有者校验错，并可能漏掉 `experts`、WRC、映射与 `artifacts`。同时 manifest 版本若不区分迁移前后，旧 v2 备份会以缺表形式含糊失败。
- **变更内容**：
  - `REQUIRED_TABLES` 切到 `workspaces`、`workspace_runtime_configs`、`experts`、`legacy_profile_expert_map`、`conversations`、`runs`、`messages`、`a2ui_messages`、`artifacts`、`approvals`、`run_events`；不再要求或查询 `agent_profiles`。
  - manifest 升到 v3，新增 `schema_phase=h2-post-migration`；基线格式升到 2。v2 以 `legacy_backup_incompatible` 明确拒绝，不静默降级读取。
  - 所有权摘要改为 WorkspaceRuntimeConfig/Expert/映射/Conversation/Run/Artifact 的新表分组；每个 Run 的 `runtime_id_mapping` 记录 `runtime_kind`、`runtime_owner_id` 与会话所有权，不再记录 `profile_id`。
  - 运行 Home 哈希改从 WRC `runtime_home` 与 Expert `agent_home` 读取；恢复后重新校验 runtime_id/所有权映射，确保历史消息、Run、Artifact 与所有者可读且未变化。
  - 备份测试夹具改为直接建立 WRC/新所有权历史，旧 Profile Home 故意不创建，防止实现回退到旧路径；新增 Workspace/Expert 双所有权、v2 拒绝、缺新表与外键/hash 失败关闭用例。
  - 数据库与 H2 Runbook 记录 v3 必需表、v2 版本边界、迁移后 checkpoint 参数和新覆盖限制；备份仍不包含 memory、Artifact 文件或运行 Home 文件本体。
- **影响模块**：`app/backend/src/backup.py`、`app/backend/tests/test_backup.py`、`scripts/h2_migration_baseline.py`、数据库/H2 Runbook、工作台 overview/history、项目 changelog；无 HTTP/OpenAPI/TS、前端、数据库 schema、runtime-config API 或旧表删除。
- **兼容性**：迁移后新备份只产生 v3；v2 迁移前备份必须由 01/04 版本代码复核和恢复。E0 基线需在升级到 06 前完成；06 起不能对迁移前旧 schema 新建基线。备份/恢复边界仍仅 Host DB 与显式 checkpoint DB。
- **验证**：`test_backup.py` 18 项通过，覆盖 manifest v3、新表必需计数、WRC/Expert runtime_id 映射、Workspace/Expert 双所有权恢复、显式 checkpoint 复制、v2 拒绝、缺新表、外键违规、运行 Home hash 篡改、活动 Run 与恢复后所有者一致性；后端全量 349 项、Ruff、文档检查、交付边界与内部架构检查通过。
- **未验证项**：未在真实用户数据根执行迁移后停写备份/恢复演练；未包含 memory/Artifact 文件本体；05 的 WRC runtime-config API 已另行完成，Expert API（07）、命名收敛（08）与旧结构删除（09）仍未切换。
- **关联链接**：[备份实现](../../../app/backend/src/backup.py)、[备份测试](../../../app/backend/tests/test_backup.py)、[数据库 Runbook](../../runbooks/database-migrations.md)、[H2 Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-04 复制运行数据并验证新 Home 恢复

- **类型**：数据迁移 / 文件系统 / memory namespace / 测试 / 文档
- **状态或版本**：已实现 04 受控运行数据迁移；Alembic head 仍为 0017，文件复制由 Host 启动时的 `migrate_runtime_data` 执行；旧 `agents/<profile-id>`、旧 memory/checkpoint 和旧映射全部保留到 09
- **背景与原因**：0017 已把 Expert Run 指向新 `experts/<expert-id>`，但新 Home 没有文件；default 的 WRC 仍指向旧 `agents/<profile-id>`。只复制 `memory.sqlite` 会保留旧 `syncore_<sha24>` 表前缀，新 Expert runtime 看不到旧记忆；只改 DB 指针又会让历史 Artifact 下载 404。因此 04 必须在停写前提下复制文件、做表级 namespace 映射并校验可解析性。
- **变更内容**：
  - 新增受控 `migrate_runtime_data`，在 `run_migrations`、`ensure_bootstrap` 之后、Host 开始服务之前执行；为每个 Expert 创建 `experts/<expert-id>`，为每个 Workspace 创建 `workspaces/<workspace-id>/runtime`，目录 `0700`。目标、staging、journal 的祖先逐级基于数据根校验，创建后再次 resolve；任何节点发现 symlink 即失败。启动后新建 Workspace 的 journal 注册使用进程锁/文件锁与原子写，注册失败会回收已提交的 Workspace/Profile/WRC 记录。
  - 复制白名单：顶部 `AGENTS.md/BOOTSTRAP.md/MEMORY.md/USER.md/PROACTIVE.md`、`.octop/*.sqlite`、`.octop/agents/**`、`.octop/sessions/**` 与 Host 登记为 `agent_home` 的 Artifact 文件；明确排除 `.octop/_builtin_skills`、SQLite WAL/SHM 与未登记目录。
  - memory 使用 SQLite backup 复制后做表级映射：default 保留原 runtime_id/namespace；Expert 将旧 `syncore_<sha24(profile-id)>` 的普通表、FTS 影子表、索引和 trigger 映射到 `syncore_<sha24(expert-id)>`，保留 FTS 索引字节并通过 integrity-check。
  - checkpoint 校验 thread 关联与所属作用域，回填 metadata 的 `agent_id`/`lc_agent_name` 为新 Expert ID，并验证非 metadata 内容不变。
  - 复制在 `.h2-runtime-migration/staging/` 完成，记录源与目标的 size/SHA-256、数据库行摘要、checkpoint 与 namespace 证据到 `.h2-runtime-migration/journal.json`；全部目标校验通过后才更新 WRC/Expert Home。失败不覆盖旧 Home，也不让 WRC 提前指向未完成目标；目标无 journal 时必须与源复制结果逐文件一致才可接管。重复启动校验不可变文件 hash、数据库 integrity/namespace/checkpoint 证据并跳过已复制目标。
  - 新 Workspace 的 WRC 直接创建受控 `workspaces/<id>/runtime`；直接构造 Store 且未显式声明数据根的测试/兼容路径仍沿用旧 Home。
- **影响模块**：`app/backend/src/runtime_data_migration.py`、`runtime_sqlite_migration.py`、`runtime_homes.py`、`runtime_identity.py`、`store.py`、`workspaces.py`、`main.py`、04 专项与 G3c 夹具、工作台 overview/history、项目 changelog 与 H2 Runbook；无 HTTP/OpenAPI/TS、前端、备份白名单或旧 API 变化。
- **兼容性**：default 的 runtime_id 与 namespace 不变；Expert 使用新 runtime_id 与对应新 namespace。旧 Home、旧表、旧映射和旧 checkpoint/memory 不删除、不被新运行路径读取；09 才做删除。目标目录已存在但无 journal 时不再登记为 pre-existing：只有与源复制结果完全一致才接管，否则失败；有历史 Run 时旧 Home、memory.sqlite 或可解析 checkpoint 缺失同样失败。真实用户数据根尚未执行。
- **验证**：新增 22 项 Host application boundary/文件系统回归，覆盖 default 与单/多 Expert、多 Workspace、白名单复制、Artifact 下载、旧 Home 原样保留、表级 namespace/FTS/trigger 映射、checkpoint metadata 回填与 LangGraph SqliteSaver 真实解析、跨 scope 隔离、空/部分目标无 journal、复制中/复制后目标损坏、旧 Home 缺失、必要 memory/checkpoint 缺失、checkpoint_ns 旧值、memory 无 checkpoint 加独立 checkpoint 库、workspaces/journal 父级 symlink、目标内 symlink、journal 并发注册与新建 Workspace 失败补偿、重复启动幂等（含新 Home 已被运行写入后）与 fresh Workspace 真实 checkpoint；后端全量 346 项通过；Ruff、交付边界与内部架构检查见提交记录。
- **未验证项**：未在真实用户数据根执行停写迁移；未用真实 Octop 模型继续历史会话（用真实 SqliteSaver 解析 + fake runtime 续跑证明文件可读）；未切换 Workspace runtime-config API（05）、备份白名单（06）、Expert API（07）、命名收敛（08）或删除旧结构（09）。
- **关联链接**：[04 专项测试](../../../app/backend/tests/test_h2_ticket04_runtime_data.py)、[运行数据迁移](../../../app/backend/src/runtime_data_migration.py)、[SQLite namespace 映射](../../../app/backend/src/runtime_sqlite_migration.py)、[Runtime Home 路径](../../../app/backend/src/runtime_homes.py)、[H2 Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-03 历史所有权与 Run 运行身份重写

- **类型**：数据迁移 / Schema 所有权 / 运行身份 / 测试 / 文档
- **状态或版本**：已实现 0017 数据门禁与 Run 身份重写；旧表、旧列、旧 API、旧 Home 和旧映射保留，未开始 04 文件复制、05 WRC 写路径切换或 07 API 硬切
- **背景与原因**：0016 只扩展了 WRC、Expert 和所有权影子列，恢复与 Artifact 仍按旧 Profile ID 找 Home。若只改数据库行而不改 Store/Repository 解析，历史 default Run 会绕过 WRC；用户 Expert Run 改到新 ID 后又无法解析，历史消息、Run 状态和 Artifact 会在升级后失效。
- **变更内容**：
  - 新增 0017 迁移：校验 Conversation/Artifact 恰好一个有效所有者、Expert 映射一致、Artifact 继承 Run 会话所有者、default Run runtime_id 与 WRC 一致，并拒绝活动 Run 或外键违规；整批失败回滚。用户 Expert Run 的 `runtime_id` 改写为 `experts.id`，default Run 的非空 `runtime_id` 保持不变；仅对缺失快照的历史合成行按 WRC 受控回填。
  - Conversation/Artifact 的 `workspace_id`、`expert_owner_id` 从影子属性改为真实 ORM 列；旧 `ownership_*` 名称保留为只读兼容属性。新会话/Artifact 写入按会话所有权，Artifact 的旧 `profile_id` 仅作 07 前 DTO 与迁移校验。
  - 新增 persistence 层 `RuntimeIdentity` 解析器：default runtime_id 从 `workspace_runtime_configs` 取配置和 Home，用户 Expert 从 `experts` 取配置和 Home；ExecutionLoop、Run 准入、取消、Context usage 与 Artifact 下载统一走该解析器，不再用 `get_profile(run.runtime_id)` 作为运行事实源。
  - 过渡镜像：仍在工作的旧 Profile 写路径会把 default Profile 的新建/更新/解绑同步到 WRC，05 切换 WRC 写路径后删除；Conversation/Artifact DTO 仍投影旧 Profile，07 再移除。
- **影响模块**：`app/backend/src/db_models.py`、`persistence/runtime_identity.py`、`store.py`、`application/runs`、`artifacts.py`、`workspaces.py`、0017 迁移、后端测试、工作台 overview 与 H2 Runbook；无 HTTP/OpenAPI/TS、前端或旧 Agent Home 文件变化。
- **兼容性**：`/api/workbench/profiles`、Bootstrap、Conversation/Artifact DTO 和旧 Home 继续可用；历史 default Run 的 runtime_id 不变，用户 Expert Run 改为新 Expert ID。旧 Profile 只服务 07 前投影，内部 Run/Artifact 已使用新所有权。04 前新 Expert Home 仍为空，历史文件真实可读需 04 复制；06 仍需把备份 runtime 映射从旧 Profile 更新到 WRC/Expert。
- **验证**：新增 4 项 Host application boundary 迁移/身份测试，覆盖 default 从 WRC 取 Home、单/多 Workspace 与 Expert、历史消息/Run/Artifact、新 Expert Run 真实完成、缺失映射/所有权/活动 Run 回滚、0017 降级重升级；后端全量 324 项、Ruff check/format、交付边界与内部架构（16 legacy / 0 NEW / 0 STALE）通过。
- **未验证项**：未复制 checkpoint/memory/Artifact 文件（04）；未切 WRC runtime-config API（05）；未做备份白名单与基线 runtime 映射切换（06）；未切 Expert API/前端 DTO（07/08）；真实用户数据根与真实 Octop 恢复未执行。
- **关联链接**：[0017 迁移](../../../app/backend/migrations/versions/0017_h2_rewrite_history_ownership.py)、[运行身份解析](../../../app/backend/src/persistence/runtime_identity.py)、[Store](../../../app/backend/src/store.py)、[03 专项测试](../../../app/backend/tests/test_h2_ticket03_history_ownership.py)、[H2 Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-02 Expand Expert 与 WorkspaceRuntimeConfig 结构

- **类型**：数据迁移 / Schema / 持久化 / 测试 / 文档
- **状态或版本**：已实现 0016 expand；旧表、旧列、旧 API、旧目录和运行解析保持不变，未开始 03/04/05 的写路径切换
- **背景与原因**：H2 需要先把用户 Expert、Workspace 默认执行配置和历史所有权从单一 AgentProfile 中拆出，才能继续重写 Run 身份和复制运行数据；如果直接 rename 或在同一批删除旧结构，会让旧 Conversation/Artifact 和历史恢复失去回退依据。
- **变更内容**：
  - 新增 0016 迁移、`ExpertRecord`、`WorkspaceRuntimeConfigRecord`、`LegacyProfileExpertMapRecord`，以及 Conversation/Artifact 的 `workspace_id`、`expert_owner_id` 增量列。
  - 每个 default Profile 生成一条 WorkspaceRuntimeConfig，保留原 `runtime_id`、`runtime_revision`、模型/提示词和旧 Home；每个 kind=expert Profile 分配新不透明 ID，写入 `experts` 与一一映射，目标 Home 设为 `experts/<expert-id>` 但不创建或移动文件。
  - 历史 Conversation/Artifact 按旧 Profile kind 回填 Workspace 或新 Expert 所有权；旧 `profile_id`、旧表、旧 Agent Home 全部保留。新列通过 `ownership_*` 影子属性映射，旧 `ConversationRecord.workspace_id` 仍从 `profile.workspace_id` 派生，Bootstrap、Conversation DTO、`store.create_run` 和旧 API 不读取影子列；旧写路径继续可用并填充影子数据。
  - 迁移内显式开启 SQLite 事务，建表、回填与映射同批提交；未知 kind、缺失映射或所有权不一致时整批回滚，不留下半套结构。
- **影响模块**：`app/backend/src/db_models.py`、`app/backend/migrations/versions/0016_h2_expert_runtime_expand.py`、`persistence/repositories`、backend tests、工作台 overview 与迁移 Runbook；无 HTTP/OpenAPI/TS、前端、Agent Home 文件或旧 API 行为变化。
- **兼容性**：纯 expand，新表和新列可空/有唯一约束，旧 `agent_profiles`、`/api/workbench/profiles`、Bootstrap 和 Conversation 读写继续工作；0016 将 Alembic head 前推到 `0016_h2_expert_runtime_expand`。迁移后启动仍可能走旧 default Profile 写路径，这是本票刻意保留的边界，不在本票切换事实源。
- **验证**：新增 5 项回归，覆盖 default 迁移与旧 Home 追溯、多 Workspace/多用户 Expert 新 ID 与幂等、缺失映射整批回滚、expert Conversation 经旧 Bootstrap 过滤/Conversation DTO/`create_run` 快照仍归属原 Workspace、旧写路径影子列；后端全量 320 项通过；Ruff check/format 通过；0016 降级到 0015 后重新升级通过。
- **未验证项**：未切换 Expert API、Profile 写路径、Run `runtime_id` 或 checkpoint/memory 文件；未创建 `experts/<expert-id>` 目录；真实用户数据根迁移与备份恢复演练仍属于后续票。
- **关联链接**：[0016 迁移](../../../app/backend/migrations/versions/0016_h2_expert_runtime_expand.py)、[Schema 模型](../../../app/backend/src/db_models.py)、[迁移测试](../../../app/backend/tests/test_h2_ticket02_expand.py)、[H2 Runbook](../../runbooks/h2-expert-migration.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2-01 迁移前基线、备份与恢复闸门

- **类型**：数据迁移 / 备份恢复 / 运维入口 / 测试 / 文档
- **状态或版本**：已实现；只建立 E0 基线与恢复验证，未改运行行为、HTTP 契约、数据库 schema 或前端
- **背景与原因**：H2 会重写 Expert 身份、Conversation/Artifact 所有权和 Run runtime_id；如果迁移前没有 schema、行数、关系、映射和 Agent Home hash 的冻结证据，也没有可复核的备份恢复，失败时无法判断历史数据是否完整。
- **变更内容**：
  - `backup.py` manifest 升级为 v2，新增独立 `migration-baseline.json`，记录 schema revision、全部/必需表计数、Workspace/Profile kind/Conversation/Run/Artifact/消息/A2UI 关系、runtime_id 映射、Agent Home 文件数/大小/SHA-256（排除可重建的 `.octop/_builtin_skills`）和 checkpoint 覆盖边界。
  - `verify_backup` 用备份内数据库交叉校验 manifest 的 schema、表清单、必需表计数、所有权摘要和 runtime_id 映射；篡改后重新签名仍以 `baseline_mismatch` 失败。`restore_backup` 额外读取历史消息/Run/Artifact/A2UI 并确认表计数不变。
  - 新增 `create_migration_baseline` / `verify_migration_baseline` 与 `scripts/h2_migration_baseline.py`。活动 Run、缺必需表、悬空关系、runtime_id 未映射、Agent Home 缺失/变化、恢复失败均失败关闭；原 Host DB 不写回。
  - 新增 H2 迁移 Runbook，写明停写、活动 Run 处理、失败停止、人工只恢复到新目录和不可自动回滚；同步数据库 Runbook 与工作台手册。
- **影响模块**：`app/backend/src/backup.py`、`app/backend/tests/test_backup.py`、`scripts/h2_migration_baseline.py`、`docs/runbooks`、工作台文档；无 HTTP/OpenAPI、SSE、数据库 schema、前端或运行目录变化。
- **兼容性**：备份目录格式从 v1 升级为 v2，旧 v1 备份不再被当前 `verify_backup` 接受；普通备份现在也会生成基线报告并计算 Agent Home hash，但不复制 Agent Home、memory 或 Artifact 文件。源数据库只读，恢复只写新临时目录。
- **验证**：新增 4 项 H2 基线回归，覆盖报告字段与临时恢复、缺表、缺 runtime_id 映射、Agent Home hash 变化、伪造 manifest、缺 Home 和活动 Run；`test_backup.py` 全量通过；Ruff check/format 通过。
- **未验证项**：真实用户数据根的 E0 停写演练、真实 Octop checkpoint/memory 恢复、Agent Home 大目录性能和真实迁移后备份白名单切换尚未执行；memory/Artifact 文件本身不在备份范围。
- **关联链接**：[H2 基线 Runbook](../../runbooks/h2-expert-migration.md)、[备份实现](../../../app/backend/src/backup.py)、[基线测试](../../../app/backend/tests/test_backup.py)、[操作脚本](../../../scripts/h2_migration_baseline.py)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2 Expert 命名与身份迁移决策

- **类型**：架构决策 / 数据迁移 / 契约 / 文档
- **状态或版本**：ADR-0030 accepted；H2 尚未实施，当前代码仍使用 `AgentProfileRecord`、`agent_profiles`、`/api/workbench/profiles` 与 `agents/<profile-id>`
- **背景与原因**：H2 spec 原先写“迁移期沿用 agent_profiles”，但没有回答表名、Expert ID、API、目录与旧运行数据何时淘汰；继续模糊会把双作用域迁移和命名收敛叠成长期双事实源。
- **变更内容**：新增 ADR-0030，确定 H2 内把用户 Expert 收敛到 `ExpertRecord`、`experts`、`/api/workbench/experts` 与 `experts/<expert-id>`；default Profile 迁入 `workspace_runtime_configs` 并提供 Workspace 级 runtime-config API；为每个用户 Expert 生成新 ID，重写 Conversation/Artifact/Run 引用与 `runs.runtime_id`，复制并校验旧 checkpoint/memory；真实运行、历史恢复与备份演练通过后删除旧表、旧目录和旧映射。H2 spec 的 Expand/Contract、RuntimeScope、验收矩阵和“明确不做”同步修订，术语表新增历史名与 WorkspaceRuntimeConfig。
- **影响模块**：app/backend、app/frontend、OpenAPI/TypeScript 生成物、备份与迁移 Runbook、docs；尚未修改代码、schema、API 或运行目录。
- **兼容性**：目标为破坏性变更，不保留 `/profiles` 兼容别名；历史 `runtime_id` 语义按 ADR-0030 有意改写，H2 验收前保留旧表和旧运行数据作为冻结快照，删除后仅能依赖备份恢复。
- **验证**：本次仅完成设计文档与链接检查，未执行数据库迁移、恢复演练、API/前端测试或真实运行；实施前必须按 ADR-0030 的门禁补齐。
- **未验证项**：新 ID 映射、checkpoint/memory 复制、历史恢复、备份白名单切换和真实 Expert/Workspace 运行均未实施。
- **关联链接**：[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)、[H2 spec](../../specs/local-harness/h2-expert-scopes.md)、[术语表](../../glossary.md)、[模块总览](overview.md)。

## 2026-12-09 — H1 统一 review-fix：策略哈希、AST 基线与准入并发

- **类型**：缺陷修复 / 执行安全 / 架构门禁 / 应用层并发 / 测试 / 文档
- **状态或版本**：已实现；HTTP、SSE、数据库 schema、OpenAPI/TypeScript 与命令语义不变；未开放 Shell、真实 ExecutionBackend 或 danger_full_access
- **背景与原因**：H1 review 发现 Runtime config hash 未绑定 Workspace 默认 SandboxPolicy，ExecutionRequest.env 未受 env_allowlist 约束，RunAdmission 在锁外构造 effective_profile，Fake 强制取消未标记未知副作用，内部 AST 基线仍按 target 聚合而允许同 target source rekey，Runbook 单跑内部检查使用系统 Python，Provider 模型读/写 DTO 字段重复。
- **变更内容**：
  - `domain.policy.workspace_sandbox_policy` 定义 Workspace 默认不可扩大的 SandboxPolicy：workspace_write、working root 可读写、network disabled、空 env/toolchain 与显式 limits；`ProviderModelAssembly` 将其 `policy_hash` 加入 RuntimeRequest.config_hash canonical payload，审批继续只使用持久 run.config_hash。公共 security_snapshot 与 DB schema 不变。
  - `ExecutionRequest` 要求 env key 是 scope.policy.env_allowlist 子集；allowlist 外的 SECRET/TOKEN 等键明确失败而非静默过滤，合法键值保留，env 值不进入 policy_hash preimage。
  - `RunAdmission` 在锁内重读 conversation 后重新 get_profile 并构造 effective_profile；锁 ID 仍可由锁外初始 Profile 决定，但 prepare_request/create_run 不再使用旧快照。
  - Fake 宽限期后强制 task.cancel 的结算固定 unknown_side_effects=True；协作取消继续沿用 scenario 语义，事件与结果保持同一 cancelled 结算。
  - `compare_baseline_growth` 改为按 (source,target) 逐项比较，新增 key 或计数增长均拒绝；删除/下调允许收缩，同 target source rekey 必须作为新增被拒绝。
  - Provider 模型读/写共享单一 `ProviderModelView` 值对象，`ProviderModelInput` 作为兼容别名；HTTP DTO、OpenAPI 与命令语义不变。
  - Runbook 单跑内部 AST 检查改用 apps/cli locked dev 环境；runtime 两个包级英文 docstring 改为简体中文。
- **影响模块**：app/backend、apps/cli、scripts、docs；无 DB 迁移、HTTP/SSE 契约、前端字段或工具白名单变化。
- **兼容性**：新 Run 的 config_hash 会变化，但审批仍绑定持久 run.config_hash；历史 Run 不做重算。内部 AST 只收紧新增/增长判断，已登记 legacy 边不要求批量改造；ProviderModelInput 别名保留全部既有 import。
- **验证**：Lead 已在 integration 运行前端 typecheck、Vitest 121、Vite build、Playwright 25 passed/1 skipped（设计跳过）；最终 `ylx test` 记录为后端 303、contracts 26、前端 121、CLI 85、AST 16 legacy/0 NEW/0 STALE。本 review-fix 分支新增 8 项后端回归与 1 项 CLI 回归后，本地复跑后端 311、contracts 26、CLI 86；真实外部 Provider 未在本票运行，不能据此宣称通过。
- **未验证项**：真实外部 Provider、真实 Shell/bwrap、Windows/macOS 平台矩阵未运行；本票无这些语义变化。
- **关联链接**：[模块总览](overview.md)、[策略领域](../../../app/backend/src/domain/policy.py)、[Runtime 装配](../../../app/backend/src/runtime/octop/provider_assembly.py)、[执行值对象](../../../app/backend/src/domain/execution.py)、[RunAdmission](../../../app/backend/src/application/runs/admission.py)、[Fake](../../../app/backend/src/execution/fake.py)、[内部检查](../../../scripts/check_internal_architecture.py)。

## 2026-12-09 — H1-G6b 收紧 domain 与 application shared 白名单

- **类型**：策略收紧 / 架构门禁 / 测试
- **状态或版本**：已实现；domain 仅依赖自身，application 不再允许 artifacts/system_open 具体 adapter；未改业务代码
- **背景与原因**：Lead 验收发现两处白名单比 module-design 和 G6a 纯净性测试更宽：domain 可导入 shared/config，application 可经 shared 导入 artifacts/system_open 具体本地 adapter。继续保留会让新 AST 门禁弱于既有测试。
- **变更内容**：`domain.may_import` 从 `[shared, domain]` 收缩为 `[domain]`，并在 hard deny 增加 domain→shared；application hard deny 增加 `artifacts`、`system_open`，保留 errors/config/reasoning 等纯 shared 辅助。测试增加 domain 内部正向依赖、domain→config 负向依赖，以及 application→artifacts/system_open 负向依赖；测试夹具同步声明这些模块与 hard deny。
- **影响模块**：app/backend 内部策略与 apps/cli 架构测试；baseline 仍为 16 条，无业务代码、HTTP、DB 或前端变化。
- **兼容性**：当前仓库不存在 domain→shared/config 或 application→artifacts/system_open 依赖，因此真实扫描无需新增 baseline；后续同类依赖直接被 hard deny 拒绝。
- **验证**：CLI 85 项通过；内部测试 44 项通过；真实仓库扫描 16 条 legacy、0 新增、0 过期；交付根、文档与内部策略检查通过。未重复后端全量、前端、浏览器或真实 Provider 矩阵，因为只改策略与测试。
- **关联链接**：[内部策略](../../../app/backend/architecture-policy.yaml)、[策略测试](../../../apps/cli/tests/test_internal_architecture.py)。

## 2026-12-09 — H1-G6b 后端内部 AST 门禁与可收缩基线

- **类型**：重构 / 架构门禁 / 工程治理 / CI / 测试
- **状态或版本**：已实现；内部层方向、hard deny、重复 port 与 legacy baseline 纳入 `ylx test` 和 CI；未改变 HTTP、SSE、数据库、Runtime 或前端行为
- **背景与原因**：G6a 已把 API、application 用例与 composition 分层，但 app/backend 内部仍缺少可执行方向门禁；G1–G5 遗留 facade 与少量 adapter 交叉依赖没有逐项登记，后续新增跨层 import 只能靠评审发现。预研基于 G6a 之前的 HEAD，不能直接作为当前基线。
- **变更内容**：抽取 `scripts/boundary_ast.py` 作为交付根与内部检查共用的唯一 AST 解析能力，覆盖绝对/相对/别名/`from pkg import submodule`/`__init__`/深层 import，越级相对导入显式失败；新增 `app/backend/architecture-policy.yaml` 声明 shared/domain/application/legacy/persistence/runtime/execution/approval/api/composition/root 方向与 hard deny；新增 `app/backend/architecture-baseline.yaml` 逐项登记 16 条真实 legacy edge（source + 归一化 target + import 语句数 + reason/owner/remove_by），新增同 target、条目消失或计数下降均失败；新增 `scripts/check_internal_architecture.py` 检查未分类模块、未解析 import、重复 Protocol port、hard deny 与 baseline 漂移，并支持 `--baseline-base-ref` 按 target 净增长拒绝扩张。`ylx test` 与 CI CLI 作业均执行当前扫描；CI 使用 PR base / push before，缺少 base 的本地或手动运行仍执行当前扫描。
- **影响模块**：app/backend、scripts、apps/cli、.github/workflows/checks.yml、docs；不新增 backend 运行时依赖，检查器复用 CLI 开发环境的 PyYAML。
- **兼容性**：只拒绝新增依赖和未收缩基线，不改变已登记 legacy 的运行行为；baseline 首次引入时允许 base 无文件并明确提示，不把无 base 当作全局 allow。既有交付根 `check_boundaries.py` 的错误文本与退出码保持，6 项原有测试全部保留。
- **验证**：后端全量 303 项、公共契约 26 项、前端 121 项、CLI 82 项通过；`ylx test` 完整通过 backend/contracts/frontend/typecheck/UI/文档/工具链/交付根/内部 AST。新增 20 项共享 AST 解析测试与 41 项内部策略/baseline 测试；真实仓库扫描为 16 条 legacy edge、0 NEW、0 STALE。Ruff check、文档检查和 `pnpm generate:contracts` 零 diff 通过；`ruff format --check` 仍只命中既有 `0015_reasoning_level.py`。未重复浏览器 E2E、真实外部 Provider 或平台矩阵，因为本票无外部行为变化；最终浏览器/前端验收由 Lead 独立执行。
- **关联链接**：[内部策略](../../../app/backend/architecture-policy.yaml)、[legacy 基线](../../../app/backend/architecture-baseline.yaml)、[共享 AST 解析](../../../scripts/boundary_ast.py)、[内部检查](../../../scripts/check_internal_architecture.py)、[解析测试](../../../apps/cli/tests/test_boundary_ast.py)、[策略测试](../../../apps/cli/tests/test_internal_architecture.py)、[CI checks](../../../.github/workflows/checks.yml)。

## 2026-12-09 — H1-G6a API routes 与 application DTO 边界

- **类型**：重构 / API 边界 / 应用层用例 / 测试
- **状态或版本**：已实现；URL、方法、operation ID、鉴权、本地请求校验、状态码、响应字段与 OpenAPI/SSE 契约保持等价
- **背景与原因**：扁平 `api.py` 同时承担全部资源路由、records/session 查询、`effective_profile` 解析和 `coordinator.runtime` 私有调用；后续 Workspace/Provider/Conversation/Run/Artifact 变化会持续集中冲击同一传输文件，也无法阻止路由绕过 application。
- **变更内容**：`api.py` 改为 `api/` 包，按 system、profiles、workspaces、conversations、providers、runs、artifacts 拆分 routers，并按原注册顺序聚合以保持路径优先级和 OpenAPI 路径/字段顺序；SSE 帧编码留在 `api/sse.py`。新增 `application/workspaces`、`conversations`、`profiles`、`providers`、`runs/api_use_cases`、`artifacts`、`workbench` 查询/命令用例，所有返回值使用 `application/views.py` 的显式 DTO；每个用例按能力定义窄 ports，未引入跨资源 God application service 或 God Store port。新增 `composition/` 外层 facade，唯一负责把 WorkbenchStore、WorkspaceService、ConversationService、ProviderService、RunCoordinator、Artifact resolver 适配为 application ports；`main.py` 创建 `app.state.services` 并注入。路由不再访问 Store、Session、ArtifactRecord、effective_profile 或 coordinator.runtime；G5 admission/loop 改用 application 内纯 profile 解析，删除对 `profile_view` adapter 的依赖。保留 `app.state.store/coordinator/providers/workspaces/conversations/secret_store` 兼容入口，但业务事实唯一走 application；目录选择器测试桩已迁到 composition adapter seam。
- **影响模块**：app/backend、docs；未修改数据库 schema、前端、SSE payload、工具白名单或 Run 状态语义。
- **兼容性**：HTTP 路由/方法/响应和 OpenAPI 生成物字节一致；Directory picker 现有测试桩迁移到 composition adapter seam；SecretStore 状态适配器读取当前外层状态，支持既有测试替换。兼容入口只用于迁移/测试装配，不形成第二条业务路径。
- **验证**：后端全量 303 项通过；新增 API routes 去 records、application 纯净性（禁止 store/persistence/db_models、runtime/provider/approval 具体 adapter、FastAPI/Starlette/API schemas）、OpenAPI 字节一致、artifact 授权视图、Profile/Provider 更新与 Run 准入回归。既有 API 集成、A2UI 开关、HITL、取消、恢复、provider 密钥状态与进程删除竞争用例通过；Ruff check/format、交付根边界、文档检查和 `pnpm generate:contracts` 连续两次生成一致（OpenAPI 与 TS 产物无 diff）。
- **未验证项**：未重复浏览器 E2E、前端构建和真实外部 Provider 矩阵，因为本票保持 OpenAPI/HTTP 响应与 SSE payload 不变；G6b 内部 AST 门禁与 legacy 基线仍由后续工作包落地。
- **关联链接**：[模块总览](overview.md)、[API 聚合入口](../../../app/backend/src/api/__init__.py)、[Workspace 路由](../../../app/backend/src/api/routes/workspaces.py)、[应用读模型](../../../app/backend/src/application/views.py)、[组合 facade](../../../app/backend/src/composition/services.py)、[G6a 测试](../../../app/backend/tests/test_h1_g6_api_application.py)。

## 2026-12-09 — H1-G5 收口 approvals adapter 依赖

- **类型**：重构 / 依赖方向 / HITL / 测试
- **状态或版本**：已修正；HITL 重放 hash、审批日志与终态行为不变
- **背景与原因**：ExecutionLoop 仍直接导入 `approval_actions.normalize_hitl_event`，而该模块属于 G2 的 approvals adapter；application 不应依赖 adapter 实现。
- **变更内容**：ExecutionLoop 新增调用方拥有的 `HitlNormalizer` Callable 端口，构造时由 RunCoordinator 注入 `normalize_hitl_event`；重放事件仍走原规范化逻辑与 action_hash 校验。application 纯净性 forbidden roots 增加 `approval_actions`，G5 测试增加装配身份断言。
- **影响模块**：app/backend、docs；未修改 approval_actions 实现、Store、Runtime、Execution Fake、API routes、HTTP/SSE 或数据库语义。
- **兼容性**：RunCoordinator 公开行为与装配路径不变；ExecutionLoop 只在内部接收规范化 Callable，HITL 重放与日志分支保持原样。
- **验证**：G5、G2a/G2b HITL 工具与 G3a 事件持久化共 44 项通过；Ruff check 与本票文件格式检查通过。
- **未验证项**：未重复全量、浏览器 E2E、前端、真实外部 Provider 或平台矩阵，因为本次仅收口一个内部 Callable 依赖，相关 HITL/G5 链路已覆盖。
- **关联链接**：[模块总览](overview.md)、[ExecutionLoop](../../../app/backend/src/application/runs/loop.py)、[Coordinator 装配](../../../app/backend/src/coordinator.py)、[G5 测试](../../../app/backend/tests/test_h1_g5_coordinator_journal.py)。

## 2026-12-09 — H1-G5 修正 application 持久化依赖方向

- **类型**：重构 / 依赖方向 / 应用层 ports / 测试
- **状态或版本**：已修正；RunCoordinator 公开行为、事务边界与 durable/live 事件语义不变
- **背景与原因**：G5 初次抽离后，`application/runs/admission.py`、`loop.py`、`journal.py` 仍直接导入 `store.WorkbenchStore/WorkbenchError`，把具体 persistence facade 变成 application 依赖；G6b 不应把本票新增依赖登记为 legacy。
- **变更内容**：按调用方用例分别定义 `AdmissionStore`、`ExecutionLoopStore`、`JournalStore` 三个最小持久化 Protocol；不新增 God Store，也不要求 WorkbenchStore 显式继承，实例仍由 RunCoordinator facade 注入并结构化满足。EventJournal 的 reset 快照改为必填 snapshot provider，不再回退读取 Store.snapshot；WorkbenchError 统一从 errors 导入。纯净性测试扩展为禁止 application 导入 store、persistence、db_models、runtime 实现模块、FastAPI/Starlette 或 API schemas。
- **影响模块**：app/backend、docs；未修改 Store 实现、Runtime internals、Execution Fake、API routes、数据库、HTTP/SSE 契约、前端或工具白名单。
- **兼容性**：WorkbenchStore 无需继承或改动即满足三个 Protocol；facade 注入路径不变，事务仍由 Store facade 承担。EventJournal 构造要求调用方提供 snapshot provider，当前唯一装配方 RunCoordinator 已满足。
- **验证**：新增 1 项持久化 Protocol 结构测试并扩展纯净性扫描，覆盖 3 个用例端口与禁止依赖根；后端全量 296 项通过；G5 专项及 G3a 事件持久化、慢订阅者/QueueFull、reset、100k delta、断连、终态 replay、取消、HITL、恢复与并发回归通过；Ruff check 与本票文件格式检查通过。
- **未验证项**：未重复浏览器 E2E、前端、真实外部 Provider 或平台矩阵，因为本修正无 HTTP/SSE 契约、数据库、前端或工具语义变化；G6b 内部 AST 门禁仍由后续工作包落地。
- **关联链接**：[模块总览](overview.md)、[RunAdmission](../../../app/backend/src/application/runs/admission.py)、[ExecutionLoop](../../../app/backend/src/application/runs/loop.py)、[EventJournal](../../../app/backend/src/application/runs/journal.py)、[G5 测试](../../../app/backend/tests/test_h1_g5_coordinator_journal.py)。

## 2026-12-09 — H1-G5 RunCoordinator facade 与 EventJournal/SSE 分离

- **类型**：重构 / 应用层边界 / 事件与 SSE / 测试
- **状态或版本**：已实现；RunCoordinator 对外准入、启动、取消、审批和事件接口保持兼容，HTTP/SSE/DB/事件语义不变
- **背景与原因**：coordinator 约 560 行，同时承担准入锁、后台执行、draft、取消/HITL 结算、durable event 写入、live buffer 和 SSE 订阅；应用层还导入 API Pydantic schema 生成 reset 快照，后续 RunAttempt、恢复和事件契约变化会继续集中冲击同一文件。
- **变更内容**：保留 `RunCoordinator` 作为迁移兼容 facade，新增 `application/runs/admission.py` 的 RunAdmission、`application/runs/loop.py` 的 ExecutionLoop 与 `application/runs/journal.py` 的 EventJournal。RunAdmission 拥有 Profile 临界区与准入；ExecutionLoop 拥有后台任务、draft、pending tool、runtime 流消费和终态结算；EventJournal 拥有 durable 写入边界、有界 live buffer、SSE 订阅者、QueueFull 断开、heartbeat、run.reset 和终态 replay。durable event 仍由 `store.append_event` 单事务作为事实源，facade 只通过注入的 snapshot provider 为 reset 提供公开快照，因此 application 不导入 FastAPI/StreamingResponse 或 API schemas。合并 integration tip `a3519872`，保留并行 Execution Fake 的 `application/runs/execution.py`、执行值对象与文档事实。
- **影响模块**：app/backend、docs；无 HTTP/OpenAPI、SSE envelope、数据库迁移、前端、工具白名单或 Run 状态语义变化。未修改 Store repository、Runtime internals、Execution Fake 或 API routes。
- **兼容性**：`RunCoordinator` 的公开方法与既有可观察属性继续可用；测试可直接通过 facade 访问 tasks、drafts、buffers、subscribers 与 pending tool。draft/live buffer/durable event 各归单一所有者；`events()` 直接返回 journal 生成器以保留 `aclose()` 时的订阅清理。慢订阅者 QueueFull 只断开该订阅者，不影响 Run 执行。
- **验证**：新增 2 项结构/应用层纯净性测试，固定 facade 委托与状态所有权，并递归禁止 `application/` 导入 FastAPI、Starlette 或 API schemas。合并 Execution tip 后后端全量 295 项通过；G3a 事件持久化、reset、慢订阅者、100k delta、QueueFull、断连、终态 replay、取消、HITL、崩溃恢复与跨会话并发专项通过；Ruff、交付根边界、文档检查和 `pnpm generate:contracts` 重跑无差异。
- **未验证项**：未重复浏览器 E2E、前端、真实外部 Provider 或平台矩阵，因为本票无 HTTP/SSE 契约、数据库、前端或工具语义变化；真实持久 RunAttempt 与公开 attempt_id 仍留到 H2。
- **关联链接**：[模块总览](overview.md)、[Coordinator facade](../../../app/backend/src/coordinator.py)、[RunAdmission](../../../app/backend/src/application/runs/admission.py)、[ExecutionLoop](../../../app/backend/src/application/runs/loop.py)、[EventJournal](../../../app/backend/src/application/runs/journal.py)、[G5 测试](../../../app/backend/tests/test_h1_g5_coordinator_journal.py)。

## 2026-12-09 — H1 Execution 值对象、调用方 port 与 Fake 契约

- **类型**：契约 / 领域边界 / 测试 / 执行安全
- **状态或版本**：已实现 H1 契约；真实 Shell、bwrap、Coordinator 接入与 H3 沙箱仍未实施
- **背景与原因**：Run 能力已具备领域状态和 SandboxPolicy，但缺少执行请求、进程事件、结算结果与可替换 adapter 的稳定 seam；若直接在 Coordinator 或 runtime 中定义执行契约，会形成第二事实源并提前绑定 Host subprocess。
- **变更内容**：新增 `domain/ownership.py`，定义 Workspace/WorkspaceExpert/Expert 三类 RuntimeScope，受控解析 working_root/runtime_home，并由所有权派生 memory namespace；WorkspaceExpert 显式共享所属 Workspace namespace。新增 `domain/execution.py` 的 ExecutionSnapshot、ExecutionRequest、ProcessEvent、ProcessResult：request 必须携带 attempt_id，policy/limits 只从 scope 读取，snapshot 的 policy_hash 由 scope policy 派生并在构造时校验。新增 `application/runs/execution.py`，由调用方拥有 ExecutionBackend/ExecutionHandle port；`execution/fake.py` 只实现有界 Fake，覆盖启动、stdout/stderr、退出、取消宽限、超时、未知副作用、截断和资源释放。新增可复用的共享 port 契约 harness。
- **影响模块**：app/backend、docs；不新增 HTTP/SSE、数据库迁移、OpenAPI、前端或工具白名单变化。
- **兼容性**：RuntimeScope、ExecutionSnapshot/Request 与 ProcessEvent/Result 是新增内部契约；不改变现有 Run 状态机、审批、runtime 或 Store 行为。`bash/execute` 仍未进入 ALLOWED_TOOL_NAMES，`danger_full_access` 仍只是显式风险模式，Fake 不调用宿主进程 API。
- **验证**：新增 18 项执行领域/port/Fake 测试；后端全量 275 项通过；Ruff、交付根边界、文档检查和 `pnpm generate:contracts` 重跑无差异通过。全仓 `ruff format --check` 仍命中既有的 `0015_reasoning_level.py`，不在本票修改范围。
- **未验证项**：未重复前端、浏览器 E2E、真实 Provider 或平台矩阵，因为本票无这些语义变化；未实现真实 bwrap、Host subprocess、OutputStore 持久化、Shell 工具开放或 Coordinator 接入。
- **关联链接**：[模块总览](overview.md)、[RuntimeScope](../../../app/backend/src/domain/ownership.py)、[执行值对象](../../../app/backend/src/domain/execution.py)、[调用方 port](../../../app/backend/src/application/runs/execution.py)、[Fake](../../../app/backend/src/execution/fake.py)、[共享契约](../../../app/backend/tests/execution_contract.py)。

## 2026-12-09 — H1-G4 OctopRuntime facade 内部装配与投影抽离

- **类型**：重构 / 运行时边界 / 迁移兼容 / 测试
- **状态或版本**：已实现；HTTP、SSE、数据库、工具白名单、HITL、取消和 checkpoint 行为保持等价
- **背景与原因**：OctopRuntime 同时承担 Provider/模型装配、manager 与 Agent 生命周期、流事件投影、checkpoint 删除和 Octop 私有属性校正；公开 RuntimeAdapter port 又位于 runtime 兼容模块，adapter 与 port 的归属不清，升级 Octop 时私有访问范围容易扩散。
- **变更内容**：公开 RuntimeAdapter port 移到 application/runs，runtime_port 只作兼容重导出，RunCoordinator 直接依赖调用方端口；OctopRuntime 保留为兼容 facade，内部拆为 ProviderModelAssembly、AgentFactory、StreamProjector、CheckpointStore 与 OctopPrivateAccess，实际实现位于 runtime/octop，runtime_adapter 只做迁移兼容导出。RuntimeRequest 新增可选 attempt_id，并允许 run_context 显式携带 attempt_id；StreamProjector 只在调用方显式提供时附加 attempt_id，不从 run_id 推导，也不改变 SSE 契约。runtime 增加 Host records 禁入和私有属性单 adapter 边界测试。
- **影响模块**：app/backend、docs；无数据库迁移、OpenAPI、SSE、前端、工具白名单或 Run 状态语义变化。
- **兼容性**：旧 import 路径 runtime_port、runtime_adapter、ToolEventProjector、UsageEventProjector 与 _RuntimeEntry 保持可用；H1 不新增持久 RunAttempt，真实 attempt_id 来源留到 H2。runtime_adapter 继续兼容传入 Profile 或 RuntimeRequest，但内部执行只消费 RuntimeRequest。
- **验证**：后端全量 264 项通过；runtime_request/adapter/backend、G1 隔离、G2a/G2b HITL 与工具、G3b checkpoint 删除和 Langfuse 取消结算定向回归 100 项通过；Ruff check、交付根边界、文档检查和 pnpm generate:contracts 重跑无差异。新增回归覆盖 port 单一来源、attempt_id 字段与 run_context 透传/缺省语义、三协议 Provider 映射、runtime 不导入 Host records、私有访问单 adapter。
- **未验证项**：未执行浏览器 E2E、前端和真实外部 Provider 三协议矩阵，本票无 HTTP/SSE/前端变化且环境未配置真实凭据；ruff format --check 仍报既有 0015_reasoning_level.py 基线格式差异，本票未改动该迁移；H2 才会落持久 RunAttempt 与公开 attempt_id。
- **关联链接**：[模块总览](overview.md)、[Runtime port](../../../app/backend/src/application/runs/ports.py)、[Octop facade](../../../app/backend/src/runtime/octop/adapter.py)、[私有访问 adapter](../../../app/backend/src/runtime/octop/private_access.py)、[G4 测试](../../../app/backend/tests/test_h1_g4_runtime_facade.py)。

## 2026-12-09 — H1-G3 WorkbenchStore facade 与聚合仓储

- **类型**：重构 / 持久化边界 / 测试
- **状态或版本**：已实现；WorkbenchStore 公开签名、事务与返回语义保持兼容，数据库 schema 与迁移结果不变
- **背景与原因**：`store.py` 约 1033 行，同时承载连接、Workspace/Conversation/Run/Approval/Event/Artifact 查询、状态迁移、审批领取和快照组装；H2 需要继续演进 Workspace/Conversation/Run，却不应让调用方学习新的 God Store 或依赖 ORM 细节。
- **变更内容**：新增 `persistence/repositories`，按 Workspace（含默认 Profile）、Conversation（含消息/A2UI）、Run+Event、Approval、Artifact 内聚持久化；repository 只接收调用方持有的 Session，不自行 commit。WorkbenchStore 保留全部 45 个公开方法作为迁移兼容 facade，负责事务边界、跨聚合用例编排和返回语义。未新增 `ports/store.py` 或每类一个 Protocol；当前没有 application 用例需要小 port，故不预建 seam。
- **影响模块**：app/backend、docs；无 HTTP、SSE、数据库 schema、迁移结果、工具白名单或前端变化。
- **兼容性**：公开方法参数与返回注解与 96b1beaa 基线逐一比对无差异；`create_run` 幂等、Run 条件迁移、审批一次性领取与过期提交、事件序号单事务、快照投影和删除行为不变。SQLAlchemy records 仍由 facade 按原样返回，API 直访 records 的 DTO seam 留给 G6a，本票不扩大 API 修改面。
- **验证**：新增 5 项 repository 集成测试，覆盖调用方事务回滚、事件序号无洞、Run 条件迁移、审批一次性领取、消息归档可见性与 Artifact 元数据；公开签名 AST 比对 0 差异；后端全量 262 项通过，包含迁移、并发、快照、审批、事件序号与删除专项；Ruff check 和本票文件格式检查通过。
- **未验证项**：未重复浏览器 E2E、真实外部 Provider 或平台矩阵，因为本票无前端、HTTP、SSE 或数据库语义变化；application DTO 与 API 去 records 化属于 G6a；H1 仍不开放 Shell/ExecutionBackend。
- **关联链接**：[模块总览](overview.md)、[Store facade](../../../app/backend/src/store.py)、[Workspace 仓储](../../../app/backend/src/persistence/repositories/workspace.py)、[Conversation 仓储](../../../app/backend/src/persistence/repositories/conversation.py)、[Run 与 Event 仓储](../../../app/backend/src/persistence/repositories/run.py)、[Approval 仓储](../../../app/backend/src/persistence/repositories/approval.py)、[Artifact 仓储](../../../app/backend/src/persistence/repositories/artifact.py)、[仓储回归测试](../../../app/backend/tests/test_h1_g3_store_repositories.py)。

## 2026-12-09 — H1-G2 Run 领域状态与安全策略归属

- **类型**：重构 / 领域边界 / 安全策略 / 测试
- **状态或版本**：已实现；HTTP、SSE、数据库、工具白名单与审批行为保持等价
- **背景与原因**：Run 状态常量、默认值和迁移表与 Store 混在一起，Coordinator 与读模型各自依赖旧导出；Octop SecurityPolicy 构造、公共安全快照和审批 DTO 适配也集中在 approval_actions，无法形成单一领域事实源。
- **变更内容**：新增 `domain/execution.py`，集中 RunStatus、ACTIVE/TERMINAL、默认 `pending` 状态与合法迁移；Store 只调用领域迁移来源集合执行原子条件更新，其余模块直接消费领域常量。新增 `domain/policy.py`，承载工具/文件/HITL 安全底线、公共安全快照、SandboxPolicy/ExecutionLimits、权限收窄校验和稳定 `policy_hash`；Octop `SecurityPolicy` 构造移到 `security_policy.py` 适配器，`approval_actions` 保留脱敏、HITL normalize、resume 与旧 import 兼容导出。
- **影响模块**：app/backend、docs；无迁移、OpenAPI、SSE、前端或运行时事件变化。
- **兼容性**：`store` 仍导出旧状态常量，`approval_actions` 仍导出工具/策略函数；公共 `security_snapshot` 规范化内容与 9f4aa3e 基线逐字段一致（内容哈希 `cb7ea0ad1e1eef47ad7862facec1d3cb3b37f19f376754e4e8ea1946f93f0032`）。新增领域/策略导出不改变审批 action_hash 输入中已脱敏的 payload。
- **验证**：新增 16 项领域/策略测试；G2a/G2b/HITL/path/action_hash/Store 专项 86 项通过；后端全量 257 项通过；Ruff、交付根边界、文档检查和 `pnpm generate:contracts` 无差异。真实 Octop + 本地 mock Provider 的 HITL/tool 用例包含在全量套件中。
- **未验证项**：未重复浏览器 E2E、真实外部 Provider 或平台矩阵，因为本票无前端、HTTP、SSE 或数据库语义变化；H1 仍不开放 Shell/ExecutionBackend。
- **关联链接**：[模块总览](overview.md)、[Run 领域](../../../app/backend/src/domain/execution.py)、[策略领域](../../../app/backend/src/domain/policy.py)、[Octop 策略适配](../../../app/backend/src/security_policy.py)、[审批适配](../../../app/backend/src/approval_actions.py)、[领域测试](../../../app/backend/tests/test_h1_g2_domain_policy.py)。

## 2026-12-09 — H1-G1 显式 composition root 与 Runtime 依赖方向

- **类型**：重构 / 依赖方向 / 运行时装配 / 测试
- **状态或版本**：已实现；不改变 HTTP、SSE、数据库、工具白名单或专家模型
- **背景与原因**：`RunCoordinator` 通过 `runtime_adapter` 间接获得 runtime port，`OctopRuntime` 在缺少 ProviderService 时又自行迁移数据库并创建 Store/SecretStore，导致应用层依赖具体 adapter、运行时构造带隐式持久化副作用。
- **变更内容**：coordinator 改为直接导入 `runtime_port.RuntimeAdapter`；`OctopRuntime` 构造函数要求显式注入 ProviderService 与 observability，删除迁移、Store 和 SecretStore 自举路径；`main.py` 继续作为 composition root 创建并注入全部协作者；`create_runtime` 保留为 runtime 选择与装配工厂，但同样要求显式协作者。新增缺少依赖明确失败、构造不创建数据库/凭据存储和 coordinator 不导入具体 adapter 的回归测试。
- **影响模块**：app/backend、docs；无公共契约、数据库、API、工具白名单或专家模型变化。
- **兼容性**：直接构造 `OctopRuntime` 的测试和 smoke 脚本需显式传入 ProviderService/observability；正常应用启动路径仍由 `main.py` 装配，Run 行为不变。
- **验证**：后端全量 241 项通过；Ruff check/format、交付根 AST 边界检查和 `pnpm generate:contracts` 重跑无差异通过。真实本地 mock Provider 的 Octop HITL/tool/checkpoint 用例包含在全量套件中。
- **关联链接**：[模块总览](overview.md)、[RunCoordinator](../../../app/backend/src/coordinator.py)、[OctopRuntime](../../../app/backend/src/runtime_adapter.py)、[composition root](../../../app/backend/src/main.py)。

## 2026-12-09 — 模块设计规范、共享 H1–H8 spec 与需求追踪

- **类型**：设计治理 / 目录与 interface / 跨阶段执行契约 / 文档单源化
- **状态或版本**：跨阶段规范与目标 spec 已接受；代码迁移和各阶段实现仍未开始
- **背景与原因**：此前模块地图偏描述而非实施门禁，H6/H7 合并且 H8 缺少 spec；RunAttempt 未贯穿全部模块，存在 policy 双源、可变 SkillVersion、Browser 按 profile 关闭和自动化裸 owner_id 等 interface 问题。正式 spec 仅在 .local 也会失去团队单源。
- **变更内容**：新增模块设计规范、共享执行模型、H1–H8 正式 spec 与追踪表；采用顶层按层/层内按能力、ports 靠近调用方的目录规则。统一 ExecutionSnapshot、Run/Attempt 状态、MemoryCommit、DependencyResolver/SetupRequest、TeamDefinition/WorkspaceTeam 和 H8 安装升级恢复。更新模块模板、测试、契约、CONTRIBUTING、路线与入口。
- **影响模块**：docs、未来 app/backend、contracts、integration/content/automation/headless/desktop；当前代码、API、数据库与市场实现不变。
- **兼容性**：目标 spec accepted 不等于已验证；Facade 仅作迁移兼容，H2–H8 在各阶段开工前仍按门禁复核，市场保持平台暂停。
- **验证**：执行共享文档链接、代码围栏、需求 ID 引用和差异检查；未修改实现代码，未运行代码测试。
- **关联链接**：[模块设计规范](../../architecture/module-design.md)、[正式 spec 索引](../../specs/local-harness/README.md)、[执行模型](../../specs/local-harness/execution-model.md)、[需求追踪](../../specs/local-harness/traceability.md)。

## 2026-12-09 — 专家执行组合、记忆隔离与统一能力依赖

- **类型**：架构决策 / 领域模型 / 平台边界
- **状态或版本**：ADR-0028、ADR-0029 已接受；专家切换、团队、Skills/MCP 依赖与市场均未实现
- **背景与原因**：ADR-0027 的 WorkspaceExpert 私有记忆和首轮后固定参与者无法支持清晰的轮次切换；MCP 专用缺失处理也无法覆盖 Skill、Expert 和 Team。市场分发需要预留，但不能成为本地运行条件。
- **变更内容**：新增 RunComposition/RunAttempt、TeamDefinition/WorkspaceTeam；Workspace 内只保留共享长期记忆，Expert 私有记忆仅限直属上下文。统一 CapabilityRequirement、DependencyBinding、ReadinessReport 和设置流程，Skill 使用共享不可变版本。市场包与来源授权独立归档为平台暂停文档。
- **影响模块**：docs 与未来 app/backend、contracts、integration、marketplace；当前 HTTP、数据库、Runtime、前端行为和市场实现均不变。
- **兼容性**：ADR-0027 标记 superseded 并双向链接；Expert 独立定义、两类 Conversation 所有权、Host SQLite 统一读模型和权限不可提升继续保留。
- **验证**：仅修改架构与规格文档，执行文档链接、代码围栏和差异检查；未运行代码测试。
- **关联链接**：[ADR-0028](../../adr/0028-workspace-run-composition-and-memory.md)、[ADR-0029](../../adr/0029-local-capability-dependency-resolution.md)、[市场能力分发目标设计](../../architecture/marketplace-capability-distribution.md)、[总体路线](../../roadmap.md)。

## 2026-12-08 — 补齐完整本地 Harness 能力地图与 H0–H8 路线

- **类型**：能力架构 / 外部工具 / 自动化 / 开发者入口 / 路线整理
- **状态或版本**：目标能力地图与实施 spec 已补齐；Web、Browser、MCP、Skills、自动化和 Headless 仍未开始实现
- **背景与原因**：此前路线过度聚焦 Shell/沙箱，把 Web、Browser、MCP、Skills、附件与自动化压成一句后续扩展，无法指导完整本地 Agent。源码核对确认 Octop 已有多搜索 Provider、CDP Browser、MCP/Skills/媒体 offload，但当前 Host 全部或大部分禁用；DSH 还证明 BackgroundJob、ScheduledTask、Goal、PTY、LSP、Attachment、Office 和 Headless 都可本地实现。
- **变更内容**：新增完整能力地图，逐项记录上游/Host 现状、目标模块和验收；路线调整为 H0–H8，明确 H5 Web/Browser/附件与本地知识、H6 Skills/MCP/可信扩展、H7 BackgroundJob/PTY/ScheduledTask/Goal/LSP/Headless/本地专家团、H8 本地交付。模块表新增 integration、content、automation、headless。
- **影响模块**：docs 与未来 integration/content/automation/headless；当前 HTTP、数据库、Runtime 与工具白名单不变。
- **兼容性**：平台级用户、云同步、Kafka/Worker、远程控制和市场继续暂停；本地调度、MCP、插件和专家团不与平台能力混同。默认不共享 BrowserProfile，不自动安装插件，不把上游功能当作 Host 已验证。
- **验证**：文档链接、ADR、交付根边界、.local spec 链接/代码围栏和差异检查通过；未修改实现代码，未运行代码测试。
- **关联链接**：[完整能力地图](../../architecture/local-harness-capabilities.md)、[本地 Harness 架构](../../architecture/local-harness.md)、[总体路线](../../roadmap.md)、[参考实现](../../architecture/reference-implementations.md)。

## 2026-12-08 — 本地 Harness 总体架构、专家双作用域与 H1–H6 路线

- **类型**：架构决策 / 模块治理 / 执行安全 / 路线与实施规范
- **状态或版本**：ADR-0027 已接受，目标架构与路线已建立；尚未开始数据库、API、Runtime 或沙箱代码迁移
- **背景与原因**：真实产品需求同时包含普通 Workspace 对话、专家直属多 Conversation 和 Workspace 内专家参与，旧 ADR-0017/0018 无法表达独立专家生命周期与两类记忆所有权。Shell 也不能只复用 Octop 在 bwrap 失败后回退宿主机的实现。现有后端虽有 runtime_port 等 seam，但交付根 AST 不治理内部依赖，多个核心文件承担过多职责。
- **变更内容**：新增 ADR-0027，区分 Expert、WorkspaceExpert、两类 Conversation、三类记忆和删除边界；新增本地 Harness 模块/执行作用域/沙箱架构；路线图改为 H0–H6，H1 先治理存量实现，H2 落地专家，H3 交付 Linux bubblewrap 与编码验证，后续补可靠性、外部能力和本地交付。Shell 失败关闭，Windows 无等价隔离前不开放，不用 Job Object 冒充完整沙箱。
- **影响模块**：docs、未来 app/backend、contracts 与 runtime 数据布局；当前不改变 HTTP、数据库、Runtime 或前端行为。
- **兼容性**：ADR-0017/0018 标记 superseded 并双向链接；固定数据根、Host SQLite 统一读模型和普通无专家对话保留。旧 default Profile 不得自动转成用户可见专家。
- **验证**：文档一致性检查通过；未运行代码测试，因为本切片只有架构与文档，没有实现代码变化。
- **关联链接**：[ADR-0027](../../adr/0027-expert-workspace-runtime-scopes.md)、[本地 Harness 架构](../../architecture/local-harness.md)、[总体路线](../../roadmap.md)、[术语表](../../glossary.md)。

## 2026-12-08 — 普通 Harness 对话、折叠运行状态与统一 Provider 入口

- **类型**：用户体验 / 前端信息架构 / 浏览器验收
- **状态或版本**：已实现；未选择专家时使用普通 Harness 对话，LIVE/SETTLED 过程默认折叠，预设与自定义同入口
- **背景与原因**：真实 UI 与本地前端设计差距过大：用户和助手都被渲染成宽大卡片，Composer 只有模型单行，LIVE 强制展开且流式重渲染可能重置折叠，Provider 又把自定义与预设拆成两个入口。当前阶段没有专家管理，不能直接搬入设计稿中的专家名片和委派卡。
- **变更内容**：用户改为轻量短气泡，助手使用无卡片正文和普通 Harness 身份；Composer 增加真实工作区/工作区可写环境与快捷键说明，不添加专家、附件等死按钮。RunTrace 的 LIVE 呼吸底条与 SETTLED 摘要默认折叠，展开状态不被流式重渲染重置；答复下展示真实输入/输出 token 和耗时。Provider 创建页以模板网格同时展示自定义和全部预设，选择后再编辑字段。
- **影响模块**：app/frontend、docs；无 HTTP、数据库、Runtime 或密钥契约变化。
- **兼容性**：消息、审批、模型选择、运行恢复和 Provider 保存行为不变；仅调整信息层级与创建入口，旧的“添加自定义服务”按钮统一为“添加 Provider”。
- **验证**：前端 121 项单测、TypeScript、生产构建通过；新增 LIVE 默认折叠/展开后重渲染保持、SETTLED 用量和统一模板测试；完整 Playwright 25 项通过、1 项按设计跳过。真实 1280×800 页面复验普通对话与统一模板网格。
- **关联链接**：[前端规格](frontend-settings-provider-spec.md)、[ConversationStream](../../../app/frontend/src/features/conversation/ConversationStream.tsx)、[RunTrace](../../../app/frontend/src/features/conversation/RunTrace.tsx)、[ProviderSettings](../../../app/frontend/src/features/provider/ProviderSettings.tsx)。

## 2026-12-08 — Provider 删除改为活动保护与解绑清理

- **类型**：缺陷修复 / 生命周期 / 用户体验
- **状态或版本**：已实现；活动 Run 阻止删除，无活动 Run 解绑删除并保留历史
- **背景与原因**：原实现把 Profile、Conversation 和全部历史 Run 都当作“正在使用”，导致当前未选择模型仍不能删除 Provider。DSH 的凭据删除、ZCode 的 Provider 移除和 Codex 的配置移除都支持移除当前配置并让模型失效，而不是用历史记录阻止删除。
- **变更内容**：只有引用 Provider 的活动 Run 阻止删除；无活动 Run 时解除 Profile/Conversation 当前 `provider_id` 并清空失效 Reasoning 与会话模型选择，删除 Provider 与 SecretStore 凭据，并使受影响 Runtime 失效。历史 Run 的 provider、模型、Reasoning、消息和 Artifact 保持不变。新增 ADR-0026。
- **影响模块**：app/backend、app/frontend、docs；OpenAPI 字段不变。
- **兼容性**：删除接口从“所有引用拒绝”改为“活动 Run 拒绝、无活动 Run 解绑删除”，属于有意的生命周期语义修正，不级联删除历史数据。
- **验证**：后端解绑/活动/历史/Runtime 失效用例通过；浏览器验证删除后当前绑定清除、被删服务消失、刷新后历史消息可读；全量后端、前端和 E2E 通过。
- **关联链接**：[ADR-0026](../../adr/0026-provider-delete-detach-history.md)、[删除实现](../../../app/backend/src/providers.py)、[浏览器回归](../../../app/frontend/tests/e2e/management.spec.ts)。

## 2026-12-08 — 自研 Reasoning adapter 与会话级档位

- **类型**：功能 / 数据契约 / 运行时适配 / 真实验收
- **状态或版本**：受控 Reasoning adapter 已实现；off/low/high 三协议与 high 档工具/UI 验收通过
- **背景与原因**：Octop 1.0.14 只有布尔 thinking，不能下发统一档位；Host 也缺少会话级 Reasoning 字段。仅展示元数据会导致 UI 与真实请求不一致。
- **变更内容**：新增 `reasoning` adapter，映射 OpenAI Chat `reasoning_effort`、Responses `reasoning.effort`、Anthropic `reasoning_effort`，off 映射为 none/禁用 thinking；未知档位显式拒绝。新增 ADR-0025 和 0015 迁移，Profile/Conversation/Run 均可保存 `reasoning_level`，并纳入 config hash 与不可变快照。Composer 只展示模型声明档位，切换模型回到新默认档，旧 Provider 保留布尔模式。
- **影响模块**：app/backend、app/frontend、packages/contracts、packages/typescript、docs。
- **兼容性**：新增 nullable 字段和 additive API，旧数据/旧客户端行为不变；0015 已验证升级与回滚。未声明能力的模型仍需 Manual 配置，不伪造支持档位。
- **验证**：后端 235 项、前端 119 项、浏览器 E2E 23 项通过（1 项按设计跳过），Ruff、TypeScript、Vite 构建通过。真实网关 off/low/high 九例均返回正确答案 391；high 档三协议均完成真实 write_file 审批并生成 approved.txt。真实 UI 选档后新 Run 返回 391 且 `reasoning_level=high`。
- **未验证项**：minimal/medium/xhigh/max/ultra 仍需按具体模型和网关补真实矩阵；外部网络/浏览器工具、macOS/Windows 原生目录选择器仍未覆盖。
- **关联链接**：[ADR-0025](../../adr/0025-reasoning-level-adapter.md)、[adapter](../../../app/backend/src/reasoning.py)、[0015 迁移](../../../app/backend/migrations/versions/0015_reasoning_level.py)、[真实档位矩阵](../../../app/backend/tests/live_reasoning_matrix.py)、[真实工具矩阵](../../../app/backend/tests/live_reasoning_tool_matrix.py)。

## 2026-12-08 — Responses/Anthropic 真实 UI 与目录选择器验收

- **类型**：真实浏览器验收 / 文档
- **状态或版本**：三种协议的真实 UI 主链路已覆盖；Linux 原生目录选择器已由用户实机确认
- **背景与原因**：此前 OpenAI Responses 与 Anthropic Messages 只完成 Provider/Runtime 和 HTTP/SSE 矩阵，没有真实 UI 证据；原生目录选择器仅有自动化装配测试。用户确认网关同时支持三种协议，并已在 Linux 实机完成目录选择器交互。
- **变更内容**：在同一隔离真实环境中，通过设置页分别新增 OpenAI Responses 和 Anthropic Messages Provider，使用同一网关完成模型发现、选择、保存、真实对话和刷新恢复。两种协议均返回 `OK`，页面显示运行完成；保存引导和错误配置跳转沿用上一轮修复，无协议特定改动。
- **验证**：OpenAI Responses 与 Anthropic Messages 的 UI 配置、模型发现、模型选择、真实对话和刷新恢复均通过；此前 OpenAI Chat 已通过，因此三种协议的真实 UI 主链路全部覆盖。Linux 原生目录选择器由用户实机验证通过；macOS/Windows 分支仍需对应平台验证。
- **未验证项**：真实外部网络/浏览器工具的安全授权与副作用、macOS/Windows 原生目录选择器、Reasoning 上游能力仍未覆盖。
- **关联链接**：[验收手册](../../runbooks/agent-workbench-acceptance.md)、[项目路线图](../../roadmap.md)。

## 2026-12-08 — 真实用户 UX 验收与失败反馈修复

- **类型**：缺陷修复 / 用户体验 / 浏览器验收
- **状态或版本**：真实用户主路径与失败反馈已验证；Provider 保存引导、运行错误详情和配置跳转已落地
- **背景与原因**：此前验收以脚本和 fake-runtime 浏览器为主，没有完整覆盖用户在 UI 配置 key、选择模型并发起真实对话的路径。真实错误密钥下后端已返回 `Error code: 401 - Invalid API key`，但前端只显示“失败”，没有渲染 `run.error`；Provider 保存后回到空详情且没有成功/下一步反馈。错误配置入口还需要由应用路由显式处理，保证真实点击能进入设置页。
- **变更内容**：RunTrace 在失败/中断时展示持久化错误详情、排查建议和“检查模型服务配置”按钮，经 ConversationStream 接入 App 的设置路由。Provider 保存成功后保留当前服务详情，展示“已保存，可返回对话并选择模型”的状态和返回按钮。fake runtime 增加明确的“模拟 Provider 401”触发词，补确定性的失败展示 E2E；保存引导和错误入口同时增加组件测试。
- **影响模块**：app/frontend、app/backend fake runtime、docs；无生产 API、数据库或密钥存储契约变化。
- **兼容性**：成功运行、审批和归档行为不变；仅补充错误展示与保存反馈，不回显密钥。
- **验证**：在隔离数据根和真实 Octop 上手动完成 UI 配置、模型发现/选择、成功对话、错误密钥 401、保存引导、长输出取消、刷新恢复、真实 write_file 审批和会话归档/恢复。错误页显示 401 原因并可进入 Provider 设置。后端 227 项、前端 118 项、浏览器 E2E 23 项通过（1 项按设计跳过），TypeScript、Vite 构建、Ruff 通过。
- **未验证项**：浏览器 UI 的 OpenAI Responses/Anthropic Messages 协议、真实外部网络/浏览器工具、原生目录选择器实机交互和 Reasoning 上游能力仍未覆盖；fake-runtime 的“模拟 Provider 401”只用于确定性回归，不替代真实错误密钥验证。
- **关联链接**：[RunTrace](../../../app/frontend/src/features/conversation/RunTrace.tsx)、[ProviderSettings](../../../app/frontend/src/features/provider/ProviderSettings.tsx)、[失败展示 E2E](../../../app/frontend/tests/e2e/workbench.spec.ts)、[验收手册](../../runbooks/agent-workbench-acceptance.md)。

## 2026-12-08 — 环境 Provider 修复与真实观测、归档 E2E 验收

- **类型**：缺陷修复 / 测试 / 文档
- **状态或版本**：真实环境 smoke 和 Langfuse 成功/取消验收通过；Reasoning S0 gate 仍未通过
- **背景与原因**：环境变量装配的 OpenAI 根路径 Base URL 没有像仓储 Provider 一样补 `/v1`，导致 `live_smoke.py` 在真实网关上抛出 `No generations found in stream`。观测 smoke 还存在两个验收风险：当前环境漏装可选 `langfuse` 依赖时 Host 会按设计降级，固定 session 又可能命中历史 trace；四条 E2E 仍假设手填目录弹窗和直接硬删除，未覆盖新目录选择器与归档契约。
- **变更内容**：环境 Provider 复用 `normalize_base_url`，只给 OpenAI 根路径补 `/v1`，保留已有 `/v1` 和自定义路径；`live_smoke.py` 增加直接运行所需的 `src` 导入路径。真实 Langfuse smoke 改用唯一 session 并强制断言 `observability_enabled=true`，新增 `live_langfuse_cancel.py` 覆盖首个正文增量后的取消、本地 cancelled、root trace 和 session。四条 E2E 改为 API 创建后执行 UI 重命名/切换/归档/永久删除，并校验用户目录保留；相关测试清理统一先归档再删除。
- **影响模块**：app/backend、app/frontend、docs；无 HTTP/DB 契约变化。
- **兼容性**：环境 Provider 与仓储 Provider 的 Base URL 语义一致，已有路径不变；无密钥、真实数据根或本地 `.env` 进入 Git。
- **验证**：后端 227 项、前端 117 项、浏览器 E2E 22 项通过（1 项按设计跳过），Ruff、TypeScript、Vite 构建通过。原始根路径配置下 `live_smoke.py` 返回正文、reasoning 和 usage；Langfuse 4.94.0 的成功与取消 smoke 均确认 `observability_enabled=true` 且唯一 session 的 root trace 入库，取消 root metadata 在 ClickHouse 中包含 operation/run/conversation/workspace。S0 实测 `ModelConfig` 无 `reasoning_level` 或扩展参数，OpenAI/Anthropic 构建结果的 `reasoning_effort` 均为 `None`，因此未接入对话级 8 档选择。
- **未验证项**：浏览器 UI 三协议、真实外部网络/浏览器工具、Zenity 实机交互和 macOS/Windows 原生选择器分支仍未覆盖。
- **关联链接**：[环境装配](../../../app/backend/src/runtime_adapter.py)、[取消 smoke](../../../app/backend/tests/live_langfuse_cancel.py)、[Langfuse Runbook](../../runbooks/langfuse-local.md)、[路线图](../../roadmap.md)。

## 2026-12-08 — Workspace/Conversation 归档与归档后永久删除

- **类型**：功能 / 数据结构 / 契约变更
- **状态或版本**：可用；0014 迁移、后端与前端回归通过
- **背景与原因**：正常列表中的“删除”实际执行硬删除，用户容易在不可恢复操作前误触；同时界面不应继续暴露 Agent Home、运行目录和名称输入等内部实现概念。需要把可恢复的归档与不可恢复的永久删除分开。
- **变更内容**：Workspace 与 Conversation 增加可空 archived_at；默认列表和 Bootstrap 只返回活跃项，新增 GET /api/workbench/archive 聚合归档视图；新增工作区/会话 archive/unarchive 动作；DELETE 只允许已归档对象，未归档返回 409；归档会话禁止创建新 Run，活动 Run 时禁止归档；最后一个活跃工作区不可归档。永久删除工作区会清理内部 Agent Home（含 checkpoint）并保留用户 Workspace 目录及其文件，且不依赖 Provider 凭据或已加载 runtime；会话永久删除在 runtime 未加载时直接按 LangGraph Saver 契约清理磁盘 checkpoint。左栏菜单改为“归档工作区/归档会话”，独立“已归档”入口提供恢复和永久删除；删除弹窗只保留风险警告，不要求输入名称，不出现 Agent Home、运行目录或默认专家。
- **影响模块**：app/backend、app/frontend、packages/contracts、packages/typescript、docs。
- **兼容性**：DTO 和数据库为 additive 扩展；默认列表不再包含归档项，DELETE 从不设防变为“必须已归档”，属于有意的行为收紧。旧前端若仍直接调用 DELETE 会收到 409，需要先 archive。
- **迁移与回滚**：新增 0014 迁移，只增加可空列与索引，可安全降级回 0013；归档状态不需要数据回填。
- **验证**：后端全量 223 项、前端全量 117 项、TypeScript、Vite 生产构建、Ruff 与 OpenAPI/TypeScript 生成一致性通过；浏览器中已验证删除弹窗不再出现 Agent Home 或名称输入。
- **关联链接**：[ADR-0024](../../adr/0024-archive-and-permanent-delete.md)、[模块总览](overview.md)、[变更记录](../../changelog.md)。

## 2026-12-08 — 新建工作区改为宿主目录选择器

- **类型**：功能 / 界面 / 本地系统集成
- **状态或版本**：已实现并通过自动化验证；宿主原生对话框的实机交互待人工确认
- **背景与原因**：原“新建工作区”弹窗要求手工输入绝对路径，浏览器无法调用设备文件管理器，用户容易不知道路径或输入错误。工作区服务本身已经支持目录不存在时创建、名称默认取目录名，因此只需替换入口交互。
- **变更内容**：新增仅回环可用的 `POST /api/workbench/workspaces/pick`：后端调用宿主目录选择器，确认后由 `WorkspaceService.create` 按目录名立即创建并切换工作区，取消返回 204。Linux 使用 Zenity/KDialog（Tk 回退），macOS 使用 osascript，Windows 使用 PowerShell WinForms；选择器请求不受普通 API 的 60 秒超时约束。侧栏文件夹加号直接触发该流程，移除手填绝对路径弹窗；重命名、打开目录、查看路径和删除菜单保持不变。
- **影响模块**：`agent-workbench` 后端 Workspace/本地系统适配与 Web 侧栏；新增本地 API 路由，保留原有 `POST /workspaces` 供 API 客户端使用。
- **兼容性**：无数据库或存储迁移。新路由是增量契约，OpenAPI 与 TypeScript 已重生成；前端创建流程不再在创建前单独填写名称，创建后可用既有重命名菜单调整。
- **验证**：后端 218 项、前端 115 项、TypeScript、Vite 构建、Ruff 与文档检查通过。新增用例覆盖目录选择成功、取消不创建、选择器失败映射、选择接口超时豁免、Linux Zenity 参数与取消/错误分支，以及 App/侧栏从按钮直接创建并展示失败。
- **未验证项**：当前 Linux 环境只验证了选择器命令装配与接口逻辑，未实际操作 Zenity 对话框；macOS/Windows 分支未在对应平台执行。
- **关联链接**：[目录选择适配](../../../app/backend/src/system_open.py)、[工作区选择接口](../../../app/backend/src/api/routes/workspaces.py)、[侧栏](../../../app/frontend/src/app/Sidebar.tsx)、[回归测试](../../../app/backend/tests/test_system_open.py)。

## 2026-12-08 — 修复模型发现 500 与预设切换表单滞留

- **类型**：缺陷修复
- **状态或版本**：已修复并通过针对性测试与真实 Provider 验证
- **背景与原因**：用户配置 `https://api.codesonline.dev` 后点击“获取模型与能力”返回 500。复现确认上游 `/models` 已返回 200；实际根因是宿主设置 `ALL_PROXY=socks://127.0.0.1:7897`，httpx 在创建客户端时因不支持该代理方案抛出 `ValueError`，未被发现接口的异常映射捕获。另一个问题是 `ProviderForm` 只在首次挂载时读取 preset，切换 DeepSeek/MiniMax 等预设后标题更新但显示名、Base URL 和模型列表路径仍停留在上一份草稿。
- **变更内容**：模型发现客户端固定 `trust_env=False`，不继承宿主代理环境，并将客户端构造阶段的 `ValueError` 映射为可见的 `provider_discovery_failed`，不再返回纯文本 500；设置页按编辑目标或预设 ID 设置 `ProviderForm` key，切换预设时重建表单草稿与发现状态。
- **影响模块**：`agent-workbench` 后端 Provider 发现与设置页；不改变 Provider/模型契约、数据库或密钥存储。
- **兼容性**：Provider 配置与 API 字段不变；模型发现不再读取宿主的代理环境，需要代理访问上游的用户应改为本机可直连，显式代理配置留待后续需求。
- **验证**：新增前端回归测试覆盖“自定义→DeepSeek→MiniMax”字段切换；新增后端回归测试覆盖环境代理被忽略及客户端构造异常映射。Provider 相关前端 11 项、后端 29 项测试与 Ruff 通过；使用隔离后端和真实 `https://api.codesonline.dev/models` 调用返回 200，发现 `deepseek-v4-pro` 与 `deepseek-v4.1-flash`。
- **未验证项**：当前手动运行的后端进程不会热重载，验证使用临时 8001 端口完成，8000 端口需重启后生效；显式代理配置未实现。
- **关联链接**：[Provider 发现](../../../app/backend/src/providers.py)、[Provider 设置](../../../app/frontend/src/features/provider/ProviderSettings.tsx)、[前端回归测试](../../../app/frontend/src/features/provider/ProviderSettings.test.tsx)、[后端回归测试](../../../app/backend/tests/test_provider_model_capabilities.py)。

## 2026-12-08 — 全屏设置、供应商能力与双态 RunTrace

- **类型**：功能 / 契约 / 数据迁移 / 界面重构
- **状态或版本**：壳层、设置页、服务预设、模型能力元数据、RunTrace 已实现；对话级 8 档 Reasoning 仍受 Octop 运行时能力约束，未接入
- **变更内容**：
  - 新增 56px 一级导轨与全屏设置路由 `#/settings/providers`、`#/settings/appearance`；设置页只渲染模型与供应商、外观两个已实现入口。
  - 顶栏移除模型 chip 和主题按钮，中央只显示当前 Run 状态；模型仍在输入区和设置页；外观入口收进设置页。
  - Provider 预设从协议预设改为服务预设，新增 DeepSeek、MiniMax、Kimi、阿里云百炼、智谱 GLM、火山方舟、硅基流动及本地图标；预设锁定协议，自定义才显示协议选择。Provider 设置改为左侧服务列表、右侧详情/编辑器主从布局。
  - 0013 迁移为 `provider_models` 增加 `reasoning_levels`、`default_reasoning_level`、`metadata_sources`；模型发现支持 Reasoning 别名、默认值、逐字段来源与逐字段合并。
  - 新增 `GET /api/workbench/runs/{run_id}/trace`，从 `run_events` 聚合工具/审批/产物步骤；前端 RunTrace 运行中吸底、终态汇总上移到答复上方，历史 trace 可在刷新后读取。
  - 费用拿不到时不再展示金额或“费用未知”占位；顶栏只显示运行状态。
- **兼容性**：0013 只新增 nullable/带默认值的列，旧 `thinking:boolean` 保留；OpenAPI 与 TypeScript 已重生成。旧 Provider 抽屉组件保留但不再由 App 主路径使用。
- **验证**：前端 `pnpm typecheck`、Vitest 12 文件 111 项、`pnpm build` 通过；后端清空代理环境后 `uv run pytest` 209 项通过、Ruff 通过；浏览器 E2E 22 项通过、1 项按设计跳过（测试服务限流单独放宽，产品默认 240 次/分钟不变）；本地临时前后端完成设置页/服务预设/模型能力/RunTrace 人工视觉检查。补充真实网关验证：`openai-chat`、`openai-responses`、`anthropic-messages` 在 Provider/Runtime 层和 HTTP/SSE 层均返回正文与 usage；真实 `write_file` HITL approve 只写入一次、reject 不写；`live_smoke.py` 在两个可用模型上仍报 `ValueError: No generations found in stream`，未通过。
- **未验证项**：八档 Reasoning 的实机协议映射未通过 S0 gate；真实网关的 `live_smoke.py` 装配路径未通过；费用/计价字段仍未验证。
- **关联链接**：[前端设置页](../../../app/frontend/src/app/SettingsPage.tsx)、[RunTrace](../../../app/frontend/src/features/conversation/RunTrace.tsx)、[Provider 模型能力](../../../app/backend/src/providers.py)、[0013 迁移](../../../app/backend/migrations/versions/0013_provider_model_capabilities.py)、[spec](frontend-settings-provider-spec.md)。

## 2026-12-07 — 工作台前端重做：侧栏、检查器四页签、审批卡接管输入区、铃铛与明亮主题

- **类型**：功能 / 契约 / 界面重构
- **状态或版本**：前端改造已本地提交（`399e882`、`4531069`）
- **变更内容**：
  - 后端 `ConversationDTO` 新增 `pending_approval_kind`（`approval` / `question` / null），只在 `active_run_status=waiting_for_approval` 时由最新 pending 审批的 `kind` 推导；OpenAPI 快照与 `packages/typescript` 类型同步重生成。该字段是可选增量，旧客户端可忽略。
  - 侧栏重做：工作区范围下拉（当前工作区 / 全部工作区）、7 个状态 chips、搜索、时间/工作区/状态/不分组与最近更新/标题排序；行内只保留状态圆点、标题和时间；底部保留「本地运行信息 / 模型与密钥」。
  - 检查器改为运行状态卡常驻 + 产物 / 文件 / 运行 / 计划四页签；「文件」只汇总快照产物路径与当前审批涉及的路径，「计划」如实显示后端暂无计划数据。
  - 待确认 / 待回答时审批卡在 `composer-dock` 内接管输入框位置，不能用 Esc 跳过，也不提供「始终允许」；顶栏铃铛只做待处理提醒浮层，不做通知中心、不自动弹出。
  - 主题默认改为明亮（主色 `#4176E6`、近黑主按钮），深色改为 `data-theme="dark"` 覆盖并仍可切换；输入框/审批卡/错误提示强玻璃，运行卡/设置行/供应商卡轻玻璃，dock 保持 `position: sticky; bottom: 0`。
  - `App.tsx` 拆出 `Topbar`、`ComposerDock`，与 `Sidebar`、`InspectorPanel`、`PendingBell` 并列；样式表裁掉已无引用的旧侧栏与会话状态规则。
- **验证**：`pnpm --dir app/frontend typecheck` 与 `build`（tsc + Vite）通过；vitest 12 个文件 111 项通过（主题用例按新的明亮默认更新，未删除任何用例）；后端全量 pytest 套件通过（合并前 196 项；合并验收分支后 200 项）；浏览器 E2E 22 项通过、1 项按设计跳过；`pnpm generate:contracts` 重跑后产物无新增差异。
- **未验证项**：样式改动未经人工视觉验收；「文件」页签不包含工具事件里的路径（后端事件是否携带路径未证实）。
- **关联链接**：[模块总览](overview.md)、[侧栏视图逻辑](../../../app/frontend/src/app/sidebarView.ts)、[检查器](../../../app/frontend/src/features/conversation/InspectorPanel.tsx)、[审批卡](../../../app/frontend/src/features/conversation/ApprovalCard.tsx)、[铃铛](../../../app/frontend/src/app/PendingBell.tsx)、[样式表](../../../app/frontend/src/styles.css)。

## 2026-12-07 — HTTP/SSE 三协议与本地 Langfuse 验收

- **类型**：验收 / 可观测性 / 基础设施 / 缺陷发现
- **状态或版本**：HTTP/SSE 三协议通过；真实文件工具 HITL 通过；真实 OS 进程崩溃与多进程删除竞争通过；Langfuse 4.94.0 本地栈、session 与成功 Run metadata 通过
- **变更内容**：新增 `live_api_protocol_matrix.py` 覆盖 Provider API、Profile 绑定、Conversation/Run API、SSE、RunCoordinator 与 SQLite；新增 `live_langfuse_smoke.py` 和本地 Docker Langfuse compose/Runbook；修复 `RuntimeWorkspaceBackend` 未暴露虚拟根导致真实模型把文件写入嵌套 Agent Home 路径的问题；新增真实 OS 进程崩溃、HITL 重启和多进程删除竞争测试。
- **验证**：OpenAI Chat、OpenAI Responses、Anthropic Messages 均 `run.completed`，正文和 usage 正常；Langfuse 本地栈 health 正常，真实 Chat trace 可在 `/api/public/v2/observations` 查到，session 与 run/operation/conversation metadata 已在 ClickHouse `events_full` 确认。真实文件工具 approve 后 `workspace/approved.txt` 内容为 `APPROVED`，reject 不创建文件；approve/reject 的 Langfuse trace 和 session 均能查到；Langfuse host 不可达时本地 Run 仍成功，Provider 不可达时 Run 失败。子进程 `os._exit` 后启动恢复把 running/waiting_for_approval Run 标为 interrupted 并取消 pending Approval；两个 OS 进程同时删除同一 Workspace 保持幂等且最终不存在。
- **未验证项**：Langfuse 的取消真实上报矩阵未完成；真实外部网络/浏览器工具未在默认安全策略下授权验证。
- **关联链接**：[API 矩阵](../../../app/backend/tests/live_api_protocol_matrix.py)、[Langfuse smoke](../../../app/backend/tests/live_langfuse_smoke.py)、[Langfuse Runbook](../../runbooks/langfuse-local.md)、[工具 HITL 诊断](../../../app/backend/tests/live_tool_hitl_smoke.py)、[路线图](../../roadmap.md)。

## 2026-12-07 — Linux 复验、Provider/Runtime 三协议矩阵与 Secret Service 通过

- **类型**：验收 / 测试隔离 / 范围收敛 / 文档校正
- **状态或版本**：Linux 基础套件、Provider/Runtime 层三协议真实调用和 Linux Secret Service Keychain 往返通过
- **变更内容**：在 `app/` 产品根上重建 Linux 环境并复验核心套件；新增可复现的 `live_protocol_matrix.py`，用同一网关分别验证 OpenAI Chat、OpenAI Responses 与 Anthropic Messages 的 Provider/Runtime 装配；E2E 启动器固定使用临时文件 SecretStore，避免测试把 fake Provider key 写入开发者系统钥匙串；按当前范围移除 macOS 验收要求，CI 工作台矩阵收敛到 Linux/Windows，macOS 实现分支保留但不再承诺。
- **验证**：后端 195 项、CLI 21 项、公共契约 26 项、前端 82 项、浏览器 E2E 22 项通过（1 项按设计跳过）；Ruff、TypeScript、Vite 构建、文档一致性检查和 AST 边界检查通过。三协议矩阵均返回正文与 usage；该脚本绕过 HTTP/SSE、RunCoordinator 和前端，不冒充全链路验收。Keychain 往返后删除成功且无残留。
- **未验证项**：真实外部工具副作用、真实进程崩溃与多进程竞争、Langfuse 真实上报。
- **关联链接**：[SecretStore](../../../app/backend/src/secret_store.py)、[三协议脚本](../../../app/backend/tests/live_protocol_matrix.py)、[E2E 启动器](../../../app/scripts/run_backend_for_e2e.py)、[验收手册](../../runbooks/agent-workbench-acceptance.md)、[路线图](../../roadmap.md)。

## 2026-12-06 — 沉淀换设备验收与同类实现参考

- **类型**：文档 / 验收流程 / 架构参考
- **状态或版本**：Windows 已验证；其他设备需按手册重新执行
- **变更内容**：新增换设备验收手册，明确环境重建、完整命令、人工场景、失败分类和未验证边界；新增同类实现参考，提炼 Octop/DSH/ZCode 的可复用机制及升级重证项；路线图收敛为三协议、真实恢复、Keychain 和 Langfuse 四项后续验收。
- **关联链接**：[换设备验收手册](../../runbooks/agent-workbench-acceptance.md)、[同类实现参考](../../architecture/reference-implementations.md)、[工具链版本治理](../../architecture/toolchain-versioning.md)、[路线图](../../roadmap.md)。

## 2026-12-06 — 全链路实施与最终集成验收

- **类型**：集成验证 / 文档 / 敏感数据审计
- **状态或版本**：既定非后置实施序列全部完成
- **变更内容**：完成 G0/G1/G3a/G2/G3b、本地 API 安全、前端 F0–F4、app 产品根迁移、Eval、在线备份、Runtime/AST 边界、Provider SQLite/SecretStore 和默认关闭的 Langfuse；统一后端 Ruff 格式。
- **验证**：后端完整套件通过（3 个既有平台跳过）；CLI 21 项、contracts 26 项、前端 82 项、默认 Vite proxy Playwright 22 项通过；AST 边界、生成一致性、文档检查通过；新路径真实 deepseek-v4.1-flash smoke 返回正文与 usage，Run 快照 hash 64 位。
- **敏感审计**：真实 API key 精确匹配未进入 Git；扫描仅发现测试占位密钥。真实 .env 被忽略，保留在本机 app/backend。
- **未验证项**：macOS/Linux 原生 Keychain、真实 Langfuse 上报、真实外部工具副作用、真实进程崩溃与多进程竞争未验证；这些不写成通过承诺。
- **关联链接**：[模块总览](overview.md)、[变更记录](../../changelog.md)、[ADR 索引](../../adr/README.md)。

## 2026-12-06 — G4 默认关闭的 Langfuse 观测

- **类型**：可观测性 / 可选依赖 / 故障隔离
- **状态或版本**：Langfuse 已接入并默认关闭；未执行真实上报
- **变更内容**：新增 observability.py，复用 Octop LangfuseConfig/LangfuseTracer/CallbackHandler；Agent 创建时绑定回调，Run metadata 带 operation/run/conversation/workspace/config_hash/source/revision/langfuse_session_id，resume 复用同一身份；成功、异常、取消、HITL 与 close 均 flush 且故障降级。
- **影响模块**：Runtime、配置与 SecretStore；本地 JSONL 审计保持独立，无新增 HTTP DTO。
- **兼容性**：observability 是独立 dependency group，默认 langfuse_enabled=False，未开启不读凭据、不构造客户端；初始化/metadata/flush 失败不改变 Run 终态。
- **验证**：11 项专项覆盖默认零上报、Env/SecretStore、callback 绑定、metadata 对齐、成功/异常/取消/关闭 flush、初始化与 flush 故障、public/secret key 脱敏；完整后端和真实 smoke 通过，uv.lock 已刷新且未固定下载镜像。
- **未验证项**：未执行真实 Langfuse 上报或 OTel 平台验收。
- **关联链接**：[观测适配](../../../app/backend/src/observability.py)、[配置](../../../app/backend/src/config.py)、[测试](../../../app/backend/tests/test_langfuse_observability.py)、[ADR-0022](../../adr/0022-local-jsonl-langfuse-otel.md)。

## 2026-12-06 — G4 Provider SQLite 与独立 SecretStore

- **类型**：数据迁移 / 安全 / 凭据管理 / 契约
- **状态或版本**：Provider 权威配置已进入 Host SQLite；keyring 25.7.0 已锁定
- **背景与原因**：providers.yaml 缺少事务与外键，credentials.json 为明文回退，敏感 header 可泄露，未知模型元数据曾被伪造为 512K/128K。
- **变更内容**：0012 新增 provider_accounts/provider_models/provider_config_imports；启动导入校验、去重、备份 YAML、迁移 credentials 并验证 Profile/Conversation/Run 引用后写成功标记；新增 OS Keychain/原生后端、显式受限文件回退和开发 Env，敏感 header 只存引用；DTO 统一 secret_configured；未知 context/max_output/thinking/input 保持 0/null/[]，应用安全预算独立。
- **影响模块**：Provider 后端/设置页、Runtime、OpenAPI/TS 和 SecretStore；不改变三协议模型选择语义。
- **兼容性**：YAML/JSON 仅显式导入导出，失败保留原文件并阻止启动；不再使用 DB/YAML 双权威。SecretStore 文件回退具备 0600、进程锁、原子替换和备份，损坏/权限错误直接失败。
- **验证**：15 项 G4 专项及四种 SecretStore 状态 HTTP 回归通过；后端 184 项、前端 82 项、contracts 26 项、完整浏览器 22 项通过；Windows 原生钥匙串 set/get/delete 成功；真实 LLM smoke 通过；敏感扫描无明文密钥。
- **未验证项**：macOS/Linux 原生钥匙串仅 mock 探测；未在对应实机验证。
- **关联链接**：[0012 迁移](../../../app/backend/migrations/versions/0012_g4_provider_sqlite_secrets.py)、[SecretStore](../../../app/backend/src/secret_store.py)、[Provider 仓储](../../../app/backend/src/providers.py)、[Runbook](../../runbooks/agent-workbench.md)。

## 2026-12-06 — G4 Runtime 最小拆分与 AST 边界

- **类型**：重构 / 工程门禁 / 依赖治理
- **状态或版本**：Runtime 行为不变，ADR-0023 边界检查已接入 CLI 与 CI
- **变更内容**：runtime_adapter 保留 OctopRuntime/create_runtime 和兼容 re-export；FakeRuntime 移到 runtime_fake，Tool/Usage projectors 移到 runtime_events，RuntimeAdapter Protocol 移到 runtime_port；新增 architecture-policy.yaml 与 AST check_boundaries，检查绝对/相对/别名/深层 import 和公开入口。
- **影响模块**：app/backend、apps/cli、scripts、CI；Provider/HTTP/SSE 行为不变。
- **验证**：后端 161 passed、3 skipped，CLI 21 项与边界正反例通过；真实仓库扫描退出码 0，非法 app→services、packages→apps 和深层 import 被拒绝；Ruff 通过。
- **关联链接**：[架构策略](../../../architecture-policy.yaml)、[边界检查](../../../scripts/check_boundaries.py)、[Runtime Port](../../../app/backend/src/runtime_port.py)、[ADR-0023](../../adr/0023-app-services-packages-boundaries.md)。

## 2026-12-06 — G4 SQLite 在线备份与临时恢复

- **类型**：功能 / 数据可靠性 / 恢复验证
- **状态或版本**：Host DB 在线备份已验收；不宣称完整 Agent Home 备份
- **变更内容**：新增 SQLite Online Backup、manifest 自摘要与 artifact hash、WAL/schema 元数据、临时恢复 integrity/外键/关键表校验；支持显式 Octop checkpoint DB；活动 Run 只在副本中恢复为 interrupted。
- **兼容性**：备份目标与恢复目标已存在均拒绝；不覆盖生产 Host DB；不包含 memory、Artifact 文件或完整 Agent Home。
- **安全边界**：不复制 providers.yaml、credentials.json、.env、local-api-token 等旁路凭据；数据库内部内容按原样复制，备份目录仍属敏感数据。
- **验证**：11 项专项通过，完整后端 exit 0；覆盖运行中 Run、并发写、重复备份、损坏 DB/manifest、路径逃逸、密钥排除与显式 Octop checkpoint；源库 running 在副本变为 interrupted，源库不变。
- **关联链接**：[备份实现](../../../app/backend/src/backup.py)、[测试](../../../app/backend/tests/test_backup.py)、[数据库手册](../../runbooks/database-migrations.md)。

## 2026-12-06 — G4 确定性本地 Eval 基线

- **类型**：测试 / 评测 / 数据集版本
- **状态或版本**：独立本地 Eval 已验收；未接 Langfuse 或真实 LLM judge
- **变更内容**：新增 JSONL dataset header/case 校验、FakeEvalExecutor、11 个确定性 scorer、阈值 gate、规范化报告与 bad case 晋升；核心数据集覆盖模型切换、双 Workspace、审批/拒绝、取消、重连、Artifact、长上下文和提示注入。
- **兼容性**：重复执行报告字节一致，已有报告拒绝覆盖，bad case 生成新 dataset version 而不修改旧证据；不调用模型或网络。
- **验证**：11 项测试通过，核心 10/10，成本 0.0101、延迟 74ms、network_calls=0；socket 禁用时仍完成；Ruff 通过。
- **未验证项**：真实模型多次样本与 Langfuse Experiments 属后续观测接入，不以本 Fake 结果替代。
- **关联链接**：[Eval 实现](../../../app/backend/src/evaluations.py)、[核心数据集](../../../app/backend/tests/evals/core.jsonl)、[测试](../../../app/backend/tests/test_evaluations.py)。

## 2026-12-06 — 独占迁移到 app 产品根

- **类型**：目录与构建迁移；无功能行为变化
- **状态或版本**：app/frontend、app/backend、app/scripts 已成为唯一活跃源码位置
- **背景与原因**：apps/web 同时表示 Web 前端和完整产品，需按 ADR-0016/0023 分离产品根、后端和联合脚本，且不夹带功能修改。
- **变更内容**：使用 git mv 迁移 125 个 tracked 文件；更新 pnpm workspace/lock importer、CI 工作目录、CLI setup/dev/test、契约生成与静态资源/A2UI 根推算；Playwright 在 e2eEnv 前置项目 venv PATH，避免 Windows os.execv 改 PID 导致 teardown 挂起。正式文档、Runbook、README 与历史源码链接同步。
- **影响模块**：app、apps/cli、CI、生成链和文档；API、Schema、UI 与 Runtime 行为不变。
- **兼容性**：@syncore-ylx/web 包名不变；依赖按锁文件在新位置生成，未复制 node_modules/.venv/dist/运行数据；忽略的 .env 由 Lead 移至 app/backend，未进入 Git。
- **验证**：后端 139 passed、3 skipped；前端 typecheck、Vitest 81 项、build；CLI 15 项与入口；契约重复生成无 diff；文档检查通过；默认 proxy Playwright 22 passed、1 skipped、干净退出码 0；新路径真实 LLM smoke 返回 reasoning 9、正文 2 字符及 usage，快照 hash 64 位。
- **关联链接**：[前端](../../../app/frontend)、[后端](../../../app/backend)、[联合脚本](../../../app/scripts)、[ADR-0016](../../adr/0016-app-product-root.md)。

## 2026-12-06 — 前端 F3b/F4/F2b 恢复、真实审批、Artifact 与状态徽标

- **类型**：功能 / 缺陷修复 / 安全 / 可访问性 / 浏览器验收
- **状态或版本**：F3b、F4、F2b 已验收；默认 Vite proxy 全量通过
- **背景与原因**：run.reset 尚未消费，HITL 缺少完整动作和 respond，Artifact 裸链接无法携带本地 token，Workspace/A2UI 没有真实开关，侧栏缺少真实 Run 状态。
- **变更内容**：reset 按 conversation/run/stream/latest_seq 原子替换并支持 A2UI 重建，跳号强制快照恢复；审批展示脱敏参数/路径/风险/过期，支持 respond、expected_action_hash/interrupt_id、失败保留与防双击；Artifact 事件即时投影和授权 Blob 下载；token 内存单例/去重/单次 401 刷新；Workspace A2UI 真实 PATCH 和 renderer 禁用；ConversationRow 使用 active ?? latest 的八态 badge。
- **影响模块**：agent-workbench 前端、E2E fixtures 和浏览器证据；后端契约由各自切片提供。
- **兼容性**：token 不进入 URL/localStorage/日志；默认 E2E 走真实 Vite proxy，只有显式 SYNCORE_E2E_DIRECT_BACKEND=1 才允许诊断直连；没有重复安全网关。
- **验证**：TypeScript、Vitest 11 文件 81 项、Vite build 通过；默认 proxy 全量 Playwright 21 passed、1 skipped，workbench 7 项通过；无 token 401、合法 token 200，HITL/Blob/reset/badge 均覆盖。
- **视觉证据**：可信 1440×1000 dark 的 HITL、Artifact 和 A2UI disabled 截图，无 Before 宣称。
- **关联链接**：[会话 store](../../../app/frontend/src/app/conversationStore.ts)、[API client](../../../app/frontend/src/api/client.ts)、[状态行](../../../app/frontend/src/features/conversation/ConversationRow.tsx)、[E2E fixtures](../../../app/frontend/tests/e2e/fixtures.ts)。

## 2026-12-06 — Conversation 真实 Run 状态投影

- **类型**：功能 / 契约 / 查询优化
- **状态或版本**：F2b 后端已验收；前端 badge 待接入
- **变更内容**：ConversationDTO 增加 additive optional active_run_status/latest_run_status；活动 Run 与最近终态分别投影，活动不覆盖终态；列表、Bootstrap、snapshot、重命名和模型更新复用同一逻辑，批量查询避免 N+1。
- **兼容性**：无 Run 为 null，无数据库列变化；OpenAPI/TS 同步。
- **验证**：多 Workspace、无 Run、活动/待审批/失败/完成、活动优先、查询次数和删除清理通过；后端全量 exit 0，contracts 26 项、Ruff 通过。
- **关联链接**：[投影实现](../../../app/backend/src/store.py)、[投影测试](../../../app/backend/tests/test_conversation_run_projection.py)。

## 2026-12-06 — 本地 API token、Origin 与请求防护

- **类型**：安全 / 契约 / 中间件
- **状态或版本**：后端已验收；浏览器授权接入另行验收
- **背景与原因**：CORS 不是本机授权，原 API 仅凭回环部署无法阻止恶意 Host/Origin 或跨站写，Artifact 下载也需要统一授权通道。
- **变更内容**：新增 LocalApiSecurityMiddleware、数据根随机 token 原子创建/复用、X-Syncore-Token 常量时间校验、Host/peer/Origin 检查、请求体大小、滑动窗口速率与 handler 超时；GET local-token 采用 no-store，health 仅豁免 token；OpenAPI/TS 同步。
- **影响模块**：agent-workbench 后端、本地安全契约和测试；前端 token/Blob 消费在独立切片。
- **兼容性**：X-Syncore-Token 不进入 URL/日志/事件；SSE 豁免 handler 超时但保持授权；非 loopback bind_host 启动失败。
- **验证**：非 loopback、恶意 Host/Origin、无/错 token、合法 CORS、声明/分块超大请求、429、504、token 文件损坏与权限均有测试；后端 137 passed、3 skipped，contracts 25 项、Ruff、重复生成一致性通过。
- **未验证项**：Windows token ACL 仅尽力而为；浏览器代理接入由前端最终 E2E 证明。
- **关联链接**：[本地安全](../../../app/backend/src/local_security.py)、[启动装配](../../../app/backend/src/main.py)、[安全测试](../../../app/backend/tests/test_local_api_security.py)。

## 2026-12-06 — G3b 条件状态机、取消与删除恢复

- **类型**：缺陷修复 / 状态机 / 数据迁移 / 真实 checkpoint 验收
- **状态或版本**：G3b 已验收；全部 G0 strict xfail 已消除
- **背景与原因**：原状态可无条件覆盖，取消把 task.cancel 等同业务停止，删除 Host 记录前未确认 checkpoint 清理，Workspace 多 Conversation 失败会留下不可追踪状态。
- **变更内容**：新增 RUN_TRANSITIONS 与原子条件迁移；取消先 runtime.cancel 并有界等待，再兜底 Host task，未知工具副作用标 interrupted；Conversation/Workspace 删除先停止 Run、逐个调用 Octop adelete_thread，全部成功后才删 Host；0011 新增 WorkspaceRetentionRecord，Agent Home 保留可诊断；Approval 外键同步清理。
- **影响模块**：agent-workbench 后端、删除/恢复测试；公共 HTTP API 和契约无变化。
- **兼容性**：重复取消/重复终态幂等，非法迁移 Conflict；用户 Workspace 和 Artifact 文件不删除，元数据删除后下载 404。
- **验证**：G3b 22 项、完整后端 126 项通过，2 个既有跳过；真实 Octop 创建并删除实际 thread checkpoint、重复删除通过；模型前/流中/工具前/未知副作用/工具完成/HITL/Host close 均覆盖；Ruff、生成一致性、前端 typecheck 通过。
- **未验证项**：真实进程崩溃、多进程删除竞争、Windows 文件锁导致的 Agent Home 删除失败未做故障注入；真实外部 smoke 通过。
- **关联链接**：[状态迁移](../../../app/backend/src/store.py)、[Workspace 删除](../../../app/backend/src/workspaces.py)、[0011 迁移](../../../app/backend/migrations/versions/0011_g3b_deletion_retention.py)、[G3b 测试](../../../app/backend/tests/test_g3b_cancel_delete_recovery.py)。

## 2026-12-06 — 前端 F3a 会话隔离与 A2UI 稳定性

- **类型**：缺陷修复 / 前端状态所有权 / 测试基础设施
- **状态或版本**：F3a 已验收；run.reset 和 F4 未在本切片实现
- **背景与原因**：原 App 全局写入让迟到快照和旧 SSE 可覆盖新会话；A2UI 保留旧 action 闭包且任一错误隐藏全部 surface。E2E 还存在真实 .env 污染、系统临时目录 ACL 和恢复后陈旧错误断言。
- **变更内容**：新增按 conversation_id 隔离的 reducer/store，以 generation、requestId、streamToken/run_id 防迟到写入；run.interrupted 统一终态；StrictMode 首屏请求复用；A2UI 使用最新回调 ref、逐 surface 错误摘要和恢复。E2E 显式清空密钥、固定模型，Workspace 改用仓库内可写 .archify。
- **影响模块**：agent-workbench 前端、Vitest/Playwright；后端/公共契约无变化。
- **兼容性**：不改变 HTTP/SSE；恢复成功后清理错误，不保留陈旧提示。
- **验证**：旧实现 5 项稳定失败，修后 TypeScript、Vitest 56 项、Vite build 通过；独立受管服务下完整 Playwright 17 passed、1 skipped、0 failed。
- **视觉证据**：无回归风险布局变化，A2UI 仅错误摘要和回调时序，未生成 Before/After。
- **关联链接**：[会话 store](../../../app/frontend/src/app/conversationStore.ts)、[A2UI 组件](../../../app/frontend/src/features/a2ui/A2uiMessages.tsx)、[E2E 后端启动](../../../app/scripts/run_backend_for_e2e.py)。

## 2026-12-06 — G2b 真实工具、usage、Workspace Artifact 与条件化 A2UI

- **类型**：功能 / 数据迁移 / 契约 / 路径安全
- **状态或版本**：G2b 已验收；真实外部工具仍未调用
- **背景与原因**：旧 Adapter 丢弃 tool_call_chunk/tool_result/usage，Artifact Fake 与真实路径分属 Agent Home/Workspace，A2UI 无条件注入 prompt 和 parser。
- **变更内容**：新增 ToolEventProjector/UsageEventProjector，聚合分片参数、结算结果/错误/耗时并对 call_id 去重；0010 持久化 Run usage 与 A2UI 快照、Workspace 开关、Artifact root_kind/content_hash；新增 Artifact 路径归属、敏感过滤、SHA-256 和安全下载；Fake/真实统一 Workspace 写产物；A2UI 关闭时不注入 prompt 或创建 parser。
- **影响模块**：agent-workbench 后端、OpenAPI/TS、契约测试；前端设置与消费后续接入。
- **兼容性**：旧 Run usage 保持 NULL，旧 Artifact root_kind=agent_home；新真实产物 root_kind=workspace。文件捕获视图适配锁定 Octop 1.0.14 私有 _file_capture/_workspace，升级内核必须重新跑真实集成。
- **验证**：G2b 14 项通过；真实 Octop + 本地 mock Provider 完成 approved.txt → artifact.available → 快照 → 下载，hash 一致；并行/分片工具、无 usage、越界/UNC/符号链接/缺失和 1 MiB 流式下载通过。完整后端 104 项 exit 0，contracts 24 项、Ruff、生成一致性和前端 typecheck 通过。
- **真实外部 smoke**：普通流式调用新增 usage 事件，正文和快照保持正常；未触发外部真实工具副作用。
- **关联链接**：[Artifact 路径模块](../../../app/backend/src/artifacts.py)、[0010 迁移](../../../app/backend/migrations/versions/0010_g2b_tools_artifacts.py)、[G2b 测试](../../../app/backend/tests/test_g2b_tools_artifacts_a2ui.py)。

## 2026-12-06 — G2a 真实工具安全与 HITL

- **类型**：功能 / 安全 / 数据迁移 / 契约 / 真实运行时验收
- **状态或版本**：G2a 已验收；未声明 OS 级强沙箱
- **背景与原因**：原 Runtime 未显式配置安全策略，审批只有动作名且存内存；初版真实 DTO 脱敏但 Host DB 仍可能保存原始 request、密钥和正文。
- **变更内容**：新增统一 SecurityPolicy/工具白名单与敏感路径 deny；write/edit/delete 触发真实 interrupt；解析 request/action_requests，Approval 支持脱敏参数、路径、内容摘要、风险、过期、approve/reject/respond 与一次性领取；0008 保存动作快照，0009 清空早期潜在原值并取消不可安全恢复的 pending；修复 interrupt 提前关闭和恢复重复中断。
- **影响模块**：agent-workbench 后端、Approval OpenAPI/TS、真实本地集成测试；前端 F4 后续接入。
- **兼容性**：既有 approve/reject 保持，新增 respond/answer 和动作摘要字段；0009 为不可逆安全清理，downgrade 不恢复原值。
- **验证**：真实 HarnessAgentManager + 本地 mock Provider 验证 approve 前无文件且只写一次、reject 不写、respond 到达下一模型轮次、Workspace 越界/敏感路径拒绝、重启无 pending UI；SQLite 直接检查无 secret/原 request/正文。完整后端 87 passed、2 skipped、1 xfailed；contracts 23 项、OpenAPI/TS 生成一致性、Ruff 通过。
- **真实外部 smoke**：deepseek-v4.1-flash 返回 reasoning 5 个事件、正文 2 字符，快照 hash 64 位；未调用真实外部工具。
- **关联链接**：[安全与审批动作](../../../app/backend/src/approval_actions.py)、[0009 安全清理](../../../app/backend/migrations/versions/0009_approval_redaction.py)、[真实 HITL 测试](../../../app/backend/tests/test_g2a_security_hitl.py)。

## 2026-12-06 — G3a 事件事务、SSE reset 与 Approval 持久化

- **类型**：缺陷修复 / 数据迁移 / 契约 / 并发可靠性
- **状态或版本**：G3a 已验收；Workspace 删除仍是唯一 G3b strict xfail
- **背景与原因**：原 EventJournal 将序号分配和事件落库拆成两个事务，终态 buffered replay 会等待 live queue，慢订阅者 QueueFull 会使 Run 失败；Approval 仅存内存，无法一次性领取或重启对账。
- **变更内容**：统一 SQLite FK/WAL/busy_timeout；append_event 在单事务更新 Run.seq 并写持久事件，提交后才广播；durable/buffer/live 共用游标，终态立即结束；新增 run.reset 携带 reason/latest_seq/Host 完整快照；慢订阅者显式断开并支持 heartbeat；0007 新增 Approval 持久化、动作/配置摘要、一次性领取与重启 interrupted 对账，现有 Fake approve/reject 接入 DB。
- **影响模块**：agent-workbench 后端、0007 迁移、contracts、packages/typescript；前端 run.reset 消费在后续 F3b 验收。
- **兼容性**：既有事件名称和 envelope 不变，仅新增 run.reset；OpenAPI/HTTP API 无变化。缺口的 delta 不伪造补齐，客户端必须原子应用快照。
- **迁移与回滚**：0007 可 downgrade 删除 Approval 表；已有 0002 迁移补 foreign_key_check，运行库与 Alembic 使用同一 PRAGMA 配置。
- **验证**：完整后端 75 passed、2 skipped、1 xfailed；contracts 23 passed；Ruff、生成物重复一致性、TS 生成类型检查通过。100k delta 用时 91.860s，buffer 固定 256，最终 seq 100000，慢订阅者独立断开。
- **未验证项**：真实工具审批/参数绑定、取消/删除副作用和前端 reset 集成属于 G2/G3b/F3b。
- **关联链接**：[事件协调](../../../app/backend/src/coordinator.py)、[0007 迁移](../../../app/backend/migrations/versions/0007_approvals.py)、[RunEvent Schema](../../../packages/contracts/workbench/run-event.schema.json)、[契约历史](../contracts/history.md)。

## 2026-12-06 — 前端 F0/F1a/F2a 基线、可读性与 Workspace 导航

- **类型**：功能 / 界面 / 可访问性 / 测试证据
- **状态或版本**：F0、F1a、F2a 已验收；F3/F4 和整体品牌重做未实施
- **背景与原因**：原左栏缺少真实搜索，8–10px 元数据和部分主题 token 对比度不足；旧视觉证据数据场景不一致，不能作为可靠 Before/After。
- **变更内容**：新增 Workspace/Conversation 搜索、结果计数、Escape 清空、空状态和长标题两行省略；折叠状态迁移到 syncore-nav-collapsed-workspaces-v1，旧键与损坏数据安全回退；当前/活跃组保持展开，搜索时禁止折叠隐藏结果；提高明暗 token 对比度，统一可见元数据至少 11px，补焦点环、reduced-motion 和窄视口/200% zoom 等价布局。
- **影响模块**：agent-workbench 前端组件、样式、Vitest/Playwright；未修改 App 的 Run/SSE/HITL 流、后端、公共契约或依赖。
- **兼容性**：保留旧折叠键迁移；不支持的能力没有新增入口。
- **验证**：TypeScript、Vitest 9 文件 48 项、Vite build 通过；相关 Playwright 8/8、隔离视觉证据 1/1，无 unexpected/flaky；1024/1200/1440 无横向溢出，最小可见文字 11px，token 对比度最低 4.52:1。
- **视觉证据限制**：本次仅采用可信 After；旧 Before 与早期 After 数据不一致，已明确标为不可采用，不声称严格跨版本 Before/After。
- **关联链接**：[Sidebar](../../../app/frontend/src/app/Sidebar.tsx)、[视觉证据测试](../../../app/frontend/tests/e2e/visual-baseline.spec.ts)、[模块总览](overview.md)。

## 2026-12-06 — G1 Runtime 隔离、执行快照与真实装配

- **类型**：功能 / 缺陷修复 / 数据迁移 / 运行时验收
- **状态或版本**：G1 已验收；环境 OpenAI-compatible 真实 smoke 通过，其余协议与真实工具副作用待后续阶段
- **背景与原因**：原 Runtime 使用全局 agent_id，模型覆盖未可靠进入执行，Provider 变更全局 reset；初版快照又只落库而未驱动执行。真实 smoke 进一步发现环境 Provider ID 误查询仓储、Agent Home 内容与 Workspace backend root 冲突、UUID namespace 直接拼接 SQLite 表名三类装配缺陷。
- **变更内容**：单一 HarnessAgentManager 按 Profile 懒加载隔离 entries；ChatRequest 使用 provider/model 请求级覆盖；thinking 按 Octop 真实 ModelConfig 装配，变化时仅局部重建；Run 准入与配置变更使用同 profile 锁，Provider 活动引用返回 409；0006 持久化 workspace/runtime/provider/model/thinking/revision/config_hash；执行和 HITL resume 均从持久化快照重建 RuntimeRequest；新增 Host Workspace backend，私有 Skills 扫描为空，仅允许 Agent Home 指定上下文文件只读中转；Memory namespace 使用稳定带前缀哈希。
- **影响模块**：agent-workbench 后端、迁移与测试；公共 HTTP/SSE 契约未改变。
- **兼容性**：旧 0005 数据升级并回填 legacy 配置摘要；同 operation_id replay 不再准备当前 Provider；环境 Provider 与仓储 Provider 明确区分。
- **迁移与回滚**：0006 提供 downgrade，但回滚只应在保留旧字段兼容的版本内进行；旧 Run 摘要是回填证据，不伪造当时真实 hash。
- **验证**：完整后端 57 项基线以上全部通过（2 个平台跳过、3 个 G3 strict xfail）；G1 13 项、backend 私有路径与 namespace 回归通过；Ruff check/format 通过。真实 live smoke 使用本地 .env、临时数据目录和 deepseek-v4.1-flash，返回 1 个正文事件、2 个字符，快照 hash 64 位；未输出密钥或正文。
- **未验证项**：其他 Provider 协议、真实工具审批/副作用、checkpoint 删除与恢复仍在 G2/G3b；live smoke 不证明这些能力。
- **关联链接**：[Runtime 请求](../../../app/backend/src/runtime_request.py)、[0006 迁移](../../../app/backend/migrations/versions/0006_run_runtime_snapshot.py)、[live smoke](../../../app/backend/tests/live_smoke.py)、[模块总览](overview.md)。

## 2026-12-06 — 建立 G0 真实协议 fixture 与回归基线

- **类型**：测试 / 缺陷回归基线
- **状态或版本**：G0 已验收；四项生产缺陷仍由 strict xfail 明确登记，未宣称修复
- **背景与原因**：旧并发测试允许第二请求返回 202 或 409，且没有用例稳定复现 Provider 全局 reset、Workspace 删除未清理 runtime、SSE 终态重放悬挂和慢订阅者 QueueFull。
- **变更内容**：以本地合成 LangGraph 图驱动锁定 octop-harness 1.0.14 的 LangGraphProtocol，保存 31 条脱敏事件/异常记录与可重复生成脚本；补 Adapter 未知事件测试；第二活跃 Run 测试改用 asyncio.Event 和真实 ASGI 异步客户端，固定验证 running → 409 → cancel → cancelled；四项缺陷先记录红色证据，再以 strict xfail 关联 G1/G3。
- **影响模块**：agent-workbench 后端测试；没有生产代码、API、Schema、依赖或数据迁移变化。
- **兼容性**：现有接口不变；strict xfail 在对应缺陷修复后会强制要求移除标记，不允许静默 XPASS。
- **迁移与回滚**：无迁移；删除新增测试文件即可回退测试基线，但不得以此掩盖已确认缺陷。
- **验证**：fixture 连续两次生成 SHA256 均为 335bf9bc4401272c3371167e5a65d9fca97cde4f6a52a8ab45efbdbe911d4219；G0 Before 为 4 failed、2 passed，普通 After 为 3 passed、4 xfailed；Lead 使用 mise exec -- uv run --directory apps/web/backend --no-sync pytest -q 运行完整后端套件，退出码 0；Ruff check/format 通过。
- **未验证项**：真实外部 Provider、三协议网络调用和真实工具副作用不属于本地合成 fixture 的证明范围；Linux/macOS 本轮未运行。
- **关联链接**：[fixture 说明](../../../app/backend/tests/fixtures/octop/README.md)、[回归测试](../../../app/backend/tests/test_regression_baseline.py)、[模块总览](overview.md)。

## 2026-12-06 — 替代本地工作台关键架构决策

- **类型**：架构决策 / 文档
- **状态或版本**：目标决策已接受；代码与数据迁移尚未实施
- **背景与原因**：原 ADR 将完整产品绑定到 apps/web，以 AgentProfile 作为所有权中间层，并把 Provider YAML、默认 ELK、桌面的 Rust 数据层和始终启用 A2UI 固化为目标，与单本地用户、唯一 Python Host 和可恢复工作台方向不一致。
- **变更内容**：新增 ADR-0016 至 ADR-0023，分别确定 app 产品根、Workspace → Conversation → Run、按 Workspace 派生 runtime 目录、Provider Host SQLite、条件化 A2UI 与混合事件、桌面前端复用 + Python sidecar、本地 JSONL/Langfuse/可选 OTel，以及 app/apps/services/packages 边界；旧 ADR 保留历史并完成双向替代链接。
- **影响模块**：agent-workbench、desktop、observability、repository 文档；当前没有生产代码、契约或数据库行为变化。
- **兼容性**：目标变化不等于立即破坏现有 API；Conversation 归属、Provider 配置和目录迁移必须分别采用兼容窗口、备份与可回滚步骤。
- **迁移与回滚**：本阶段只修改文档；代码迁移仍按 ADR 和后续独立切片执行。
- **验证**：mise exec -- python scripts/check_docs.py 通过；未运行 runtime 测试，因为本条仅登记决策。
- **关联链接**：[ADR 索引](../../adr/README.md)、[模块总览](overview.md)、[变更记录](../../changelog.md)。

## 2026-12-06 — 修复 Windows E2E webServer 收尾挂起

- **类型**：缺陷修复
- **状态或版本**：开发中；CI 三平台矩阵通过
- **背景与原因**：Windows CI 的 E2E 经常在 30–60 分钟上限处被取消，日志却显示 16 条测试已通过。定位发现测试本体约 1 分钟完成，随后 Playwright 关闭 webServer 时，前端脚本派生的 Vite 子进程和后端 PATH `python` launcher 派生的 uvicorn 子进程继续持有 stdio，teardown 等待 `close` 事件直到作业超时。多一层子进程是根因；提高作业上限只会延后取消。
- **变更内容**：`run_frontend_for_e2e.mjs` 改为同进程调用 Vite `createServer`，不再 spawn 子进程；`playwright.config.ts` 将后端命令固定到 `apps/web/backend/.venv` 解释器，避免 PATH launcher；E2E 步骤设 10 分钟超时并保留 list/JSON 报告与 artifact，作业总上限恢复 30 分钟。
- **影响模块**：`web` 浏览器 E2E 配置与本地启动脚本、CI、`docs`。
- **兼容性**：无接口、契约或数据变化；本地仍可直接运行 `node scripts/run_frontend_for_e2e.mjs`。
- **迁移与回滚**：无迁移；回滚本条提交即可恢复旧的子进程启动方式。
- **验证**：Windows CI 的 16 条 E2E 通过，耗时 1.2 分钟；两条 webServer 均在约 90–130ms 内 `Terminated`；Linux/macOS/Windows 三平台矩阵全绿；后端、Web、契约与 CLI 检查通过。
- **关联链接**：[模块总览](overview.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — 修复 Windows 平台断言与后端排版

- **类型**：缺陷修复
- **状态或版本**：开发中；CI 三平台矩阵通过
- **背景与原因**：M1 合并到 `main` 前，CI 的 `ruff format --check` 在三平台同时失败（17 个后端文件未按锁定的 ruff 0.17.6 排版），后续步骤全部被跳过，Windows 平台的 pytest 从未真正执行。修复排版后，Windows 暴露出 3 个平台相关失败：两处直接断言 POSIX 权限位（`0o600`/`0o700`），一处断言 `root_path` 以 `/workspace` 结尾。根因是测试假设了 POSIX 文件权限位与路径分隔符，而 Windows 的文件权限由 NTFS ACL 决定、路径分隔符为 `\`。排版修复后浏览器 E2E 首次在 Windows 上执行，又暴露两处 POSIX 假设并导致该步骤长时间挂起：E2E 用例硬编码 `/tmp` 工作区路径（Windows 无该路径），前端启动脚本以 `shell: false` 调用 `pnpm`（Windows 下 `pnpm` 是 `.cmd` 包装，无法直接 spawn）。首轮修复改用 `pnpm.cmd` 仍失败：Node 自 18.20.2 起出于安全原因拒绝以 `shell: false` 直接 spawn `.cmd`/`.bat`，抛 `EINVAL`，前端 webServer 无法启动，Playwright 随后长时间空等直至运行被取消。最终改为用当前 Node 解释器直接执行 `vite/bin/vite.js` 后，Windows 上 E2E 得以实际运行，暴露出最后一处问题：三处「等待运行终态」的断言沿用 Playwright 默认 5 秒超时，而运行完成依赖 `run.completed` 事件后异步刷新快照，Windows runner 上耗时超过 5 秒即判定失败。同仓库 `management.spec.ts` 早已使用 `timeout: 15000`，此处属遗漏，已统一补齐。
- **变更内容**：后端 17 个文件按 ruff 0.17.6 归一排版（纯排版，AST 逐文件比对无变化）；权限位断言拆分为 POSIX 专用测试（`test_configure_logging_restricts_permissions_on_posix`、`test_provider_credential_file_is_owner_only_on_posix`）并在 Windows 显式跳过，内容类断言在全部平台保留；`root_path` 断言改用 `Path(...).parts[-1]` 跨平台比较；E2E 工作区路径改用 `os.tmpdir()` + `path.join()`；前端启动脚本不再经由 pnpm 或 `.cmd`，改为用当前 Node 解释器直接执行 `vite/bin/vite.js`，并保留 `error` 事件处理，使启动失败可立即报错而非静默挂起；`m1-workbench.spec.ts` 与 `workbench.spec.ts` 中等待运行终态和重新连接的断言统一补上 `timeout: 15000`，与仓库既有写法一致。
- **影响模块**：`web` 后端测试、浏览器 E2E 用例与本地 E2E 脚本、`docs`。
- **兼容性**：无接口、契约或数据变化；不降低 POSIX 平台的检查强度，Windows 上由跳过原因说明差异来源。
- **迁移与回滚**：无迁移；回滚本条提交即可恢复原断言。
- **验证**：Linux 本地 ruff check/format、后端 43 项、公共契约 22 项、TypeScript 与前端 42 项测试通过，16 条浏览器 E2E 通过；前端启动脚本已在 Windows 本机验证（vite 启动成功、首页返回 200）；Windows CI 上 E2E 已实际执行（修复前 15 通过 1 失败），完整三平台矩阵由 CI `windows-latest` 复验。
- **关联链接**：[模块总览](overview.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — M1 每日可用工作台前端

- **类型**：功能 / 界面 / 可访问性
- **状态或版本**：可用；fake runtime 与真实 Provider 单轮 Smoke 通过，浏览器 E2E 通过
- **背景与原因**：M1 后端已提供会话级模型、上下文用量和目录 reveal，但前端仍有 Dialog 定位错误、固定三栏、旧 Profile 模型绑定、只读路径对话框和未重做的对话阅读区。
- **变更内容**：Dialog 与 Provider 设置改为 body portal，新增共享焦点陷阱/滚动锁/Escape/焦点恢复；三栏支持拖拽、方向键、Home/End、双击复位、收起/展开和 localStorage；模型/思考改为 PATCH 当前 Conversation 并就地更新 snapshot；新增 context-usage 面板和 reveal 调用，失败回退到可复制路径；对话区改为用户右对齐、助手左对齐、同角色分组、时间/复制、Markdown/代码块和独立 reasoning 面板；A2UI 为空时不再显示加载占位；E2E 支持隔离端口启动 fake runtime。验收时移除新建工作区对 `deepseek-chat` 的硬编码提示，改为主对话输入区选择模型。
- **影响模块**：`web` 前端、Playwright 配置与本地 E2E 脚本、`docs`。
- **兼容性**：不新增 HTTP 契约，消费已落地的 M1 接口；模型空值仍回退默认专家，活动 Run 切换仍由后端 409 拒绝。新增 localStorage 键 `syncore-workbench-layout`；旧键和旧数据不需要迁移。E2E 端口环境变量默认值保持 8000/5173。
- **迁移与回滚**：无数据库迁移；回滚前端代码即可恢复旧布局，Conversation 的模型覆盖字段由既有 0005 保留。
- **验证**：Web 42 项、后端 41 项、公共契约 22 项测试和 16 条浏览器 E2E 通过；TypeScript、Vite 构建、1024/1200/1440 布局、弹窗居中、拖拽/键盘/复位/收起、会话模型隔离、context unknown、首 token 等待态、SSE 中断恢复、reveal 失败回退均验证；后端覆盖 Provider 401、超时、空响应和 SSE 断连后按 seq 续订。深浅截图见本地 `.archify/workbench-after/`。2026-12-04 另用临时会话对 `moss/deepseek-flash` 做真实 smoke：24.78s 完成，收到 98 个正文增量，context usage 19,971/524,288（reasoning_tokens 250，但上游未发 reasoning 增量）；临时会话已删除。
- **关联链接**：[模块总览](overview.md)、[使用手册](../../runbooks/agent-workbench.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — M1 后端基础：会话级模型、上下文与目录打开

- **类型**：功能 / 契约 / 迁移
- **状态或版本**：开发中；后端和契约测试通过，前端 M1 待完成
- **背景与原因**：模型选择仍是 workspace 级默认专家，上下文用量不可见，工作区按钮只能复制路径。M1 需要把选择下沉到会话，并为前端提供真实上下文与本地目录能力。
- **变更内容**：新增 0005 迁移（`conversations.provider_id/model/thinking`）；新增会话模型 PATCH、上下文用量 GET、Workspace reveal POST；coordinator 使用会话覆盖生成 detached profile；新增 context usage 和 reveal 测试。
- **影响模块**：`web/backend`、`contracts`、`packages/typescript`、`docs`。
- **兼容性**：会话字段为空时回退默认专家；旧会话不变。Reveal 仅接受 loopback 和数据库中的 Workspace 路径，拒绝任意路径和 shell。
- **迁移与回滚**：0005 已验证降级到 0004 再升级。
- **验证**：后端 37 项、公共契约 22 项；Ruff 通过。前端 M1 和 E2E 待完成。
- **关联链接**：[使用手册](../../runbooks/agent-workbench.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — 主对话直接选择模型与思考开关

- **类型**：功能 / 界面 / 数据迁移
- **状态或版本**：开发中；主对话模型选择、Provider 设置解耦和 thinking 开关已通过 fake/契约测试，真实模型调用待用户验收
- **背景与原因**：模型选择被放在 Provider 设置里，主对话只能看顶部模型名；Provider 设置还显示隐藏的默认专家。用户需要像 DSH/Codex 一样在输入区直接切换全局模型。
- **变更内容**：Bootstrap 返回全局 Provider/模型表；输入区增加模型选择器（Provider 分组、搜索、当前项）和思考开关（自动/开启/关闭）；选择模型通过隐藏的默认专家 Profile 持久化，不展示 Profile 身份；Provider 设置移除“当前专家绑定”、绑定按钮和专家名，只管理服务、密钥与模型目录；模型元数据新增 thinking 和默认 token 上限（512K/128K），0004 迁移和 Profile thinking 字段已接通；无 Provider 时界面显示“未选择模型”并禁用发送；octop reasoning 事件以 `message.reasoning` 流入前端思考面板，并记录首个增量耗时。
- **影响模块**：`web`、`contracts`、`packages/typescript`、`docs`。
- **兼容性**：Bootstrap 增加 `providers`；ProfileDTO/ProviderModelDTO 增加 `thinking`；旧 Provider 自动补 `thinking=null`。octop-harness 只提供布尔 thinking，没有 low/medium/high 分级，界面不伪造强度。
- **迁移与回滚**：0004 增加 `agent_profiles.thinking`；已验证降级到 0003 再升级。
- **验证**：后端 36 项、公共契约 22 项、Web 28 项测试和 11 条浏览器 E2E 通过；Ruff、TypeScript、Vite 构建、UI/文档检查通过。真实上游 `z1rry.cyou` 的 `/v1/models` 只返回 ID，首个响应约 9.6s、推理增量约 22 个、最终文本仅 1 个增量，属于上游/模型行为。
- **关联链接**：[ADR-0014](../../adr/0014-provider-model-configuration.md)、[使用手册](../../runbooks/agent-workbench.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — 完成 Workspace/Conversation 管理与 Provider 配置

- **类型**：功能 / 契约 / 界面
- **状态或版本**：开发中；fake runtime 与本地假 Provider 验收通过，真实模型待验证
- **背景与原因**：左栏只能分组和新建会话，无法创建、切换、重命名或删除 Workspace，也无法处理 Conversation 标题与删除；Provider 仍只依赖环境变量，用户无法在界面配置服务、密钥和模型。
- **变更内容**：新增 Workspace/Conversation/Provider 应用服务与 0003 迁移；Workspace 创建自动播种默认专家，删除拒绝当前/唯一/活动 Run，级联应用读模型且永不删除用户目录；Conversation 手动标题不再被首次 Run 覆盖，删除级联消息/Run/A2UI/Artifact 元数据；Provider 支持预设、三协议、密钥只写、模型发现、手工元数据与专家绑定；左栏接入管理菜单、确认对话框、Provider 设置抽屉和“新的会话”空工作区恢复。
- **影响模块**：`web`、`contracts`、`packages/typescript`、`docs`。
- **兼容性**：Bootstrap/Provider/Profile/Conversation DTO 增加字段，前端已同步；`providers.yaml` 与 `credentials.json` 是新运行数据；删除 Workspace 不删除其目录，删除 Agent Home 需显式勾选。历史 Conversation `title_source` 回填为 `auto`。
- **迁移与回滚**：0003 增加 `agent_profiles.provider_id` 与 `conversations.title_source`；已验证降级到 0002 再升级。旧 `0001_initial` 与真实 `.var/agent` 副本迁移仍通过。
- **验证**：后端 36 项、公共契约 22 项、Web 28 项、CLI 15 项测试和 11 条浏览器 E2E 通过；Ruff、TypeScript、Vite 构建、UI/文档检查通过；Provider 深浅截图见本地 `.archify/workbench-after/provider-*.png`。真实 Provider 网络调用、系统凭据库、Linux CI 未验证。
- **后续补充**：backend 应用日志改为 `logs/workbench.jsonl` 结构化 JSONL，HTTP 传播 request/trace ID，Run 关联 operation/conversation/run ID；octop-harness 以 `file_logging=False` 复用宿主 handler。
- **关联链接**：[ADR-0013](../../adr/0013-workspace-profile-agent-home.md)、[ADR-0014](../../adr/0014-provider-model-configuration.md)、[使用手册](../../runbooks/agent-workbench.md)、[变更记录](../../changelog.md)。

## 2026-12-04 — 落地 Workspace 左栏与本地数据根

- **类型**：功能 / 数据结构 / 迁移
- **状态或版本**：开发中；fake runtime 与旧库迁移验收通过，真实模型待验证
- **背景与原因**：P0 使用仓库内 `.var/agent`、单一默认 Profile 与扁平会话列表，无法表达每个 Workspace 的独立专家、记忆和目录归属。
- **变更内容**：数据根改为 `~/.syncore-ylx`；新增 Workspace 表与默认专家 `workspace_id/kind/agent_home`；Bootstrap 返回 `workspaces` 和 `current_workspace_id`，Conversation 派生 `workspace_id`，创建会话支持显式或当前 Workspace；左栏改为 Workspace 手风琴、当前项、空状态、折叠记忆和只读本地运行信息块；新增 0002 迁移与显式旧数据迁移脚本。
- **影响模块**：`web`、`contracts`、`packages/typescript`、`scripts`、`docs`。
- **兼容性**：Profile 不再全局唯一名称，改为每个 Workspace 唯一默认专家；模型只在创建时播种，启动不覆盖数据库值；Bootstrap 与 Conversation DTO 增加必填字段，前端已同步。旧 `.var/agent` 不自动扫描，目标非空时迁移脚本拒绝覆盖。
- **迁移与回滚**：0001 显式旧结构，0002 回填 Workspace 并重建 Profile 表；已验证新库、0001 旧库、真实 `.var/agent` 副本以及 0002 降级后再升级。运行数据与备份恢复仍以数据根和 Agent Home 为整体，不用 Git 回滚替代。
- **验证**：后端 21 项、公共契约 22 项、Web 12 项测试，Ruff、TypeScript、Vite 构建、8 条浏览器 E2E、文档与 UI 检查通过；深浅主题截图见本地 `.archify/workbench-after/`。本轮不包含移动端适配。DeepSeek 真实模型、Linux CI 与其他操作系统未验证。
- **关联链接**：[ADR-0012](../../adr/0012-local-data-root.md)、[ADR-0013](../../adr/0013-workspace-profile-agent-home.md)、[使用手册](../../runbooks/agent-workbench.md)、[变更记录](../../changelog.md)。

## 2026-12-03 — 实现本地工作台 P0 垂直切片

- **类型**：功能
- **状态或版本**：开发中；fake runtime 验收通过，真实模型待验证
- **背景与原因**：将既定工作台目标设计转为可安装、可运行、可恢复的真实应用。
- **变更内容**：实现 FastAPI/SQLite Run 后端、octop/A2UI 适配器、HTTP/SSE 契约、双主题 React 工作台、受信表格、HITL、Artifact、快照恢复及 CLI 编排。
- **影响模块**：`web`、`contracts`、`cli`、`packages/typescript`、CI 与 Runbook。
- **兼容性**：新增 v1 HTTP/SSE 和 A2UI Catalog；无旧数据迁移。快照增加强类型 pending approval，解决重连恢复与草稿重复。
- **迁移与回滚**：Alembic 初始迁移；运行数据位于 `.var/agent`，不使用 Git 回滚替代恢复。
- **验证**：后端 16、公共契约 22、Web 6、CLI 15 项测试通过；Ruff、构建、5 条功能 E2E 与明暗/移动/HITL/A2UI 视觉证据通过。DeepSeek 真实模型与 Linux CI 待执行。
- **关联链接**：`apps/web`、`packages/contracts/workbench`、`docs/runbooks/agent-workbench.md`。

## 2026-12-03 — 明确 apps/web 联合交付边界

- **类型**：重构
- **状态或版本**：规划
- **背景与原因**：本地后端需要与 Web 作为同一应用交付，初始 `services/api` 目录决策会混淆本地应用与未来平台服务的生命周期；现有 `apps/web` 骨架可直接改造，无需新增并列应用。
- **变更内容**：后端改为 `apps/web/backend`，前端继续位于 `apps/web/src`；后端源码根为 `apps/web/backend/src`，以扁平模块为主，`api/` 作为职责明确的 HTTP/SSE 入口包，不再预设 `agent_workbench` 包。
- **影响模块**：`web`、`contracts`、未来 `ylx CLI` 编排；`api` 不再属于当前工作台的依赖。
- **兼容性**：尚无工作台代码或数据，无实现迁移；ADR-0009 由 ADR-0011 替代，其余 runtime 与 A2UI 原则保持不变。
- **迁移与回滚**：仅调整目标路径，无数据迁移或回滚要求。
- **验证**：路径与 ADR 双向链接通过 `python3 scripts/check_docs.py` 检查；工程安装、构建和联合启动尚未验证。
- **关联链接**：[ADR-0011](../../adr/0011-apps-web-local-workbench.md)。

## 2026-12-03 — 建立本地 Agent 工作台目标设计

- **类型**：功能
- **状态或版本**：规划
- **背景与原因**：项目当前优先实现单本地用户的工作台，需要在不引入云端、用户体系和桌面发布复杂度的前提下，明确 runtime、Web、A2UI 与本地数据的整体结构。
- **变更内容**：确定 FastAPI 进程内嵌 octop-harness、AgentProfile/Conversation/Run 模型、Run 状态机、HTTP + SSE、A2UI v1.0、应用读模型与 runtime 状态分离，以及首个隔离 workspace 垂直切片。
- **影响模块**：`web`、`api`、`contracts`、未来 `ylx CLI` 编排；暂不改变其他模块的实现状态。
- **兼容性**：新增目标设计，无既有工作台接口或数据需要迁移。
- **迁移与回滚**：尚无实现和数据；后续首个真实 Schema 与 runtime 版本升级必须分别提供迁移与恢复说明。
- **验证**：已审阅 octop-harness 与 A2UI 上游源码/文档；Python 3.13 核心依赖组合解析通过；`python3 scripts/check_docs.py` 通过。安装、构建、真实模型、A2UI 端到端与重启恢复尚未验证。
- **关联链接**：[ADR-0009](../../adr/0009-local-workbench-octop-runtime.md)、[ADR-0010](../../adr/0010-a2ui-over-http-sse.md)、[工具链版本治理](../../architecture/toolchain-versioning.md)。
