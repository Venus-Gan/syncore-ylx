# 本地 Harness 需求追踪表

> 文档性质：跨模块与高风险需求的轻量追踪  
> 状态：目标追踪；不代表测试已执行  
> 规则：只保存链接与覆盖状态，实现状态见[模块索引](../../modules/README.md)

## 1. 使用规则

- 跨模块、数据所有权、安全、恢复和高风险需求使用稳定 ID；普通局部调整不强制编号。
- spec 只经历 draft/accepted/superseded；测试列记录应验证的 interface/层级，未实际执行前统一标“目标”。
- 实现或测试变化时更新链接与覆盖状态，不在本表复制字段、测试输出或每日流水。

## 2. 跨阶段核心需求

| 需求 | spec | 所有模块 / interface | 契约与迁移 | 目标验证 |
| --- | --- | --- | --- | --- |
| LH-EXEC-001 单一执行快照 | [执行模型](execution-model.md) | domain；application/runs；runtime/execution adapters | ExecutionSnapshot、Run/Attempt 迁移 | domain 值对象、application 契约、adapter 同契约 |
| LH-EXEC-002 Attempt 状态与设置恢复 | [执行模型](execution-model.md) | application/runs、dependencies | Run/Attempt/SetupRequest 状态与事件 | 状态机、HITL、needs_setup、恢复回归 |
| LH-EXEC-003 关联 ID 与连续事件 | [执行模型](execution-model.md) | runtime、execution、observability、API/Headless | run_id/attempt_id/seq 与日志 Schema | SSE 重放、跨 Attempt 日志与 NDJSON |
| LH-EXEC-004 Run 边界切换 | [H2](h2-expert-scopes.md) | application/runs、experts、teams | Conversation.next_composition、0027 RunComposition 与切换事件 | F09：普通/单专家、活动冲突、历史快照；团队目标 |
| LH-EXEC-005 副作用安全恢复 | [执行模型](execution-model.md)、[H4](h4-run-reliability.md)、[H7](h7-automation-headless.md) | execution、application/runs、automation | SideEffectRecord、resume/retry/replay 与对账 | H4-R1-S1 #20 [账本迁移及失败恢复](../../../app/backend/tests/test_h4_r1_side_effect_ledger.py)、[放行与崩溃窗口](../../../app/backend/tests/test_h4_r1_shell_side_effect_windows.py)、[HTTP 逐项对账与 JSONL 关联](../../../app/backend/tests/test_h4_r1_side_effect_api.py)与[真实审批](../../../app/backend/tests/test_h3_shell_http.py)。H4-R1-S2 #21 [文件写、重启与历史证据](../../../app/backend/tests/test_h4_r1_s2_file_and_invocation_side_effects.py)、[主子调用](../../../app/backend/tests/test_h2_f05_ask_expert.py)、[真实 Octop 文件放行与回滚](../../../app/backend/tests/test_g2a_security_hitl.py)和[跨 Retry 审批 JSONL](../../../app/backend/tests/test_host_logging.py)。H4-R1-S3 #22 [显式恢复、Retry 兼容与 Replay 门禁](../../../app/backend/tests/test_h4_r1_explicit_resume.py) |
| LH-EXEC-006 事件循环与实例互斥 | [H4 §2.1](h4-run-reliability.md#21-事件循环与实例互斥规划) | application/runs、experts、workspace_experts、providers、coordinator、persistence | 短事务、持久活动事实与条件写入 | [H4-P1 实例准入回归](../../../app/backend/tests/test_h4_p1_instance_admission.py) + [H4-P2 写 worker 回归](../../../app/backend/tests/test_h4_p2_sqlite_write_worker.py) + [H4-P2 SSE 等待语义回归](../../../app/backend/tests/test_h4_p2_sse_wait_semantics.py)（实例准入、worker 成功/回滚/busy/重复取消落定、准入提交后取消仍启动、Retry 准入前双取消、专家配置提交后运行时失效、子调用重复取消与终态事件、准入结果不可变、写锁等待心跳与已提交 backlog、提交后按 Run.seq 发布、终态 inflight 过渡） |
| LH-EXEC-007 分级恢复与 Checkpoint 持久化 | [执行模型 §3.3](execution-model.md#33-恢复能力等级)、[H4](h4-run-reliability.md)、[H8](h8-local-delivery.md) | runtime、application/runs、backup、delivery | checkpoint 身份、durability 决策与恢复映射 | [真实 Octop 暂停重建及默认 exit 的不可恢复反例](../../../app/backend/tests/test_h4_r1_explicit_resume.py)、[H4-R3-B1 同库 checkpoint、跨类型同 ID、只读门禁与重复打开](../../../app/backend/tests/test_h4_r3_owner_backup.py)、条件 R1b 故障矩阵、各平台与原根零写入验证 |
| LH-MEM-001 显式记忆提交 | [H2](h2-expert-scopes.md) | application/memory_commits；Expert/Workspace owners | 0024 memory_commits、OpenAPI、备份与软删除 | F07 API/迁移/备份回归：来源、审查、撤销、隔离与 checkpoint 排除 |
| LH-DEP-001 不可变包与可变绑定 | [H6](h6-skills-mcp.md) | application/dependencies；Skill/MCP adapters | SkillVersion、Installation、Binding | 共享、分版本、启停与 digest |
| LH-DEP-002 确定性依赖求解 | [H6](h6-skills-mcp.md) | DependencyResolver | dependency_generation、lock | 循环、冲突、平台、权限与原子代次 |
| LH-DEP-003 设置与显式降级 | [H6](h6-skills-mcp.md) | SetupRequest、application/runs | SetupRequest 状态与新 Attempt | 必需/可选、拒绝、失败、取消与续跑 |
| LH-TEAM-001 团队定义与固定实例 | [专家团队](h7-expert-teams.md) | application/teams | TeamDefinition、WorkspaceTeam、member_bindings | 创建、显式同步、归档与删除 |
| LH-TEAM-002 成员同步不隐式升级 | [专家团队](h7-expert-teams.md) | application/teams、dependencies | 候选 member_bindings 与 revision | 复用/替换/移除、冲突、旧代保留 |
| LH-TEAM-003 调用树与取消 | [专家团队](h7-expert-teams.md) | application/runs、AgentInvocation | invocation/attempt 关联与预算 | 递归、部分失败、父子取消 |
| LH-TEAM-004 团队共享记忆隔离 | [专家团队](h7-expert-teams.md) | application/memory、runtime | Workspace owner、成员 checkpoint | 无团队私有记忆、成员状态与 secret 隔离 |
| LH-TEAM-005 团队 Run 边界切换 | [专家团队](h7-expert-teams.md) | application/runs、teams | Conversation.next_composition、切换事件 | 普通/单专家/团队切换、活动 Attempt 保护 |
| LH-OFFLINE-001 本地能力不依赖市场 | [H6](h6-skills-mcp.md) | DependencyResolver、PackageSource | 本地 lock/digest；无市场运行时契约 | 未配置、断网、源失败与已有能力运行 |

## 3. 阶段专项需求

| 需求 | spec | 所有模块 / interface | 目标验证 |
| --- | --- | --- | --- |
| LH-H1-001 调用方 ports 与依赖门禁 | [H1](h1-module-governance.md) | application、全部 adapters、composition root | AST 正反例、facade 兼容与行为等价 |
| LH-H2-001 Expert 命名与身份迁移 | [H2](h2-expert-scopes.md)、[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md) | experts、workspace_runtime_configs、application、API、backup、runtime | 旧到新 ID 映射、历史 checkpoint/memory、API/目录删除与备份恢复 |
| LH-H2-002 WorkspaceExpert 配置版本固定 | [H2 验收矩阵](h2-expert-scopes.md#7-验收矩阵) | [实例创建与同步](../../../app/backend/src/persistence/workspace_expert_service.py)、[运行身份](../../../app/backend/src/persistence/runtime_identity.py)、[0029 迁移](../../runbooks/h2-expert-migration.md#21-0029-固定-workspaceexpert-执行配置) | [主执行者](../../../app/backend/tests/test_h2_f06_workspace_expert_main_switch.py)与[子调用](../../../app/backend/tests/test_h2_f05_ask_expert.py)对比同步前后的实际配置和版本；目标覆盖实例隔离、覆盖优先、历史不变、存量回填与拒绝执行 |
| LH-H2-005 ask_expert 受控子调用 | [H2](h2-expert-scopes.md) | application/runs、runtime/octop、AgentInvocation、Run trace | run/attempt/invocation 关联、Workspace/Expert 校验、memory/thread 继承；主/子调用权限、跨 Workspace、取消整树、超时与未知副作用 |
| LH-H3-001 安全执行与单一策略源 | [H3](h3-execution-sandbox.md) | ExecutionBackend、SandboxAdapter、ToolchainGrant | 沙箱逃逸、secret、网络、工具链、无 Host fallback |
| LH-H3-002 进程身份与统一生命周期 | [H3](h3-execution-sandbox.md) | ProcessManager、ProcessIdentity、ExecutionHandle | 超时、取消、Host 关闭、后代、PID 复用、unknown_side_effects |
| LH-H3-003 有界输出与执行 Artifact | [H3](h3-execution-sandbox.md) | OutputStore、execution_spool、三层事件 | [双流预算与原始字节](../../../app/backend/tests/test_h3_spool_linux.py)、[持久摘录与实时分流](../../../app/backend/tests/test_h3_spool_persistence.py)、8/16 MiB、truncate/terminate、授权读取、关联 ID；下载回归见[后端测试](../../../app/backend/tests/test_h3_spool_download.py)，删除回归见[生命周期测试](../../../app/backend/tests/test_h3_spool_deletion.py)，契约见[契约测试](../../../packages/contracts/tests/test_workbench_contracts.py) |
| LH-H3-004 Shell 自主执行与精确审批 | [H3](h3-execution-sandbox.md) | Shell tool、Approval、ExecutionSnapshot | standing policy、action_hash/TTL、篡改/过期/二次领取、[真实 HTTP 审批与无授权关闭](../../../app/backend/tests/test_h3_shell_http.py)、[双根真实 jail](../../../app/backend/tests/test_h3_toolchain_bwrap.py) |
| LH-H3-005 ChangeSet 与编码证据 | [H3](h3-execution-sandbox.md) | ChangeSet、change_set_patch、RunTrace | dirty/untracked/ignored、多 Attempt、非 Git complete=false、真实编码闭环；B1 授权/分页/删除见 [change_set 测试](../../../app/backend/tests/test_h3_change_set_lifecycle.py)、[store 测试](../../../app/backend/tests/test_h3_change_set_store.py) 与 [0033 Runbook](../../runbooks/0033-change-set-patch.md)；[普通工具自修](../../../app/backend/tests/test_h3_tool_outcomes.py)、[patch 摘要展示](../../../app/frontend/src/features/conversation/RunTrace.test.tsx)与 B2 commands/change_sets/report 见 [RunTrace 测试](../../../app/backend/tests/test_run_trace.py) 与 [S7 证据](../../work/h3/s7-changeset.md)，[S8 自修终态与六次真实编码](../../work/h3/s8-b3-acceptance.md)、[生产授权复验](../../work/h3/s8-production-smoke.md) |
| LH-H4-001 持久 Queue 与 Steer 不可用回执 | [H4 §2](h4-run-reliability.md#2-steering-与排队) | RunAdmission、ExecutionLoop、WorkbenchStore、[会话控制输入](../../contracts/README.md#会话控制输入) | [#23 回归](../../../app/backend/tests/test_h4_r2_persistent_queue.py)覆盖跨类型幂等冲突、终态竞争、FIFO 同事务投递、异常保留与显式确认、重启、能力预读与显式改选 |
| LH-H4-002 中断、取消与迟到控制 | [H4 §2](h4-run-reliability.md#2-steering-与排队) | ExecutionLoop、RunAdmission、Octop、WorkbenchStore、[Web 请求](../../../app/frontend/src/api/client.ts)、[控制接口](../../contracts/README.md#工作台中断与取消) | [#24 回归](../../../app/backend/tests/test_h4_r2_interrupt_cancel.py)覆盖工具批次、文本尾部、HITL 在途调用、关流、独立停止对账、旧执行器、逐项未知结果、操作回执重放与 503，[客户端测试](../../../app/frontend/src/api/client.test.ts)核对取消目标，[进程回收](../../../app/backend/tests/test_h3_process_linux.py)覆盖 Linux 进程树 |
| LH-H5-001 外部内容与资源代次 | [H5](h5-web-browser-knowledge.md) | Search/Fetch/Browser/Content adapters | SSRF、截断、Browser generation、附件与引用 |
| LH-SKILL-001 Skill 信任与执行 | [H6](h6-skills-mcp.md) | Skill loader、ExecutionBackend | digest、压缩恢复、脚本沙箱、卸载与保留 |
| LH-MCP-001 MCP 生命周期 | [H6](h6-skills-mcp.md) | MCP connection/tool generation | stdio/HTTP、OAuth、重连、取消、写不重放 |
| LH-AUTO-001 后台与 PTY 所有权 | [自动化](h7-automation-headless.md) | BackgroundJob、PtySessionHandle | owner/generation、取消、关闭、重启 |
| LH-AUTO-002 定时任务快照与幂等 | [自动化](h7-automation-headless.md) | ScheduledTask、application/runs | 时区/DST、冲突、无人审批、composition |
| LH-AUTO-003 Goal 预算与代次 | [自动化](h7-automation-headless.md) | Goal、application/runs | 连续阻塞、预算、Attempt、终态与自动恢复门禁；BackgroundJob/PTY/ScheduledTask 排除项 |
| LH-LSP-001 只读代码导航 | [自动化](h7-automation-headless.md) | CodeNavigation adapter | 真实 LSP、unavailable 与文本回退 |
| LH-HEADLESS-001 无人值守同一事实 | [自动化](h7-automation-headless.md) | Headless CLI/SDK | NDJSON、退出码、恢复、审批与 Web 一致 |
| LH-DELIVERY-001 安装与进程生命周期 | [H8](h8-local-delivery.md) | Desktop、ProcessSupervisor、Host | 安装、启动、关闭、崩溃、端口争用和两种启动路径的环境隔离 |
| LH-DELIVERY-002 升级迁移与恢复 | [H4 §5](h4-run-reliability.md#5-备份与恢复)、[H8](h8-local-delivery.md) | Installer、migration、backup、owner_backup | #28 [维护窗口、源变化、产物摘要、历史参与实例、原根零写入与 DB-only 降级](../../../app/backend/tests/test_h4_r3_owner_backup.py)、[在线兼容](../../../app/backend/tests/test_backup.py)、[链接能力差异](../../testing/cross-platform-risk-registry/owner-backup-links.md)和[隔离恢复演练](../../runbooks/database-migrations.md#81-离线所有者备份与隔离恢复)。H8 另验构建产物、升级、失败回滚和重复安装 |
| LH-DELIVERY-003 多端同一业务事实 | [H8](h8-local-delivery.md) | Web/Desktop/Headless application | 同一 Run/Attempt 与权限行为 |
| LH-DELIVERY-004 支持矩阵与离线降级 | [H8](h8-local-delivery.md) | 全交付模块、observability | 实测矩阵、unsupported/unverified、脱敏 |
| LH-DELIVERY-005 卸载与用户目录保护 | [H8](h8-local-delivery.md) | Installer、Workspace ownership | 卸载、数据选择、Workspace 永远保留 |
