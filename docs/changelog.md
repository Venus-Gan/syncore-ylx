# 项目级变更记录

本文件只记录跨模块变更、版本发布、重大架构调整和全局兼容性变化。单模块详情保存在对应 `docs/history/<module-id>/`，此处提供摘要与链接，避免重复维护。

## 2026-12-21 — H4 首批可靠性基线合并

- PR #31 已合并到 main，包含统一执行身份、有界写入、副作用对账、显式恢复、持久 Queue、停止控制、RunBudget 和离线所有者备份。合并前第三轮 CI 7/7 通过，详见[当前状态与验证边界](status.md)。生产迁移与部署未执行，H4 阶段仍开放。

## 2026-12-21 — H4 RunBudget 读模型

- [工作台](history/agent-workbench/2026-12.md)新增跨 Attempt 的调用/token 预算预占、去重结算与[只读预算投影](contracts/README.md#run-预算读模型)。RunDTO/RunTraceDTO 增加可选 `budget`，OpenAPI 与 TypeScript 同步生成；旧客户端可忽略，SSE 和数据库表结构不变。

## 2026-12-16 — H4 中断与取消

- [工作台](history/agent-workbench/2026-12.md)增加按 Attempt 停止和等待资源结算的 [HTTP 接口与生成类型](contracts/README.md#工作台中断与取消)。Web 取消绑定所见 Attempt。无体 Cancel 和 Retry 仅兼容首次执行，其余返回 409。控制操作独立判重，回执可跨重启重放，写入不可用时返回 503。先升级 Host，沿用 0037。

## 2026-12-16 — H4 持久 Queue

- [工作台](history/agent-workbench/2026-12.md)新增[会话控制输入](contracts/README.md#会话控制输入)及生成类型。先升级 Host 至 [0037](runbooks/0037-persistent-queue.md)，再启用客户端排队。存在回执时禁止直接降级。
- 新增 Steer 能力预读和逐条确认保留队首。修复终态广播后普通 Run 插队及跨 Run、Queue、Steer 的操作 ID 冲突，沿用 0037 表结构。

## 2026-12-16 — H4 显式恢复

- [工作台](history/agent-workbench/2026-12.md)支持从已验证的审批断点显式恢复，保留旧 Attempt，重新请求授权。升级至 [0035](runbooks/0035-resume-checkpoint.md) 后可记录新证据。新增 [HTTP 接口](contracts/README.md#工作台显式恢复)与 TypeScript 类型，原 Retry 保持兼容。

## 2026-12-16 — H4 工作台审批兼容范围

- [工作台审批](contracts/README.md#工作台审批目标)在后续审批和 Retry 时需要明确目标，防止旧响应领取新动作。Web 已发送中断 ID 和动作摘要。文件写的 `tool.started` 改在实际放行时发布。详见[工作台历史](history/agent-workbench/2026-12.md)。

## 2026-12-16 — H4 Shell 逐项对账

- [工作台](history/agent-workbench/2026-12.md)通过 [0034](runbooks/0034-shell-side-effects.md) 记录每次放行和结果。[HTTP 契约](history/contracts/2026-12.md)增加按 Run 查看和单项结算，旧客户端无法用汇总入口清除未对账明细。修复放行前误报和退出结果丢失，生成类型覆盖对账冲突与校验错误。

## 2026-12-15 — H3 输出与编码证据修复

- [工作台](history/agent-workbench/2026-12.md)统一限制双流预览，在 RunTrace 展示 patch 摘要，并排除帮助与版本查询产生的假测试证据。[RunEvent v1](contracts/README.md#工作台执行事件)为 Host Shell 持久事件增加可选脱敏摘录，兼容旧回放。

## 2026-12-15 — H3-S6 B2 Agent Shell 工具与人类审批接线

- 新增默认关闭的 Agent `shell` 工具，模型参数统一经 ShellToolRequest.from_model_arguments；standing 可连续调用，升级通过 interrupt 暂停，只有携带 expected_action_hash 的真实人类 HTTP 决策才能 claim/cancel shell 审批并恢复执行。shell_approvals 复用既有 ApprovalDTO/SSE/UI，旧 Approval 兼容；工具结果只返回脱敏 preview、Artifact ID/摘要与稳定错误码。生产 bash/execute 与 shell allowlist 仍关闭，真实模型留给 #15。详见[B2 证据](work/h3/s6-b2-agent-tool.md)。

## 2026-12-15 — H3-S6 B1 Host Shell 与真实 standing sandbox

- 新增 HostShellExecutor，standing 命令从冻结快照/策略/ToolchainGrant 构造 ExecutionRequest 并走真实 bwrap；backend 工厂必须返回与冻结 manifest hash 一致的 grant，standing build/execute 统一校验 Store 上下文；approve/reject 仅由真实人类 UI/HTTP 决策调用、绑定同一 request/context/action_hash，execute 只消费 claimed 审批。git_write 仅单次开放 working_root/.git，普通 .git 仍只读，gitfile fail closed；取消/过期/篡改/上下文变化/二次消费在 spawn 前失败。按已定义模式脱敏的 command_display、env allowlist 和请求级短超时已纳入契约。
- 真实 jail 覆盖连续命令、Git 读写、Artifact/RunEvent 关联与越权输入；未接 Agent/模型，生产 bash/execute 白名单仍关闭。详见[B1 证据](work/h3/s6-b1-host-shell.md)。

## 2026-12-15 — H3-S6 阶段 A Shell 输入与一次性审批

- 新增最小 Shell 输入与独立的一次性升级审批：0032 `shell_approvals` 绑定精确命令摘要、cwd、scope、ExecutionSnapshot、policy、ToolchainGrant、Run/Attempt/tool_call 与 TTL；claim 和 spawn 前双重复核，篡改、过期、重复领取、终态 Run 和上下文变化拒绝。
- network/danger 不可升级，git_write 需显式策略和逐次审批；生产 bash/execute 白名单仍关闭，未接 Agent 或真实 Shell。备份表清单、删除生命周期和迁移降级守卫已同步。详见[H3-S6 阶段 A](work/h3/s6-shell-approval.md)。

## 2026-12-15 — H3-S5 B2b Workspace/Run 受管输出删除

- Conversation 与 Workspace 永久删除在既有 DB/Home 清理前，按会话 owner、Run/Attempt 和历史 Snapshot 清理受管 execution_spool；覆盖已发布文件与未登记孤儿，保留其他 Attempt、Expert、Workspace 与普通附件。
- 清理失败返回 artifact_spool_delete_failed（409），数据库与 Home 保留供幂等重试；错误不泄露路径。无全局 GC。见[删除测试](../app/backend/tests/test_h3_spool_deletion.py)与[阶段记录](work/h3/s5-spool-artifact.md)。

## 2026-12-15 — H3-S5 B2a 受管输出授权下载复审修复

- 普通附件保留原 Content-Type；OpenAPI 同时声明 `*/*` 与 `application/octet-stream`，受管输出仍按二进制附件消费。仅精确的 `execution_spool/<64hex>/<32hex>` 受管布局被保留，普通 Home 中的其他同名目录继续登记和下载。
- 普通下载改用 `O_NOFOLLOW` 打开单一描述符，并在打开前后复核常规文件与身份；普通合法硬链接允许，仅当 `dev+ino` 命中受管 spool（含未登记孤儿）时返回 `artifact_forbidden`，打开前替换同样拒绝，响应不再按路径二次打开。回归见[下载测试](../app/backend/tests/test_h3_spool_download.py)与[契约测试](../packages/contracts/tests/test_workbench_contracts.py)。
- 重启、分页、越权、链接、替换、契约生成与 Web 类型测试通过；不包含 B2b 删除编排与 GC。详见[阶段记录](work/h3/s5-spool-artifact.md)。

## 2026-12-15 — H3-S3 ToolchainGrant 接入执行快照

- Host 显式 manifest resolver 进入 composition/admission；完整 ToolchainGrant 与 manifest hash 固化到 ExecutionSnapshot，并纳入 runtime config_hash。0031 迁移旧行不回填，存在 grant 时拒绝降级。
- API 仅新增可空 `toolchain_manifest_hash`；OpenAPI/TS 生成物同步。生产 Shell、#13 审批和 #14 ChangeSet 仍未开放。详见[阶段证据](work/h3/s3-toolchain.md)。

## 2026-12-14 — H2 合入主线、修复合并后 Windows E2E 并清理分支

- [PR #6](https://github.com/Venus-Gan/syncore-ylx/pull/6) 合并 H2 专家双作用域、云灵汐 UI/UX redesign、Linux D0 与便携 staging，合并提交 `239b862`。生产数据根仍为 `0028_h2_snapshot_prompt`，0029 生产升级未执行。
- 合并后 [main CI](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49242122808) 的 Windows 工作台作业失败，定位为 E2E 会话切换竞态。[PR #7](https://github.com/Venus-Gan/syncore-ylx/pull/7) 让用例等待目标会话快照生效，合并为 `c655be1`；新 [main CI](https://github.com/Venus-Gan/syncore-ylx/actions/runs/49250580257) 的 7 项检查全部通过。
- 清理 27 个已合入主干的本地分支和 3 个远端已合并分支，仓库只保留 `main` 主线；同步更新[项目当前状态](status.md)、[H2 集成计划](work/h2/integration-plan.md)与[工作台历史](history/agent-workbench/2026-12.md)。无契约、迁移或产品行为变化。

## 2026-12-14 — H2 合并前复核与加固

- [合并前审计](work/h2/evidence/integration-2026-12-14.md#合并前审计整改复验)统一实例覆盖语义，变更提交后释放旧 runtime，恢复受限日志诊断，并排除本地依赖引起的跨平台门禁误报。
- F02 原验收只核对版本号，实例覆盖掩盖了主执行者和 `ask_expert` 读取新版提示词的问题。创建和显式同步现同时固定版本与执行配置，再应用实例覆盖。迁移仅回填同版实例，落后且无法还原配置的实例须显式同步后才能执行。两条执行路径和合成备份恢复均通过，详见[工作台历史](history/agent-workbench/2026-12.md)。
- Linux 便携入口在解释器启动时指定缓存位置并隔离调用目录的配置。重建后核对清单和隔离数据根，初始化与退出后的完整安装树均无变化，比较范围包含字节码。详见[桌面历史](history/desktop-local/2026-12.md)。
- Host 在等待审批时取消 Run，终态关联原执行请求，取消与超时事件关联取消请求。日志过滤器丢弃嵌套正文，D0 和 staging 在退出后复查日志，覆盖轮转文件和控制台输出。
- [交付根检查](history/cli/2026-12.md)将 Host 入口授权限定到指定 Desktop 适配器，补齐 CLI 越界、深层导入和同名源码目录反例。[原收尾记录](work/h2/closeout.md)保留当次验收结果，本轮 Linux 集成复验和独立复审见[分轮证据](work/h2/evidence/README.md)。

## 2026-12-14 — Linux 可重定位 Python staging spike

- 新增目录型 PBS/CPython + uv 冻结依赖的 Desktop staging，不改业务源码边界；Host 支持显式 Web dist，移除独立桌面前端空骨架，工具链检查接入运行时锁。
- 原验收通过重定位、清空环境、空库初始化、首页、bootstrap、fake Run/SSE 与 SIGTERM。复核发现仅初始化就新增 1,352 个 `.pyc` 文件，撤回安装树不变的结论。该验证未覆盖生产打包、真实 Provider 或正式 H8。详见[Desktop Shell 历史](history/desktop-local/2026-12.md)与[ADR-0031](adr/0031-portable-python-staging.md)。

## 2026-12-11 — 清理冗长、重复和过时文档

- 修正工具链与能力地图的过期状态，收敛工作台总览、前端 spec 和 Desktop 文档中的历史流水、重复约束与过时设计；迁移恢复细节保留在专门 Runbook。
- 文档链接与差异检查通过，前端 17 文件 / 145 项测试通过；本轮不设置严格篇幅指标或 A/B/C 消融。详见[工作台历史](history/agent-workbench/2026-12.md)。

## 2026-12-11 — Desktop D0 Linux 开发态 PoC

- 初始化 Tauri 2 Desktop Shell，复用工作台前端与 Python Host sidecar；实现动态回环端口、隔离数据根、窗口加载、健康检查、正常与信号退出回收，未新增业务 IPC 或数据库迁移。
- 修复 WebKit 系统代理导致的白屏和 SIGTERM 遗留 Host；Rust stable 工具链与 D0 启动/验收脚本已落地。
- Rust 5 项单测、fmt、Clippy、构建、真实 X11 窗口、fake Run/SSE 与两种退出回收通过；Windows/macOS、生产打包和崩溃强杀回收未验证。详见[Desktop Shell 历史](history/desktop-local/2026-12.md)。
- 后续文档工作收敛为清理过度冗长、重复与过时内容，不做严格篇幅验收或 A/B/C 消融。

## 2026-12-11 — 落地云灵汐专业科技桌面壳层重构

- Agent 工作台移除宣传 hero/玻璃光斑/ambient 背景/双重设置导航，落地"侧栏 + 顶栏 + 会话与检查器栅格"桌面壳层（`GlobalNav`/`GlobalTopbar`/`redesign.css`）；检查器由绝对定位改为网格列，修复遮挡顶栏控件导致的 E2E 超时；品牌副标题、检查器页签、顶栏字体的旧样式冲突逐项修正。
- 前端启动脚本 Vite watcher 增加 `.pytest_tmp` 等排除，修复从仓库根启动时单进程约 3.5 万 inotify watcher 导致的 ENOSPC。
- 前端 145 项单测、Playwright 42 passed / 1 skipped、tsc 与文档检查通过；详见[工作台历史](history/agent-workbench/2026-12.md)。

## 2026-12-11 — 启动云灵汐整体 UI/UX redesign 与工作流统一

- 产品品牌统一为“云灵汐”，明确 Agent 工作台、本地 Harness、Python Host、octop-harness 与 Desktop Shell 的术语层级。
- 创建个人 `agent.local.md`（忽略提交）并前移读取规则；共享 Issue tracker 当前采用 GitHub Issues，保留 GitLab 迁移适配；triage 暂缓并登记手动触发 checklist。
- 当时的推进顺序为先完成整体 UI/UX redesign，再进入 Desktop D0；文档后续改为清理冗长、重复和过时内容。

## 2026-12-11 — 修复 PR #6 Windows E2E 失败并加运行时 SQLite 句柄门禁

- 加固 Expert/WorkspaceExpert 永久删除：归档删除前在运行身份锁内关闭对应 runtime，关闭失败保留记录与 Home；数据库提交后的 quarantine 清理失败由应用启动重试，E2E 增加无 `.deleting-*` 残留断言。SQLite 门禁改为 AST 识别真实 `finally close`/`closing()` 并追踪间接 runtime 路径，默认覆盖 `runtime_fake.py`，另修复一条既有 checkpoint 测试连接泄漏。
- 修复 Windows 作业两个 E2E 失败：`precontract.spec.ts` 的 venv 解释器改按平台取 `Scripts/python.exe`；WorkspaceExpert 永久删除因 fake/测试 SQLite 未关闭导致 runtime Home 无法隔离，改为显式 `close()`，并对 Windows 占用做短暂重试、仍失败返回可重试 `workspace_expert_runtime_busy`(409) 而非 500。
- `scripts/check_cross_platform_paths.py` 新增 runtime Home SQLite 未关闭检查与 TS `.venv/bin` 硬编码检查，避免同类问题再次进入测试；`apps/cli` 补 5 条回归。
- Windows E2E 最终经 Handle 分阶段证据确认：Vite watcher 持有 `app/frontend/.e2e-data` 下 runtime Home 与 `.octop` 目录句柄，导致删除隔离时 `[WinError 5] Access is denied`；`run_frontend_for_e2e.mjs` 已排除该数据目录。运行 48707127593 全量通过。此前 Defender 与 Node SQLite 临时副本两种根因判断均被 CI 证伪，不再作为事实记录；`precontract` 仍使用 `realpathSync.native` 处理 8.3 短名。
- 修复第二轮 Windows E2E：`precontract` 路径比较统一 `realpathSync`（应对 8.3 短路径）；删除 WorkspaceExpert 在 Windows 句柄释放慢时按可重试 409 契约轮询，后端重试预算可由 `SYNCORE_DELETE_RETRY_SECONDS` 配置（Windows 默认 10s）。登记表新增 windows-short-path / file-handle-release 两项。
- 新增 `ylx install-hooks` 与 `.githooks/pre-commit`，提交前运行跨平台静态检查；检查器扩展 `st_mode` 权限位规则；新增[跨平台兼容前置清单](testing/cross-platform.md)与[风险登记表](testing/cross-platform-risk-registry/README.md)，`ylx test` 与 CI 新增 `registry` 作业校验登记表。测试侧新增 `conftest.runtime_sqlite()`，把 runtime Home SQLite 句柄统一收敛到 `closing()`。后端定向与两项 Playwright 复跑通过；Windows 分支以 PR #6 作业为准。详见[工作台历史](history/agent-workbench/2026-12.md)。

## 2026-12-10 — 0028 上补跑真实外部 Provider 验收

- 在隔离数据根（`initialize-empty` 到 0018 后由 Host 升级到 `0028_h2_snapshot_prompt`）用外部 OpenAI Chat Provider 完成当前版本的真实模型验收，生产根保持只读、未写入。
- 10 项检查全部通过：模型发现、真实补全、普通 Workspace Run、Expert 直属 Run、`write_file` HITL approve、Artifact 下载与 hash 一致、Workspace/Expert 所有权隔离、Snapshot `system_prompt`/`prompt_hash`、两个 Home 的 checkpoint/memory、0018→0028 迁移。
- 凭据只在进程环境与 SecretStore 使用并在验收后删除；证据不入库。OpenAI Responses/Anthropic Messages 与真实 Langfuse 本轮未重跑，真实网络/浏览器工具属 H5 范围。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-10 — H2 功能完成，生产根升级到 0028

- F01–F10 完成：Expert CRUD/直属会话、WorkspaceExpert、参与者/next_composition、RunAttempt/Snapshot/Invocation、ask_expert、主执行者切换、MemoryCommit、请求级 RunComposition、Snapshot prompt 冻结与 Expert 生命周期加固。
- 真实生产根从 0018 升级到 `0028_h2_snapshot_prompt`；正常 Host/API 冒烟通过，3 Workspace/4 Conversation/1 Run/1 Message 保留，integrity ok、外键 0。升级前整根备份、升级后整根备份与带 checkpoint 的 DB 基线均已保留。
- 最终独立总审 PASS（P0/P1=0）；后端 493、前端 145、Playwright 42+1、契约 28、CLI 86，0018→0028 冷迁移/旧 0022/0024 补表/备份恢复与 11 条 H2 E2E 通过。真实外部 Provider、Windows/macOS 未验证；团队编排不属于 H2。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F10 最终 P1 加固

- 新增 0028：`execution_snapshots.system_prompt/prompt_hash` 冻结准入解析出的完整 prompt；默认 RunDTO/ExecutionSnapshotDTO 只返回 `prompt_hash`，完整 prompt 留 DB 供执行与审计；历史 Snapshot 覆盖 Workspace/WorkspaceExpert/Expert 三 scope 一次性回填，A2UI 开启行追加升级时当前 snippet，无法生成则迁移失败；HITL/retry 与 Runtime Adapter 只读 Snapshot，空 prompt 以 `execution_snapshot_prompt_missing` 失败关闭。0028 同时放宽 Expert 来源/工作根 CHECK，允许 Workspace 删除后保留独立 Expert 的 `working_root`。FUNCTIONAL_HEAD 升到 0028，唯一 head 为单链。
- `has_active_for_expert` 覆盖直属 Conversation 与 workspace_expert Attempt/Snapshot，Expert PATCH/archive 在锁内返回 409；WorkspaceExpert 准入同时持有实例与所属 Expert 锁。来源 Workspace 已删除的独立 Expert 使用 `working_root` 构建 sandbox/Snapshot；`update_next_composition`、`attach_participant`、`detach_participant` 与准入共用 Conversation 锁，覆盖准入等待期间 Workspace→WorkspaceExpert 切换。`prompt_hash` 在执行前校验，不一致时以 `execution_snapshot_prompt_hash_mismatch` 失败关闭。
- 新增 `DELETE /api/workbench/experts/{id}?confirm=true`：已归档、显式确认、无活动 Run 且无 WorkspaceExpert 引用；清理直属会话/Run/Attempt/Snapshot/Home 等，保留 Workspace、共享记忆与用户文件。Workspace 永久删除不再因 Expert 来源阻断。OpenAPI/TS、前端删除确认、favicon 与 F04 后续文档同步。
- 验证：后端全量 493、contracts 28、CLI 86、前端 145 与 Playwright 42 passed/1 skipped；Ruff、tsc、Vite build、OpenAPI/TS 零漂移、文档/UI/边界/内部架构通过；0018 空库与真实生产只读副本升级 0028（integrity ok、外键 0、prompt 已回填），0028 备份恢复 integrity ok、外键 0。后端全量与 Playwright 串行执行；此前并行时一次 `expert_runtime_init_failed` 未在串行矩阵复现，保留为环境并发风险。真实外部 Provider、Windows/macOS 与团队编排未在本轮验证。
- 详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)、[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F09 请求级 RunComposition 与 Snapshot 参与者投影

- 新增 0027：`runs.composition_json` 与 `execution_snapshots.composition_json` 固化请求级组合；0021–0026 历史 Run 回填 legacy composition（scope_kind/scope_id、空参与者、原 runtime_revision），不读取当前草稿。FUNCTIONAL_HEAD 升到 0027，唯一 head 仍为单链。
- Run 准入在运行身份临界区内一次性冻结 `Conversation.next_composition` 与参与者 roster，生成带 `primary_kind/primary_id/participant_workspace_expert_ids/requested_revision/created_at/hash` 的 RunComposition；参与者必须属于同一 Workspace、已加入 Conversation 且实例/Expert 未归档。F06 主执行者解析改消费该冻结对象，创建 Run 与 Snapshot 后发出携带 run_id/attempt_id/composition_hash 的 `run.composition_selected` 事件。
- RunDTO/ExecutionSnapshotDTO 与 Conversation Snapshot 暴露 `composition`；历史 Run 与后续草稿修改互不影响，旧 schema 下组合列由仓储按列存在性读取，不进入 0017/0018 只读 ORM 查询。非空损坏组合返回不可用，只有缺列/NULL 才回退 legacy。前端运行轨迹展示冻结主执行者、参与者数量与组合 hash 前缀。OpenAPI/TypeScript 已重新生成。
- 同 operation_id 重放先于组合解析并返回原 Run，即使执行者随后归档；retry/cancel 不改变 Run 与既有 Attempt 的组合。新增 F09 回归覆盖归档重放、损坏组合与 retry/cancel 不变性。
- 详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)、[执行模型](specs/local-harness/execution-model.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F08 前端最终整合与验收矩阵（审查修订）

- 合入 F09/0027 后，H2 前端最终整合与验收扩为 11 条隔离数据根 Playwright；`browserErrors`/`profileRequests` 改为自动 fixture，每条都实际断言无 console/page error、无 `/profiles`。
- 补真实证据：直属/多 Workspace 的 checkpoint SQLite 行、Snapshot runtime_home/memory_namespace、组合 hash 冻结、归档后 Run/Attempt/Snapshot 回读、MemoryCommit API/DB owner 隔离、活动 Run 409、config_overrides/显式 sync、实例删除清理、390px 与记忆深链。
- Fake Runtime 仅在 E2E 环境写 checkpoint，并补齐 config_hash 字段；不改变产品 API 或生产 runtime。文档不再宣称“7 条统一断言”，F04 的 RunComposition 项明确由 F09/0027 完成。
- 验证：后端 480、契约 28、CLI 86、前端 144 与 Playwright 42 passed/1 skipped；Ruff、tsc、Vite build、OpenAPI/TS 零漂移、文档/UI/边界/内部架构通过；0018 空库/真实副本升级 0027、备份恢复通过。真实外部 Provider、Windows/macOS 与团队编排未验证。

## 2026-12-10 — H2-F06 WorkspaceExpert 主执行者切换

- 新增 0026：以 SQLite 表重建方式把 `runs.scope_kind` CHECK 放宽到 `workspace_expert`，保留唯一约束、活动 Run 索引与外键；降级前拒绝含 WorkspaceExpert Run 历史的库。FUNCTIONAL_HEAD 升到 0026，备份必需表不变。
- Workspace Conversation 的 `next_composition.primary_workspace_expert_id` 现在由下一 Run 真正消费：准入创建 Attempt 时解析实例 `runtime_home`、固定 `expert_revision`、config_overrides 后的 prompt/provider/model/thinking/reasoning，并与普通 Workspace 共用 memory namespace；prepared request、ExecutionSnapshot 与实际执行使用同一 namespace/config_hash，Expert 直属 memory 不进入执行上下文。
- ExecutionSnapshot 固化 `scope_kind=workspace_expert`、实例 scope/runtime ID、Workspace 根、配置与包含 scope/policy/model/prompt/revision 的 config_hash。活动 Run 修改组合返回 409；实例/Expert/Workspace 归档与跨 Workspace 拒绝；历史 Run/Attempt/Snapshot 与 Conversation 所有权不变。取消、HITL 恢复与重试沿用原 Snapshot 的 WorkspaceExpert 执行身份。
- 前端主执行者切换保留活跃参与者，运行轨迹展示历史 Attempt 的 scope/runtime/model；ask_expert 仍只从 Workspace 主 Agent 路径挂载，WorkspaceExpert 主执行者不派生专家、不生成侧栏 Conversation。OpenAPI/TS 无字段变化。
- 详见[工作台历史](modules/agent-workbench/history.md)、[H2 spec](specs/local-harness/h2-expert-scopes.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F03 ConversationParticipant 与 next_composition

- 新增 0022：`conversation_participants` 以 `(conversation_id, workspace_expert_id)` 唯一，外键级联；`conversations.next_composition` 保存可编辑、规范化的下一轮主执行者/参与者草稿。FUNCTIONAL_HEAD 升到 0022。
- Workspace Conversation 支持参与者查询、幂等 attach/detach 与 next_composition 编辑；实例必须属于同一 Workspace 且未归档，Conversation 必须活跃且无活动 Run。草稿不改变 Conversation 所有权，历史 Run/Attempt 不变。
- 实例归档保留参与者历史摘要但清空指向它的草稿；实例删除移除参与关系；Conversation/Workspace 删除清理参与者。ConversationDTO/Snapshot 返回 participants 与 next_composition，检查器「计划」页提供参与者选择器与组合摘要。OpenAPI/TypeScript 同步。
- ask_expert、直接切换主执行者、RunComposition 与 MemoryCommit 未实现。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F07 MemoryCommit 与长期记忆写入

- 新增 0024 `memory_commits`：owner 仅 Expert/Workspace，保存来源 Conversation/Run/Attempt、actor、内容 SHA-256、owner 内 revision、审查状态、supersedes/copied_from、幂等键与撤销/软删除审计；WorkspaceExpert/checkpoint 不能成为 owner 或自动入库。
- 新增 application MemoryCommit 用例与 `/api/workbench/memory-commits` 写入/读取/审查/撤销/复制/删除 API；跨作用域读取 404，复制要求源提交已审查且副本重新待审。备份/恢复按 owner 保留来源链，revision≥0024 要求 `memory_commits` 表。
- 新增 0025 双父 merge（0022+0024），让旧 0024 库补跑 participants/next_composition；0024 的 down_revision 仍为 0021，FUNCTIONAL_HEAD 升到 0025。设置页新增最小长期记忆列表、提交、审查、撤销与删除入口；OpenAPI/TypeScript 同步。Workspace 永久删除同一事务清理该 owner 记忆，避免备份孤儿；并发相同幂等键回读既有提交。参与者与 RunComposition 仍未实现。详见[工作台历史](modules/agent-workbench/history.md)、[H2 spec](specs/local-harness/h2-expert-scopes.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F05 受控 ask_expert 子调用

- 新增 Workspace 主 Agent 的 `ask_expert(workspace_expert_id, task)`：只允许主 Agent 调用，校验实例活跃、同 Workspace、Expert/Workspace 未归档；实例 runtime Home、独立 invocation thread、Workspace 共享 memory，不创建侧栏 Conversation，不允许子调用继续派生。
- 子调用写入 `AgentInvocation`，事件进入父 Run 调用树并携带 run/attempt/invocation/parent/workspace_expert 关联；父 Run 取消结算整棵树。失败、超时与子工具未知副作用分别落 `failed/timed_out/interrupted`，未知副作用使父 Run 进入 `interrupted`。成功收尾前会检查子流未结算的 `tool.started`；即使子流正常结束，也先取消子 runtime 并按未知副作用结算，不能记为 succeeded。
- `RunTraceDTO` 增加 `invocations` 调用事实，前端运行轨迹展示最小专家调用树；日志 Envelope 增加 run/attempt/invocation/conversation 关联字段。OpenAPI/TypeScript 已重生成。
- 复用 0021 的 `agent_invocations`，不新增迁移；集成分支功能 head 由 0024 接续。WorkspaceExpert 直接主执行者切换、参与者与 RunComposition 仍未实现。详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。


## 2026-12-10 — H2-F04 RunAttempt、ExecutionSnapshot 与 AgentInvocation 基础

- 新增 0021：`execution_snapshots`、`run_attempts`、`agent_invocations`，并为 RunEvent/Approval/Artifact 增加 attempt_id 与历史回填；每个 Attempt 唯一引用不可变 Snapshot，一个 Run 只有一个活动 Attempt。
- 执行准入创建 Attempt+Snapshot，执行循环只消费 Snapshot；HITL 保持同一 Attempt，取消结算当前 Attempt，重启恢复/显式重试创建新 Attempt 与新 Snapshot。Run 状态由 Attempt 汇总（cancelling 为资源结算宽限期）；重启时读取持久事件，未结算 tool.started 或未知工具副作用会置 unknown_side_effects 并禁止 retry。
- 新增 Run retry 与 `POST /runs/{id}/settle-unknown` API：人工结算记录 actor/result/note 与时间事件，只有结算后才允许 retry；新 Attempt 不复用旧工具事实。RunDTO/快照暴露 Attempt 两层与 Snapshot；SSE/事件、审批、Artifact、Invocation 携带 attempt_id，事件 seq 跨 Attempt 单调；前端运行轨迹显示第 N 次执行。OpenAPI/TypeScript 同步，FUNCTIONAL_HEAD 升到 0021。
- 0017 pre-contract 只读快照与 0018 后功能迁移路径保持兼容；WorkspaceExpert 已由 0020 提供，参与者、RunComposition、ask_expert 与 MemoryCommit 未实现。详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F02 WorkspaceExpert 生命周期

- 新增 0020：建立 `workspace_experts`，活跃 `(workspace_id, expert_id)` 部分唯一；实例固定 `expert_revision`，支持受控 typed `config_overrides`、显式同步、归档与确认删除。
- 实例 runtime 固定为 `workspaces/<workspace-id>/runtime/participants/<instance-id>`（0700），不创建私有长期 memory namespace；删除需二次确认，先隔离 runtime、DB 提交后清理，事务失败可恢复，只移除实例状态并保留 Expert、Workspace 共享记忆和用户文件。
- 新增 WorkspaceExpert 列表/创建/读取/配置更新/同步/归档/删除 API；所属 Workspace 存在活动 Run 时阻止变更。Expert 更新不自动升级实例，历史执行快照不变。
- 设置页新增当前 Workspace 的实例添加、同步、归档与确认删除入口；归档 Expert 的实例禁用同步并说明原因；OpenAPI/TypeScript 同步，功能 head 前移到 0020。参与者、RunComposition 与 MemoryCommit 仍未实现；RunAttempt 已由 F04 接续完成；归档后禁止加入新 Conversation 由 F03 承接。
- 详见[工作台历史](modules/agent-workbench/history.md)、[H2 spec](specs/local-harness/h2-expert-scopes.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2-F01 Expert CRUD 与直属多 Conversation

- 新增 0019：Expert kind/source-root 校验、名称与直属会话索引；Expert 名称显式不唯一。新增 Expert 创建/归档/恢复与专家直属 Conversation API，创建 Expert 时派生来源 Workspace 的 working root 并建立私有 Home；default WRC 不进入 Expert API。
- 执行 revision 只随 prompt/provider/model/thinking/reasoning 变化；活动 Run 只阻止 material change。归档阻止新直属会话与新 Run，历史会话/快照可读；专家直属 Run 复用现有执行、取消、HITL、Artifact 与恢复路径。
- 启动策略改为 0017 及更早仍受 contract 闸门保护，已处于 0018 的库正常升级到功能 head（当前 0019）；直接 Alembic head 仍不能绕过 0018。设置页新增最小 Expert 管理与直属会话入口，OpenAPI/TypeScript 同步。
- 本票未实现 WorkspaceExpert、参与者、RunComposition/RunAttempt 与 MemoryCommit；WorkspaceExpert 由 F02、RunAttempt/Snapshot 由 F04 接续，不能据本票宣称这些能力完成。详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2 真实生产根迁移到 0018

- 真实生产数据根已从 0014 迁移到 `0018_h2_contract_cleanup`：先完整备份并校验 hash，创建原始 E0 v2，升级 0017、执行 `--prepare`、生成生产 pre-contract v3、在独立副本完成历史/Run/checkpoint/浏览器验收，再执行 0018 与 post-09 恢复。
- 最终生产数据为 3 Workspace、4 Conversation、1 Message、1 failed Run、0 Artifact、0 Expert、3 WRC；旧表/旧列/旧映射/旧 Home 删除，外键 0。生产无 Expert/Artifact，Expert 路径由受控真实 E4 覆盖；生产 Provider 元数据异常，未跑生产短对话。
- 详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-10 — H2 受控真实 Provider E4 通过

- 使用受控 0015 数据集 + 真实 Provider 完成 H2 E4：真实 Workspace/Expert Run、Artifact 下载、checkpoint/memory、0017 pre-contract v3 快照、独立恢复副本、Playwright 双入口、0018 contract 删除与 post-09 备份恢复全部通过。
- 真实 E4 先复现并推动修复了 0017 pre-contract 阶段新 Artifact 不写旧 `profile_id` 的 P0；修复后新 Artifact 以 `profile_id=NULL` 落库，0018 正常删除旧列。
- 生产真实数据根尚未迁移，仍需按 [H2 迁移手册](runbooks/h2-expert-migration.md) 执行 E0、pre-contract、E4 与 contract。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-10 — H2 E4 Artifact 迁移期 Profile 可空修复

- 修复真实 E4 在 0017 pre-contract 阶段 `write_file` 新 Artifact 触发 `artifacts.profile_id` NOT NULL 的 P0：0017 重建 `artifacts` 表，保留旧 `profile_id` 值与所有权列，将该列改为可空并重建索引/外键；0018 仍按契约删除该列。
- 新增 0017 schema 与 `ArtifactRepository` Host 边界回归，覆盖 Workspace/Expert 新行 `profile_id=NULL`、0015 旧 Artifact 升级保留旧值，以及降级前回填新行旧 Profile 再恢复 NOT NULL。
- Alembic revision 不变，不修改已发布历史迁移；已有旧 0017 `NOT NULL` schema 的数据库需从 0015/E0 重新迁移或重新生成 pre-contract 快照。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 出口：临时数据根 Host 边界验收与受控删除

- 新增 0018 contract 迁移：Expert 落稳定 `source_workspace_id/working_root`，删除 `agent_profiles`、`legacy_profile_expert_map`、Conversation/Artifact `profile_id`、WRC legacy 列与 WorkspaceRetention 旧 profile 字段；SQLite 表重建期间关闭外键并在末尾校验，失败整批回滚，契约降级不可逆。
- 普通 Host 启动只升级到 0017；检测到旧 Profile/映射数据时在服务前失败并输出人工 contract 指引，不应用 0018、不复制、不删旧 Home。新增显式 `scripts/h2_contract_apply.py`：`--prepare` 只复制运行数据，`--apply` 在 DDL 前校验 E0 v3 manifest、E4 报告无 P0/P1、恢复演练与当前 Home hash，通过后才应用 0018 并清理登记旧 Home；闸门还把当前 Host DB 与 E0 备份的六张稳定旧表按 schema、行数和内容摘要绑定，E0 后写入会在 DDL 前失败。新建 Workspace/启动只写 WRC/Expert，不再写旧 Profile 镜像。`RuntimeIdentity` 不再依赖旧映射，Expert 更新 revision 只随执行配置变化；并修复 journal 目录并发创建竞态。
- 备份必需表移除旧映射，新增 post-09 备份/临时恢复与缺表/坏路径/活动 Run 失败门禁；`scripts/migrate_legacy_workbench.py` 改为只读检查与备份恢复指引。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 Profile 到 Expert 命名收敛

- 删除旧 application Profile 模块与兼容视图，运行端口、锁、Provider 引用、Store/Repository 入口、Runtime 适配器、评估夹具和后端测试统一为 Expert/Runtime 命名；旧 agent_profiles ORM 显式冻结为 LegacyProfileRecord。
- 不改数据库表/列、HTTP/OpenAPI/SSE/TypeScript 契约或旧 Home；profile_id、legacy_profile_expert_map 与旧映射继续保留到 09。旧 /profiles 404 守卫与遗留 0001 导入器显式标注为历史行为。
- 后端全量 373、contracts 26、前端 tsc/Vitest 124/build、Playwright 27 passed / 1 skipped；生成物无差异。详见[工作台历史](modules/agent-workbench/history.md)与[ADR-0030](adr/0030-h2-expert-naming-and-identity-migration.md)。

## 2026-12-09 — H2 Expert API 硬切并移除 /profiles

- 新增 GET /api/workbench/experts 与 GET/PATCH /api/workbench/experts/{id}，按新 Expert ID 返回迁移后的用户 Expert；default Workspace 运行配置不进入 Expert 列表，更新保持活动 Run 冲突。
- 删除 /api/workbench/profiles 及路由注册，所有方法返回 404；Bootstrap 改返回 experts，Snapshot 改返回 owner，Conversation/Artifact 改用真实 workspace_id 与 expert_owner_id，不再包含 profile_id。
- 前端类型、客户端、侧栏与 E2E 夹具同批切换；Expert 直属历史会话在当前工作区侧栏保留可见入口，浏览器不再请求 /profiles。详见[工作台历史](modules/agent-workbench/history.md)、[契约历史](modules/contracts/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 普通 Workspace runtime-config 写路径切换

- 新增 `GET/PATCH /api/workbench/workspaces/{id}/runtime-config`，普通 Workspace 的提示词、Provider/模型、thinking/reasoning 与 revision 改由 WRC 读写；default 不再出现在专家列表，旧 `/profiles` 更新 default 返回 409。
- 活动 Run 阻止 material change，归档 Workspace 拒绝读写，陈旧 revision 返回冲突；新 Run 使用 WRC，历史 Run 快照不变，旧 Profile 不再反向覆盖 WRC。Provider 删除增加 Profile/WRC 当前绑定保护。
- 前端设置新增“工作区运行配置”，模型回退从 default Profile 切到 WRC；同步 OpenAPI 与 TypeScript。`/profiles` 路由硬切、旧结构删除仍由 07/09 完成。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-09 — H2 迁移后备份白名单与恢复链路

- 备份必需表切到迁移后新结构：`workspace_runtime_configs`、`experts`、`legacy_profile_expert_map`、Conversation/Run/消息/Artifact/事件等；`agent_profiles` 不再参与必需表或 runtime_id 映射。
- manifest 升到 v3，记录新表计数、WRC/Expert 所有权摘要与 Run runtime_id 映射，并按 WRC/Expert 运行 Home 生成 hash 证据；恢复后复核所有者与映射。v2 以 `legacy_backup_incompatible` 明确拒绝，迁移前 E0 需用旧版本代码。
- 覆盖边界不变：仍只备份 Host DB 与显式 checkpoint DB，不包含 memory、Artifact 文件或运行 Home 文件本体。详见[工作台历史](modules/agent-workbench/history.md)、[数据库 Runbook](runbooks/database-migrations.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 运行数据复制与新 Home 恢复

- 新增受控运行数据迁移：为 Expert 建 `experts/<expert-id>`、为 Workspace 建 `workspaces/<workspace-id>/runtime`，复制 checkpoint、memory、Artifact 和白名单运行状态；`.octop/_builtin_skills` 等可重建/未登记内容不迁。后续 review 已收敛为仅由 `h2_contract_apply.py --prepare` 显式触发，普通启动不再自动复制。
- 用户 Expert 的 memory 做 SQLite 表级 namespace 映射（含 FTS 影子表、索引与 trigger），checkpoint metadata 回填新 ID 并校验 thread/作用域；default 保留原 runtime_id/namespace。
- 使用 staging、SHA-256/行摘要、SQLite/FTS integrity 与 journal 保证幂等和失败不覆盖旧数据；全部通过后才切换 WRC/Expert Home。目标已存在但无 journal 时必须与源复制结果逐文件一致才可接管；旧 Home 或必要 memory/checkpoint 缺失直接失败。目标/staging/journal 逐级拒绝 symlink；新建 Workspace 的 journal 注册加锁并带 DB 失败补偿。旧 `agents/<profile-id>`、checkpoint/memory 与映射保留到 09。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 历史所有权与 Run 运行身份重写

- 新增 0017 数据迁移：用户 Expert 的历史 Run `runtime_id` 改写为新 Expert ID，default Run 保持原 runtime_id 并由 WorkspaceRuntimeConfig 解释；Conversation/Artifact 所有权校验失败、活动 Run、映射或外键不一致时整批回滚。
- 内部 Run/Artifact/Context usage 改用 WRC/Expert 运行身份解析，旧 Profile 仅保留 07 前 DTO 投影与过渡写镜像；旧表、旧 Home、旧映射和移动作业均保留。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 Expert 结构 Expand

- 新增 0016 增量迁移：default Profile 迁入 `workspace_runtime_configs`，用户 Expert 分配新 ID 并建立旧 Profile 一一映射，Conversation/Artifact 增加并回填影子所有权列。旧 `ConversationRecord.workspace_id` 仍从 Profile 派生，Bootstrap、DTO 和 Run 快照读取保持原语义。
- 旧 `agent_profiles`、旧 API、旧 Agent Home 和时间线行为保持不变；迁移不复制或移动 checkpoint/memory，失败时整批回滚。详见[工作台历史](modules/agent-workbench/history.md)与[H2 迁移手册](runbooks/h2-expert-migration.md)。

## 2026-12-09 — H2 迁移前基线与恢复闸门

- 备份 manifest 升级 v2，新增迁移基线报告：schema、表计数、Workspace/Profile/Conversation/Run/Artifact 关系、runtime_id 映射、Agent Home 文件 hash 与 checkpoint 覆盖边界。
- 新增迁移闸门和操作脚本，缺表、映射缺失、Agent Home hash 变化、伪造 manifest、活动 Run 或恢复失败均停止且不写回原库；人工恢复只允许新目录。
- 新增 H2 迁移 Runbook；不改运行行为、HTTP 契约、数据库 schema 或前端。详见[工作台历史](modules/agent-workbench/history.md)与[H2 基线 Runbook](runbooks/h2-expert-migration.md)。

## 2026-12-09 — CI 跨平台测试卫生

- workbench CI matrix 改为 `fail-fast: false`，Windows 失败不再取消 Ubuntu 的 E2E 结果。
- pytest 不再固定 `.pytest_tmp` basetemp，交由 pytest 自动管理；`ylx test` 启动前清理旧固定目录，避免中断后的残留污染本地重跑。
- 新增 `scripts/check_cross_platform_paths.py`，在 `ylx test` 与 CI 文档作业中拒绝测试里的 `Path("/...")`，推动使用 `tmp_path` 或当前平台 anchor。详见[CLI 历史](modules/cli/history.md)与[测试策略](testing/README.md)。
## 2026-12-09 — H1-G6b 后端内部 AST 门禁

- 后端内部依赖方向成为 `ylx test` 与 CI 的可执行门禁：共享 AST 解析器覆盖绝对/相对/别名/深层 import，hard deny 禁止 application→具体 adapter、api→records/session、runtime→persistence、domain/shared 反向依赖和重复 port。
- 当前存量以 16 条逐项 legacy 基线登记，只允许删除或下调；新增同 target、条目消失或计数下降失败，CI 再用 PR base / push before 按 target 净增长拒绝扩张。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-09 — 模块设计规范与共享 H1–H8 spec

- 新增模块设计规范，统一深模块、调用方 ports、目录聚合、spec 闭环和 interface 测试；Facade 仅作迁移兼容，AST 负责实际依赖门禁。
- 正式 spec 从 .local 单源提升到 docs/specs/local-harness，补执行模型、H8 本地交付和需求追踪；H6/H7 拆分为依赖、自动化与专家团 spec，修正 policy 双源、可变 SkillVersion、Browser generation 和自动化 owner/attempt 关联。
- 同步模块模板、测试策略、契约说明、CONTRIBUTING、术语、路线和模块地图。目标设计已接受不代表实现完成，市场仍为平台暂停。详见[工作台历史](modules/agent-workbench/history.md)和[正式 spec 索引](specs/local-harness/README.md)。

## 2026-12-09 — 专家执行组合与统一能力依赖

- 新增 ADR-0028：普通主 Agent、单专家与团队通过 RunComposition 在 Run 边界切换，RunAttempt 固化执行；Workspace 内只有共享长期记忆，WorkspaceExpert 不再拥有私有长期记忆，命名团队采用 TeamDefinition → WorkspaceTeam。
- 新增 ADR-0029：Expert/Team/Skill/MCP 共用依赖声明、绑定、readiness 与设置流程，Skill 使用共享不可变版本；本地依赖完整时离线运行，设置或恢复通过新 Attempt 继续。
- 市场专家包、依赖锁、离线 bundle、来源与商业授权仅形成[平台暂停目标设计](architecture/marketplace-capability-distribution.md)，不新增市场实现或当前验收承诺。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-08 — 补齐完整本地 Harness 能力地图

- 新增完整能力地图，明确 Web Search/Fetch、CDP Browser、附件/Office/本地知识、Skills/MCP、BackgroundJob、ScheduledTask、Goal、PTY、LSP、Headless 和本地专家团的目标模块与验收；当前这些能力多数仍被 Host 禁用，不能按上游 README 登记为已实现。
- 路线扩展为 H0–H8：H5 信息获取与内容理解、H6 Skills/MCP 与可信扩展、H7 自动化/Headless/本地专家团、H8 本地交付。模块表新增 integration、content、automation、headless。
- 平台级用户、云同步、Kafka/Worker、远程控制和市场继续暂停；本地调度、MCP、插件和专家团不视为平台开放。详见[工作台历史](modules/agent-workbench/history.md)和[完整能力地图](architecture/local-harness-capabilities.md)。

## 2026-12-08 — 本地 Harness 总体架构与专家双作用域

- 新增 ADR-0027，明确 Expert 独立定义、WorkspaceExpert 参与实例、两类 Conversation 所有权、三类记忆和互不级联的删除边界；ADR-0017/0018 由新决策替代，固定数据根与普通无专家对话保留。
- 新增本地 Harness 模块与执行作用域架构，路线图调整为 H0–H6：先治理存量后端，再迁移专家模型，随后交付 Linux 安全 Shell、长任务可靠性和外部能力。Shell 失败关闭，不以宿主机回退或 Job Object 冒充完整沙箱。
- 本次只有架构、术语与路线文档，未实施数据库、API、Runtime 或沙箱代码迁移。详见[工作台历史](modules/agent-workbench/history.md)、[本地 Harness 架构](architecture/local-harness.md)和[ADR-0027](adr/0027-expert-workspace-runtime-scopes.md)。

## 2026-12-08 — Provider 解绑删除与历史保留

- Provider 删除不再把历史 Run 当成当前使用：仅活动 Run 阻止删除，无活动 Run 时解除当前绑定、清理凭据并使旧 Runtime 失效。
- 历史 Run 的 provider、模型、Reasoning、消息与 Artifact 保留，浏览器验证删除后当前绑定清除且历史消息可读。详见[工作台历史](modules/agent-workbench/history.md)与[ADR-0026](adr/0026-provider-delete-detach-history.md)。

## 2026-12-08 — 自研 Reasoning adapter 与会话级档位

- 新增受控 adapter，支持 OpenAI Chat/Responses/Anthropic 的统一 Reasoning 映射和非法档位拒绝；0015 为 Profile/Conversation/Run 增加 `reasoning_level` 不可变快照。
- Composer 支持按模型能力选档，切换模型回到默认档；OpenAPI/TypeScript 同步。off/low/high 九例真实矩阵、high 档三协议工具审批与真实 UI 快照均通过。
- 后端 235 项、前端 119 项、浏览器 E2E 23 项通过（1 项按设计跳过）。详见[工作台历史](modules/agent-workbench/history.md)与[ADR-0025](adr/0025-reasoning-level-adapter.md)。

## 2026-12-08 — 三协议真实 UI 与目录选择器验收

- OpenAI Responses 与 Anthropic Messages 已通过设置页完成模型发现、选择、保存、真实对话和刷新恢复；结合此前 OpenAI Chat，三种协议的真实 UI 主链路全部覆盖。
- Linux 原生目录选择器已由用户实机确认；macOS/Windows 分支仍待对应平台验证。真实外部网络/浏览器工具的授权与副作用继续单独评审。详见[工作台历史](modules/agent-workbench/history.md)与[验收手册](runbooks/agent-workbench-acceptance.md)。

## 2026-12-08 — 真实用户 UX 验收与失败反馈

- 完成真实 UI 配置 Provider、模型选择、成功/失败对话、取消恢复、HITL 和归档验收；补齐此前仅脚本/fake-runtime 覆盖不足的用户路径证据。
- 失败/中断 Run 现在展示 `run.error`、排查建议和 Provider 设置入口；Provider 保存后显示成功反馈与“返回对话并选择模型”按钮。
- 新增确定性 Provider 401、保存引导和错误跳转回归；后端 227 项、前端 118 项、浏览器 E2E 23 项通过（1 项按设计跳过）。详见[工作台历史](modules/agent-workbench/history.md)与[验收手册](runbooks/agent-workbench-acceptance.md)。

## 2026-12-08 — 真实 Provider 与 Langfuse 全场景验收

- 修复环境 Provider 根路径未补 `/v1` 导致的真实 `live_smoke.py` 无生成结果；保留已有 `/v1` 和自定义路径，并补直接运行导入路径。
- Langfuse smoke 使用唯一 session 并强制检查观测已启用；新增取消真实验收，成功与取消均确认 root trace/session 入库，取消 metadata 含 operation/run/conversation/workspace。
- 更新目录选择器与归档语义 E2E，覆盖归档后永久删除和用户目录保留；后端 227 项、前端 117 项、浏览器 E2E 22 项通过（1 项按设计跳过）。
- Reasoning S0 实测仍受 Octop 1.0.14 契约限制，未接入对话级 8 档选择。详见[工作台历史](modules/agent-workbench/history.md)与[Langfuse Runbook](runbooks/langfuse-local.md)。

## 2026-12-08 — 工作区与会话改为归档优先

- Workspace 和 Conversation 增加归档状态；默认列表与 Bootstrap 只显示活跃项，侧栏新增独立“已归档”入口，支持恢复与永久删除。
- 正常菜单的删除改为归档；永久删除仅允许已归档对象，后端强制校验。工作区永久删除清理应用与 runtime 数据，但用户工作区目录和文件始终保留。
- 新增 0014 迁移、归档/恢复与归档视图接口，OpenAPI/TypeScript 已同步；删除弹窗移除 Agent Home、运行目录和名称输入。
- 验证：后端 223 项、前端 117 项、TypeScript、Vite 构建、Ruff 与生成一致性通过。详见[工作台历史](modules/agent-workbench/history.md)与[ADR-0024](adr/0024-archive-and-permanent-delete.md)。

## 2026-12-08 — 全屏设置、供应商能力字段与 RunTrace

- 设置从 Provider 抽屉提升为全屏 `#/settings/*` 路由；顶栏移除模型/主题重复入口，只保留当前 Run 状态；外观收进设置页。
- Provider 改为服务预设（含本地厂商图标），模型新增 8 档 Reasoning、默认档与逐字段来源；0013 迁移、发现默认值与 OpenAPI/TypeScript 已同步。
- 新增 RunTrace 双态展示与 `GET /runs/{id}/trace`；费用无真实来源时不展示。
- 验证：前端 typecheck、Vitest 111 项、Vite 构建、后端 209 项、浏览器 E2E 22 项（1 项按设计跳过）与 Ruff 通过；8 档运行时映射受 Octop 能力 gate。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-07 — 工作台前端重做与审批种类契约增量

- 工作台前端按新设计重做：侧栏（工作区范围、状态 chips、分组/排序）、检查器四页签、审批卡接管输入区、顶栏待处理铃铛、明亮主题与玻璃分层，并拆分 `App.tsx`。
- 后端 `ConversationDTO` 新增可选字段 `pending_approval_kind`（`approval` / `question` / null），用于区分待确认与待回答；OpenAPI 快照与 TypeScript 类型已同步重生成，向后兼容。
- 验证：前端 typecheck、Vite 构建与 vitest 111 项通过，后端全量套件 200 项通过；浏览器 E2E 22 项通过、1 项按设计跳过；人工视觉验收未执行。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-07 — HTTP/SSE 三协议与本地 Langfuse

- 新增 HTTP/SSE 三协议真实矩阵，覆盖 Provider API、Run API、SSE、RunCoordinator 和 SQLite；三协议均返回正文与 usage。
- 新增本地 Langfuse Docker compose、运行手册和真实 trace smoke；Langfuse 4.94.0 成功 Run 的 trace、session 与 run metadata 已入库；成功 Run 与 HITL approve/reject trace、失败 Run 和不可用隔离已验证；取消上报仍未完成。
- 修复 `RuntimeWorkspaceBackend` 虚拟根缺失导致的真实文件工具嵌套路径问题；approve 只写一次、reject 不写。
- 增加真实 OS 进程崩溃、HITL 重启和多进程删除竞争测试；合并后后端 200 项通过。详见[工作台历史](modules/agent-workbench/history.md)和[Langfuse Runbook](runbooks/langfuse-local.md)。

## 2026-12-07 — Linux 复验、三协议与 Keychain 验收

- Provider/Runtime 层的 OpenAI Chat、OpenAI Responses、Anthropic Messages 三协议真实矩阵通过，均返回正文与 usage；新增 `app/backend/tests/live_protocol_matrix.py` 作为可复现入口。该矩阵不覆盖 HTTP/SSE/UI 全链路。
- Linux Secret Service Keychain set/get/delete 往返通过；E2E 固定使用文件 SecretStore，避免测试污染系统钥匙串。
- 当前验收范围收敛到 Linux/Windows：移除 macOS Keychain 验收要求，工作台 CI 矩阵移除 macOS，macOS 实现代码保留但不作支持承诺。详见[工作台历史](modules/agent-workbench/history.md)和[路线图](roadmap.md)。

## 2026-12-06 — 沉淀换设备验收与架构参考

- 新增换设备验收手册与同类实现参考，并补充 Octop 升级专项约束。
- 路线图更新为三协议、真实恢复、macOS/Linux Keychain 和 Langfuse 四项后续验收；桌面、安装器和平台能力继续后置。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 全链路实施与最终集成验收

- 既定非后置实施序列全部完成：Runtime/事件/HITL/Artifact/取消删除、本地 API 安全、前端恢复与交互、app 迁移、Eval/备份/边界、Provider SQLite/SecretStore 和 Langfuse。
- CLI 21 项、contracts 26 项、前端 82 项、默认 proxy Playwright 22 项、后端完整套件及真实 LLM smoke 通过；AST、生成物和文档检查通过。
- 真实 API key 未进入 Git；macOS/Linux Keychain、真实上报、外部工具副作用和真实崩溃/多进程竞争未验证。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 默认关闭的 Langfuse 观测接入

- 复用 Octop Langfuse callback，补 Run/session/metadata 对齐及成功/异常/取消/close flush；本地 JSONL 审计独立，故障不改变 Run 终态。
- observability 为独立可选依赖组，默认零上报且不读取凭据；11 项专项、完整后端和真实 smoke 通过。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — Provider SQLite 与独立 SecretStore

- 0012 将 Provider/模型权威配置迁入 Host SQLite，一次性导入旧 YAML 并校验引用；密钥与敏感 header 由 OS Keychain、受限文件回退或 Env 管理，DB 只保存 secret_ref。
- 未知模型能力不再伪造 512K/128K，DTO 只显示 secret_configured；OpenAPI/TypeScript 同步。
- 后端 184 项、前端 82 项、contracts 26 项和完整浏览器 22 项通过；Windows 原生钥匙串与真实 LLM smoke 通过。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — Runtime 最小拆分与 AST 边界

- Runtime 拆出 Port/Fake/Event projection 并保留兼容 re-export；新增 architecture-policy.yaml 和 AST 检查，接入 ylx test 与 CI。
- 后端 161 项、CLI 21 项通过，非法跨单元/深层 import 有真实失败用例。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — SQLite 在线备份与恢复验证

- 新增 Host DB Online Backup、manifest/hash 校验、显式 Octop checkpoint 和临时恢复；活动 Run 仅在副本标 interrupted，不覆盖生产数据。
- 不包含 memory、Artifact 或完整 Agent Home，不复制旁路凭据文件；11 项专项及完整后端通过。详见[工作台历史](modules/agent-workbench/history.md)和[数据库手册](runbooks/database-migrations.md)。

## 2026-12-06 — 本地确定性 Eval 基线

- 新增独立 JSONL Eval runner、11 个 scorer、阈值门禁和 bad case 版本晋升；核心 10 个安全/恢复/Artifact/长上下文/注入案例全部通过。
- 11 项测试通过，报告可重复且禁止覆盖旧证据，network_calls=0；未接 Langfuse 或真实 LLM judge。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 完成 app 产品根迁移

- 125 个 tracked 文件从 apps/web 独立迁移到 app/frontend、app/backend、app/scripts；pnpm、CLI、CI、生成链、静态资源和正式文档同步。
- 后端 139 项、前端 81 项、CLI 15 项、契约与文档检查通过；默认 proxy Playwright 22 项干净退出，新路径真实 LLM smoke 通过。
- 修复 Windows E2E 解释器 re-exec 导致的 teardown 挂起；没有功能行为变化或凭据进入 Git。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 前端恢复、真实审批与授权下载

- run.reset 原子恢复快照并重建 A2UI；HITL 支持完整动作/respond/防双击，Artifact 使用授权 Blob 下载，Workspace A2UI 可持久化开关。
- 本地 token 内存接入所有 REST/SSE/Blob，侧栏展示 active ?? latest 的八态 Run badge。
- Vitest 81 项、默认 Vite proxy Playwright 21 项通过；HITL/Artifact/A2UI disabled 有真实截图。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — Conversation Run 状态投影

- Conversation 列表、Bootstrap 与 snapshot 新增 active/latest Run 状态投影，批量查询避免 N+1；OpenAPI/TypeScript 同步。
- contracts 26 项及后端多场景测试通过；前端 badge 在独立切片接入。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 本地 API token 与请求防护

- 新增回环/Host/Origin 校验、随机本地 token、X-Syncore-Token 授权、请求大小/速率/超时限制及 no-store token 获取端点。
- OpenAPI/TypeScript 同步；后端 137 项、contracts 25 项通过。浏览器授权接入在独立前端切片验收。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — G3b 状态机、取消与 checkpoint 删除

- Run 状态改为条件迁移；取消有界等待上游并区分 cancelled/interrupted，Host close 复用结算。
- Conversation/Workspace 在 checkpoint 全部删除后才移除 Host；0011 持久化 Agent Home 保留诊断，全部 G0 strict xfail 已消除。
- G3b 22 项、后端 126 项通过，真实 Octop checkpoint 与外部 smoke 均验证。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — G2b 工具、用量与 Workspace Artifact

- 新增真实 tool chunk/result 聚合、Run usage 持久化、Workspace 条件化 A2UI，以及带 root_kind/hash 的 Artifact 投影与安全下载。
- OpenAPI/TypeScript 同步；真实 Octop 本地链路完成文件产生、事件、刷新和下载，旧 Agent Home Artifact 保持兼容。
- 后端 104 项 exit 0，contracts 24 项通过；外部 smoke 收到 usage，未触发真实外部工具。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — G2a 真实工具审批与安全策略

- 明确文件工具白名单、危险写 interrupt 和敏感路径 deny；Approval 支持脱敏动作快照、过期及 approve/reject/respond。
- OpenAPI/TypeScript 已同步；真实 Octop 本地集成验证审批副作用，SQLite 不保存密钥、原始 request 或正文。
- 后端 87 passed、2 skipped、1 xfailed，contracts 23 项通过；真实环境 Provider smoke 保持通过。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — G3a 事件可靠性与审批持久化

- 工作台 EventJournal 改为序号/Run.seq/持久事件单事务，SSE 支持终态即停、heartbeat、慢订阅者断开和 run.reset 快照恢复。
- 0007 新增 Approval 持久化与一次性领取；RunEvent Schema/TypeScript 同步，公共契约 23 项通过。
- 完整后端 75 passed、2 skipped、1 xfailed；100k delta 保持有界 buffer。详见[工作台历史](modules/agent-workbench/history.md)与[契约历史](modules/contracts/history.md)。

## 2026-12-06 — 替代本地工作台关键架构决策

- 新增 ADR-0016 至 ADR-0023，明确 app 产品根、Workspace → Conversation → Run、Provider Host SQLite、条件化 A2UI 与混合事件、桌面 Python sidecar、本地 JSONL/Langfuse/可选 OTel 和仓库边界；旧 ADR 保留并双向链接。
- 同步根 README、总体架构、术语表、模块索引和工作台总览；本条目登记决策时不代表目录、数据或 runtime 已迁移，后续 app/ 迁移另见对应记录。
- 文档一致性检查通过；本项没有生产代码变化。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-06 — 修复 Windows E2E webServer 收尾挂起

- Windows 上 E2E 测试本体约 1 分钟完成，但 Playwright 关闭 webServer 时，前端 Vite 子进程与后端 PATH `python` launcher 派生的 uvicorn 子进程继续持有 stdio，teardown 一直等到作业超时；此前把上限提高到 45/60 分钟只是延后取消。
- 前端 E2E 启动脚本改为同进程启动 Vite；后端 webServer 固定使用 `apps/web/backend/.venv` 解释器；E2E 步骤增加 10 分钟超时与 list/JSON 报告 artifact，作业总上限恢复到 30 分钟。
- Windows 16 条 E2E 通过，耗时 1.2 分钟；三平台矩阵全绿。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-04 — 修复 Windows 平台断言与后端排版

- 后端 17 个文件按锁定的 ruff 0.17.6 归一排版，CI 三平台的 `ruff format --check` 由失败转为通过；纯排版改动，AST 比对确认无语义变化。
- 修复三处只适用于 POSIX 的后端测试断言：权限位检查拆为 POSIX 专用测试并在 Windows 显式跳过，内容类断言在全部平台保留；工作区根路径断言改为跨平台比较。
- 修复浏览器 E2E 的两处 POSIX 假设：工作区路径改用系统临时目录；前端启动脚本不再经由 `pnpm`/`.cmd`（Node 18.20.2 起禁止以 `shell: false` spawn `.cmd`，会抛 `EINVAL`），改为直接执行 `vite/bin/vite.js`。CI 的 Linux/Windows/macOS 矩阵此前被排版失败整体阻断，现可覆盖到后端、前端与浏览器 E2E。
- 统一浏览器 E2E 中等待运行终态的断言超时（15 秒），此前沿用 5 秒默认值，在较慢的 Windows runner 上会误判失败。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-04 — M1 每日可用工作台前端

- Dialog 与 Provider 设置改挂 body portal，补焦点陷阱、滚动锁、Escape 和焦点恢复；三栏支持拖拽、键盘调整、双击复位、收起/展开和本地持久化。
- 模型与 thinking 改为保存到当前 Conversation；新增上下文用量面板和系统目录 reveal，未知 token 不伪造，打开失败保留复制路径。
- 对话区改为角色对齐与分组，补时间、复制、Markdown/代码块和独立 reasoning；1024/1200/1440 布局与 fake runtime E2E 通过。
- Web 42、后端 41、契约 22 项测试和 16 条 E2E 通过；覆盖 Provider 401/超时/空响应、SSE 中断与 seq 续订；TypeScript、Vite 构建与视觉矩阵通过。
- 真实 smoke（临时会话，`moss/deepseek-flash`）24.78s 完成、98 个正文增量，context usage 19,971/524,288；临时会话已删除。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-04 — M1 后端基础：会话模型、上下文与目录打开

- 会话可覆盖 provider/model/thinking，空值回退默认专家；新增 0005 迁移和会话模型 API。
- 新增 context usage API 和本地 Workspace reveal API；reveal 仅允许 loopback 与数据库内目录，不用 shell。
- 后端 37 项、契约 22 项测试与 Ruff 通过；前端 M1 待完成。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-04 — 主对话模型选择与思考开关

- 主对话输入区新增全局模型选择器和思考开关；Provider 设置不再展示或绑定默认专家，只管理服务、密钥和模型目录。
- 新增模型 thinking 元数据与 Profile thinking 持久化（0004 迁移）；上游缺少 token 元数据时默认 512K/128K；无 Provider 时显示“未选择模型”并禁用发送；octop reasoning 增量流入前端思考面板；octop-harness 当前仅支持布尔 thinking，未伪造 low/medium/high 强度。
- 上游 `z1rry.cyou` 的 `/v1/models` 不返回 token/推理元数据；实测首个响应约 9.6s，最终文本可能只有 1 个增量。
- Bootstrap 现在返回全局 Provider/模型表；后端 36、契约 22、Web 28 项测试和 11 条 E2E 通过。

## 2026-12-04 — 完成工作区、会话与模型配置管理

- 新增 Workspace 创建/切换/重命名/删除和 Conversation 行内重命名/删除；删除保护覆盖当前、唯一、活动 Run，用户 Workspace 目录永不被删除，Agent Home 可选保留。
- 新增 Provider 配置抽屉、三协议预设、密钥只写、模型发现、手工模型元数据与当前专家绑定；配置与凭据分别落到 `providers.yaml` 和 `0600` 的 `credentials.json`。
- 新增 0003 迁移（`provider_id`、`title_source`）；手动标题不再被首次 Run 覆盖，空工作区通过“新的会话”恢复。
- 后端 36、契约 22、Web 28、CLI 15 项测试和 11 条 E2E 通过；真实模型网络调用与系统凭据库仍待验证。
- 应用日志改为数据根下的结构化 JSONL，统一 request/trace/operation/run/conversation 关联字段；octop-harness 复用宿主日志 handler，不再单独建日志目录。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-04 — 落地 Workspace 左栏与本地数据根

- 将工作台数据根从仓库 `.var/agent` 迁移到 `~/.syncore-ylx`，分离用户 Workspace、Agent Home 与 runtime 状态；新增显式旧数据迁移脚本，不自动扫描或覆盖。
- 新增 Workspace 表、每 Workspace 唯一默认专家和 Conversation 的派生归属；Bootstrap、创建会话与 OpenAPI/TypeScript 生成物同步更新。
- 左侧栏改为 Workspace 手风琴，补齐新建对话、当前项、空状态、折叠记忆和只读本地运行信息块；主对话区、HITL、A2UI 与运行检查器未改动。
- 后端 21、契约 22、Web 12 项测试，8 条 E2E，Ruff、构建、文档与 UI 检查通过；真实模型与 Linux CI 仍待验证。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-03 — 统一 mise 跨平台工具链治理

- 使用 `mise.toml` 中的精确版本 固定 Python、Node、uv、pnpm 及 Windows/Linux/macOS 下载信息，标准入口改为 `mise install` 与 `mise exec`。
- 移除临时工具目录、个人 shim 和机器绝对路径；项目依赖仍分别由 uv、pnpm 及其锁文件管理，缓存不属于事实源。
- 规范全局切换禁止、镜像与 hash、沙箱缓存、密钥、测试临时目录和进程清理规则；新增可执行工具链一致性检查。
- CI 的 Python/Node 作业改用 `jdx/mise-action@v5`，工作台验收扩展为 Linux/Windows/macOS 矩阵，避免只验证个人电脑。

## 2026-12-03 — 实现 Agent 工作台 P0 垂直切片

- 落地 React/FastAPI 工程、SQLite/Alembic、RunCoordinator、octop/A2UI 适配器、HTTP/SSE 与生成类型；应用读模型和 runtime 状态保持分离。
- 实现流式文本、取消、HITL、受信表格、Artifact、刷新与 SSE 恢复、重启中断，以及跨会话并行和 operation_id 幂等。
- Web 提供完整明暗主题、Lucide 图标、响应式与 reduced-motion；接入严格 A2UI 校验和可见降级。
- `ylx setup/dev/generate contracts/test` 已注册并调用真实命令；CI 增加工作台后端、Web、生成物与浏览器检查。
- 后端 16、契约 22、Web 6、CLI 15 项测试及 5 条功能 E2E 通过；真实 DeepSeek 与 Linux CI 待验证。详见[工作台历史](modules/agent-workbench/history.md)。

## 2026-12-03 — 确定本地 Agent 工作台目标设计

- 新增 ADR-0009、ADR-0010、ADR-0011，分别确定进程内嵌 octop-harness、A2UI 经 HTTP/SSE 传输以及 `apps/web` 联合交付边界；ADR-0009 由 ADR-0011 替代，历史文件保留并完成双向链接与索引迁移。
- 更新总体架构、模块地图、术语表、路线图与工具链版本治理，明确当前链路为 `apps/web/src → apps/web/backend → 进程内 octop-harness`，`services/api` 只留给未来平台层。
- 新增 Agent 工作台模块总览与历史，登记初始开发版本基线；工程初始化、安装、构建和端到端运行验证尚未完成。

## 2026-12-03 — 工程与文档骨架初始化

- 创建客户端、服务端、公共包、基础设施和文档目录骨架。
- 确定 React + TypeScript、Tauri 2 + Rust、Python + FastAPI 等基础选型。
- 确定市场服务采用“单服务、多领域模块”的组织方式。
- 建立总体架构、文档总地图、模块索引及模块总览/历史模板。
- 初始化 Git `main` 分支，增加忽略规则、LF 换行约定、协作规范、PR 模板及空目录占位。
- 建立分层测试、按影响选测、缺陷回归、全量触发和失败分类规范，并接入 PR 检查清单。
- 为目录树补充逐项用途说明，增加总体架构 SVG、可编辑图源、模块图形模板及中文注释/文档风格规范。
- 增加公开但不受 Git 跟踪的本地路径约定：`.local/` 用于个人调研与执行材料，`agent.local` 用于个人 AI 工作流补充，`.archify/` 用于本地图示检查证据。
- 新增 `apps/cli`，注册 `ylx` 命令并实现版本、帮助和环境诊断；建立 CLI 模块地图、历史、测试与使用手册。
- 收敛 README、总体架构、文档总地图和 AGENTS 的重复内容，将阶段任务统一移入 `docs/roadmap.md`。
- 建立 ADR 模板、supersede 生命周期、索引及七项关键决策；新增 Runbook 索引、操作模板和验证状态规则。
- 新增 `scripts/check_docs.py` 检查链接、目录状态、模块路径、ADR、Runbook 和本地路径；建立文档与 CLI 最小 CI。
- 建立数据库版本化迁移、Expand/Contract、迁移计划和恢复框架；执行器仍未初始化。CLI 增加文档一致性测试，共 9 个测试。
- 新增日志、HTTP 错误响应和全链路 ID 的技术 Envelope JSON Schema 草案，共享 ID 定义并通过 18 个校验测试；未包含业务模型或业务错误码。CI 增加独立 contracts 校验任务。
- 新增 ADR-0008 与全工具链版本治理，区分最低支持、推荐开发、CI 验证和生产验证；doctor 采集所有工具实际版本，CLI 测试增至 10 个。
- CI 增加 Gitleaks 当前内容及完整 Git 历史扫描，输出脱敏；版本当前实现条件不视为全局选型。
- 当前仅完成目录与设计文档，尚未初始化应用源码、依赖和运行配置；Git 尚未创建提交或配置远程仓库。
