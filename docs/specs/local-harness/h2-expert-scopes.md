# H2 Spec：专家双作用域与迁移

> 阶段：H2
> 状态：accepted；H2 命名/身份迁移、0017 pre-contract 验收模式和 0018 受控 contract 已实现；受控 0015 数据集 + 真实 Provider 的 Host/浏览器 E4 已通过，真实生产数据根已于 2026-12-10 迁移到 0018；Expert CRUD 与专家直属多 Conversation 已由 0019 实现，WorkspaceExpert 生命周期已由 0020 实现，RunAttempt/ExecutionSnapshot/AgentInvocation 基础与执行关联已由 0021 实现，ConversationParticipant 与 Conversation.next_composition 草稿已由 0022 实现，MemoryCommit 长期记忆写入/审查/撤销已由 0024 实现；WorkspaceExpert 作为下一 Run 主执行者的直接切换已由 F06/0026 实现，请求级 RunComposition、Snapshot 参与者投影与切换事件已由 F09/0027 实现；F10/0028 冻结完整 Snapshot prompt、补齐 WorkspaceExpert 活动 Run 更新/归档守卫与 Expert 永久删除；F08 已完成前端最终整合与 H2 Playwright 验收矩阵（11 条，auto fixture 统一断言无 `/profiles`/console error），并验证 0018 空库与真实生产副本升级 0028、单 head、旧 0022/0024 补表、备份与恢复；团队编排仍按后续阶段实施
> 共同规范：[模块设计](../../architecture/module-design.md)、[执行模型](execution-model.md)
> 迁移与命名决策：[ADR-0030](../../adr/0030-h2-expert-naming-and-identity-migration.md)
> 前置：H1 的 domain、RuntimeScope、ports、facade 与内部依赖门禁完成
> 目标：实现普通 Workspace、专家直属和 Workspace 单专家参与三个垂直切片
> 非目标：专家团、自动多专家互调、市场、跨 Workspace 记忆共享

## 1. 核心实现选择

### 1.1 两类 Conversation，不使用单专家绑定字段

```text
Workspace Conversation
  workspace_id = 必填
  expert_owner_id = NULL
  participants = 0..N

专家直属 Conversation
  workspace_id = NULL
  expert_owner_id = 必填
  主 Agent = Expert
```

普通 Workspace Conversation 的 profile_id 不再承担永久所有权；H2 迁移期只用于解析旧 runtime 身份，09 出口已删除。两类 Conversation 共用 Host SQLite 的 messages/runs/events，但查询与目录作用域分开。

### 1.2 Workspace 专家参与由 Host 管理子调用

首个参与切片不直接打开 Octop subagents_auto_load。由 application 向 Workspace 主 Agent 提供受控 ask_expert 工具：

```text
用户 → Workspace 主 Agent
           │
           └─ ask_expert(workspace_expert_id, task)
                  │
                  └─ Host AgentInvocation
                       ├─ 独立 runtime_id / memory namespace
                       ├─ 独立内部 invocation_thread_id
                       ├─ 返回 tool result 给主 Agent
                       └─ 事件写入同一 Run 的调用树
```

原因：

- WorkspaceExpert 必须使用自己的 runtime_home/checkpoint 与 Workspace 共享长期记忆，不能接受内核 subagent 默认继承导致的归属不清。
- 子调用不是新 Conversation，不进入侧栏；其消息是否进入持久 trace 由事件契约决定。
- 首版只允许主 Agent 调用一个已登记实例，不允许子 Agent 再派生或专家互调；未来把 parent_invocation_id 扩展成树即可。
- 在 Octop 具体 subagent 能力未完成等价验证前，不能用 subagents_path/subagents_auto_load 绕过该约束。

### 1.3 RunComposition 与轮次切换

对象、状态和 Attempt 关联统一遵循[执行模型](execution-model.md)，本节只定义专家场景。

- Conversation.next_composition 是可编辑草稿，RunComposition 是请求级组合，RunAttempt 只引用完全解析后的 ExecutionSnapshot；普通 Workspace 主 Agent 与单专家可以在同一 Conversation 内按轮次切换。
- 单专家切换后，由对应 WorkspaceExpert 真正担任主执行者；ask_expert 是另一种 Run 内子调用，不冒充直接切换。
- 只有无活动 Run 时可修改下一 composition。活动 Run 中的切换只能排队，或先取消并完成未知副作用结算。
- Run 表示用户意图，RunAttempt 表示不可变执行；恢复、重试和后续依赖设置均创建新 Attempt。
- Conversation 所有权不因切换改变，Workspace 与专家直属上下文之间仍使用新 Conversation。

## 2. 数据模型

### 2.1 Expert（H2 内完成命名与身份收敛）

H2 不以 `agent_profiles` 作为长期表名。用户 Expert 使用 `experts`；现有 default Profile 迁入 `workspace_runtime_configs`。迁移期为每个用户 Expert 生成新 ID，并按 ADR-0030 重写数据库所有权引用与运行身份。

目标字段：

```text
id
kind                      # builtin / custom；default 不属于 Expert
name / description / prompt
provider_id / model / thinking / reasoning_level
runtime_revision
agent_home
archived_at
created_at / updated_at
```

目标不再存在强制 workspace_id。default_workspace_id 如确有需要，只能作为新建直属会话的默认目录提示，不能形成所有权；首版可以不增加。

当前 kind=default 的记录不是用户专家，迁移时转为 Workspace 内部 runtime 配置，不出现在 Expert CRUD。

`runtime_revision` 只表示执行配置代次：`prompt`、`provider_id`、`model`、`thinking`、`reasoning_level` 变化时递增；`name`、`description` 等展示字段不递增。已经写入 Run 的 revision 与 ExecutionSnapshot 不因后续 Expert 或 WRC 更新而改变。

Expert 的稳定来源字段为 `source_workspace_id`（来源 Workspace）与 `working_root`（受管工作根）；09 删除迁移映射后，RuntimeIdentity、Snapshot 与 Run/Artifact 解析只读这两个字段，不再反查 `legacy_profile_expert_map`。

### 2.2 WorkspaceRuntimeConfig（新内部模型）

保存普通 Workspace 主 Agent 的默认提示词、Provider/模型、runtime_revision 与 runtime_home。它是内部执行配置，不是用户专家，也不在侧栏专家列表出现。现有 `kind=default` Profile 在 H2 内迁入本模型，保留原 `runtime_id` 与目录映射，不进入 Expert CRUD。

### 2.3 WorkspaceExpert

```text
id
workspace_id              FK
expert_id                 FK
expert_revision           创建或最近显式同步时的版本
config_overrides          JSON，schema 限制可覆盖字段
runtime_home              持久稳定路径，只保存执行状态
archived_at
created_at / updated_at
```

- 活跃状态默认在 (workspace_id, expert_id) 上唯一；需要第二份独立记忆时以后显式支持多实例，不隐式复制。
- config_overrides 不能放宽 Workspace 的文件、网络、环境或预算上限。
- 不设置私有长期 memory_namespace；实例只使用 Workspace 共享记忆，独立 checkpoint/session 不自动成为长期记忆。
- Expert 更新只增加 expert_revision，不自动更新 WorkspaceExpert。

### 2.4 ConversationParticipant

```text
id
conversation_id           FK
workspace_expert_id       FK
role                      首版固定 participant
created_at
unique(conversation_id, workspace_expert_id)
```

参与者或主执行者改变只发生在没有活动 Run 时，并写入下一 RunComposition。历史 Attempt 的参与配置不变，参与者不是 Conversation 所有者。

### 2.5 Conversation 与 Run

Conversation 增加：

```text
workspace_id              nullable FK
expert_owner_id           nullable FK
profile_id                迁移期仅用于旧库解析，H2 出口前删除
CHECK：workspace_id 与 expert_owner_id 恰好一个非空
```

Run 保存用户意图、请求级 composition、各 Attempt 关联和整体终态；RunAttempt 只保存 execution_snapshot_id、attempt_no、parent_attempt_id、状态和关联 ID。

ExecutionSnapshot 统一保存 scope、runtime_revision、config_hash、resolved_capabilities、policy 和依赖代次，不在 Attempt 或 ExecutionRequest 复制第二份策略。历史 Attempt 的 runtime_id 按 ADR-0030 重写为新 Expert 身份；恢复和重试仍创建新 Attempt，历史 ExecutionSnapshot 不被就地修改。AgentInvocation 另存 run_id、attempt_id、parent_invocation_id、workspace_expert_id、invocation_thread_id、status、usage、error 和时间，不与 Conversation 主键混用。

## 3. Expand / Contract

### E0：停写、备份与基线

- 停止 Host 写入与活动 Run，记录当前 schema、数据量、runtime_id 映射和目录 hash。
- 备份 Host DB 与显式 checkpoint DB；当前备份未覆盖的 memory/Artifact 只登记限制，不宣称全量备份。
- 跑通现有全部迁移、恢复和删除测试。

### E1：结构、命名与身份映射

- Conversation 增加 workspace_id、expert_owner_id；建立 `experts`、`workspace_runtime_configs`、`workspace_experts`、`ConversationParticipant` 与 `AgentInvocation` 所需表。
- 为每个用户 Expert 生成新 ID，建立 `legacy_profile_id -> expert_id` 映射；不把旧 ID 当长期主键。
- 旧 `agent_profiles`、旧 API 与 `agents/<profile-id>` 只作为冻结迁移快照，不保留为长期运行路径。
- 新约束在回填、映射和运行数据校验完成后启用，不能一步使旧记录非法。

### E2：历史重写与运行数据迁移

- 每个现有 Conversation.workspace_id 从当前 profile.workspace_id 回填；用户 Expert 的 `expert_owner_id` 指向新 Expert ID。
- 现有 default Profile 迁入 WorkspaceRuntimeConfig，保留原 runtime_id 与目录映射。
- 按 ADR-0030 重写 Conversation、Artifact 与 Run 的 Expert 引用和 `runtime_id`；为每个新 ID 建立新 Agent Home，复制并校验旧 checkpoint/memory。
- 对每个 Conversation/Run 校验 workspace、runtime、Artifact 归属可解析，行数、映射与抽样内容一致。
- 新表成为唯一写入源后，旧表只读冻结；双读仅用于校验，双写不得成为长期事实源。

### E3：新能力写入与契约切换

- Expert CRUD、直属 Conversation、WorkspaceExpert 与参与者只写新模型。
- 同一次发布完成 `/api/workbench/profiles` 删除、`/api/workbench/experts` 与 Workspace runtime-config API 上线、前端与 OpenAPI/TypeScript 生成物切换。
- 代码目录、路由文件和测试中仍以 Profile 表达专家定义的名称同步改为 Expert；只保留迁移映射所需的 `legacy_profile_id`。
- 备份工具的必需表白名单切换到新表；旧 `agent_profiles` 不再作为运行路径。
- 所有新 Run 保存 scope_kind/scope_id 和配置快照。

### E4：Host 边界验收与受控删除旧结构

- 按第 7 节验收矩阵完成 Host 边界运行、历史消息/Run/Artifact、checkpoint/memory 恢复与备份恢复演练；09 自动化证据来自临时数据根与 Fake/受控 Provider，不替代真实用户数据根或真实外部模型验收。
- 普通 Host 启动（包括空库）只升到 0017。0018 只能由显式 contract 命令应用，且在 DDL 前校验 0017 pre-contract 快照、E4 报告无 P0/P1、恢复演练、当前 Home hash 与生产库稳定旧表未变化；直接 Alembic head 也被拒绝。E4 在从快照恢复的副本上通过 `SYNCore_H2_PRECONTRACT_ACCEPTANCE=1` 执行，不写生产库。原始 E0 v2 与 0017 pre-contract 快照必须分开保留。全新空库使用 `h2_contract_apply.py --initialize-empty`；只有确认无旧表行、旧映射和业务数据时才允许。
- 闸门通过后才删除旧 `agent_profiles`、旧 `agents/<profile-id>` 目录、旧 memory/checkpoint 与旧 ID 映射；删除旧结构是 H2 出口的一部分。
- 未通过历史恢复演练或旧到新映射校验前，不删除旧表或旧运行数据。
- API、runtime、删除、备份和前端全部不再读取 Conversation.profile_id 或旧 `agent_profiles.workspace_id` 推导所有权。

## 4. RuntimeScope 解析

```text
Workspace 主 Agent
  kind = workspace
  working_root = Workspace.root_path
  runtime_home = data_root/workspaces/<id>/runtime
  memory = workspace shared/default

WorkspaceExpert
  kind = workspace_expert
  working_root = Workspace.root_path
  runtime_home = data_root/workspaces/<workspace-id>/runtime/participants/<instance-id>
  memory = Workspace shared namespace（无实例私有长期记忆）

Expert 直属
  kind = expert
  working_root = 专家受管工作根
  runtime_home = data_root/experts/<expert-id>/ 内私有区域
  memory = expert namespace
```

- working_root 与 runtime_home 不同；.octop 等私有内容不能通过普通工具访问。
- runtime_id 在三种 scope 间唯一，同一 Expert 的直属实例与任何 WorkspaceExpert 不共享。
- 长期 memory namespace 只有 Expert 与 Workspace 两类；参与者 runtime/checkpoint namespace 独立但不作为长期记忆。
- memory namespace 使用已验证映射。H2 身份迁移按 ADR-0030 把旧数据复制到新 namespace，并由恢复演练验证；迁移完成后不再因改名或版本升级漂移。
- config_hash 包含 scope、policy、模型、提示词版本和 runtime_revision。

### 4.1 MemoryCommit 与读取

长期记忆只能通过 application 的 MemoryCommit 写入，至少记录：

```text
id / owner_kind / owner_id
source_conversation_id / source_run_id / source_attempt_id
actor_kind / actor_id
content_hash / revision / review_status / created_at / supersedes_id?
```

- owner 只能是 Expert 或 Workspace；WorkspaceExpert 不能成为长期记忆 owner。
- runtime 不直接写 Host 长期记忆，只提交候选事实；是否需人工审查由策略决定，但每次提交必须显式、可追踪、可撤销。
- 读取按 scope、授权和上下文预算返回内容、revision 与来源；checkpoint/session 不自动成为 MemoryCommit。
- Expert 与 Workspace 之间复制记忆只能由用户显式审查摘要，不做后台同步。
- 删除、备份与恢复按 owner 执行，保留来源链，不恢复出跨作用域副本。

> 实现状态（2026-12-10）：0024 已实现 `memory_commits`、application MemoryCommit 用例与 `/api/workbench/memory-commits` 写入/读取/审查/撤销/软删除；0022 与 0024 均从 0021 分叉，0025_h2_participants_merge 双父合并为唯一 head 0025，不存在 0023；旧 0024 库升级到 0025 会补跑 participants/next_composition。owner 仅 Expert/Workspace，来源 Conversation/Run/Attempt 由应用补齐并校验，内容 SHA-256、owner 内 revision、幂等键（并发冲突回读既有提交）、supersedes 与跨作用域复制来源可审计。复制要求源提交已审查通过且副本重新待审；checkpoint/runtime 不写该表，Workspace 永久删除同一事务清理 owner 记忆，备份/恢复保留 owner 与来源链。参与者与 RunComposition 未由本切片实现。

## 5. 应用与 API 切片

### E-A：专家直属与 Workspace 配置

> 实现状态（2026-12-10）：Expert 创建/读取/更新/归档/恢复/永久删除（已归档、显式 confirm、无活动 Run 与 WorkspaceExpert 引用）与专家直属多 Conversation 已实现；本切片不含 WorkspaceExpert，生命周期见 E-B；RunAttempt/ExecutionSnapshot/AgentInvocation 基础与执行关联已由 F04 实现，ConversationParticipant 与 Conversation.next_composition 草稿已由 F03/0022 实现，MemoryCommit 长期记忆闭环已由 F07/0024 实现。WorkspaceExpert 直接主执行者切换由 E-C/F06 实现，请求级 RunComposition、Snapshot 参与者投影与切换事件由 F09/0027 实现；团队编排仍待后续切片。正文其余条目仍是目标行为，不能据已实现切片宣称整个 E-A 完成。

- Expert 创建、读取、更新、归档；活动 Run 阻止 material change。
- 普通 Workspace 的 default 配置通过 `GET/PATCH /api/workbench/workspaces/{workspace_id}/runtime-config` 读写，Expert API 不暴露该记录。
- 专家首页创建多个直属 Conversation，支持消息、取消、HITL、Artifact 与恢复。
- Expert 更新产生新 revision，历史 Run 不变。
- 直属目录与记忆和其他 Expert 隔离。

### E-B：WorkspaceExpert 生命周期

> 实现状态（2026-12-10）：实例加入、列表/读取、配置覆盖、显式 revision 同步、归档与删除已由 0020 实现；参与者关系与加入 Conversation 已由 F03/0022 实现；归档实例不能加入新 Conversation，只能保留历史摘要；主执行者切换与请求级 RunComposition 已由 F06/F09 实现。

- Workspace 添加 Expert，固定当前 revision，创建独立 runtime_home/checkpoint namespace，不创建私有长期 memory namespace。
- 更新实例配置和显式同步最新 Expert 版本，活动 Run 阻止变更。
- 归档实例后不能加入新 Conversation，但历史可读。
- 删除 Workspace/Expert 不影响另一方定义与目录。

### E-C：单专家参与执行

> 实现状态（2026-12-10）：Workspace Conversation 的参与者添加/移除、活动 Run 冲突与 next_composition 草稿已由 0022 实现；受控 `ask_expert` 子调用、AgentInvocation 调用事实、取消整树结算与最小调用树展示已实现；WorkspaceExpert 直接担任下一 Attempt 主执行者已由 F06/0026 实现，下一 Run 固化实例、runtime_home、expert_revision、config_overrides 与 Workspace 共享 memory，活动 Run/归档/跨 Workspace 拒绝，F10/0028 将 workspace_expert Attempt/Snapshot 纳入 Expert 活动 Run 守卫。请求级 RunComposition、参与者投影与切换事件已由 F09/0027 实现；团队编排尚未实现，不能据已实现部分宣称 E-C 完整完成。

- Workspace Conversation 添加/移除参与者或通过 RunComposition 切换下一主执行者，普通对话无参与者仍可运行。
- 主 Agent 通过 ask_expert 调用已登记实例，返回结果继续主 Run；直接切换则由该实例担任下一 Attempt 主执行者。
- 子调用事件包含 run_id、invocation_id、parent_invocation_id、workspace_expert_id，不生成侧栏 Conversation。
- 首版禁止子调用继续 ask_expert、禁止未登记 ID、禁止跨 Workspace ID 和权限提升。

### E-D：查询与前端投影

> 实现状态（2026-12-10）：Workspace Conversation API 与 Snapshot 已返回 participants/next_composition 摘要，检查器「计划」页提供参与者选择器与主执行者草稿；运行轨迹展示历史 Attempt 的 scope/model 执行者摘要与请求级组合；专家直属仍返回 owner 摘要，全局待处理/搜索未改。F08 的 11 条 Playwright 用例使用 auto fixture 统一断言浏览器 console/page error=0 且不请求 `/profiles`，并覆盖组合冻结、Snapshot participants、活动 Run 409、config revision/sync、多 Workspace 真实 checkpoint、实例删除清理、MemoryCommit API/DB owner 隔离与 390px/记忆深链。

- Workspace 侧栏只查询 workspace_id；专家侧栏只查询 expert_owner_id。
- Workspace Conversation 返回 participants 摘要，专家直属返回 owner 摘要。
- 全局待处理、搜索和归档仍基于统一 Host DB，不扫描 runtime 目录。

## 6. 删除与恢复矩阵

| 操作 | 必须清理 | 必须保留 |
| --- | --- | --- |
| 直属 Conversation 删除 | 自己的 messages/runs/events/checkpoint | Expert、其他 Conversation、专家长期 memory（除非明确单人单会话策略） |
| Workspace Conversation 删除 | 自己的读模型与主/子 invocation checkpoint | Workspace 共享记忆、WorkspaceExpert、Expert |
| WorkspaceExpert 删除 | 实例 runtime_home、参与关系与执行 namespace | Expert、其他实例、Workspace 共享记忆、用户 Workspace 文件 |
| Expert 删除 | 直属 Conversation 与 Expert Home（需显式确认） | 所有 Workspace、WorkspaceExpert 记忆与文件 |
| Workspace 删除 | Workspace 会话、实例和 Workspace runtime | Expert、Expert Home、用户 Workspace 目录与文件 |

永久删除仍只允许先归档；活动 Run 一律先停止并完成未知副作用结算。备份恢复必须按所有者验证，不允许把 Expert Home 恢复成 Workspace 的目录或反向覆盖。

## 7. 验收矩阵

| 场景 | 必须断言 |
| --- | --- |
| 旧库升级 | 每个 Conversation 恰好一个所有者，历史消息/Run/Artifact 可读，旧到新 Expert ID 映射完整，runtime_id 指向新身份且可解析 |
| 普通 Workspace | 无参与者可执行，default 配置已迁入 WorkspaceRuntimeConfig，模型/审批/恢复行为与迁移前一致 |
| 历史身份重写 | 新 Expert Home 下历史 checkpoint/memory 可解析；每类 scope 至少一个历史 Run 完成恢复验证；旧运行数据仅在验收后删除 |
| 命名与目录 | API、代码、表、备份白名单和 runtime 目录无旧 Profile 运行路径；旧 `agents/<profile-id>` 不再被读取 |
| 专家直属 | 同专家多 Conversation 共享指定记忆但 checkpoint 独立，不同专家不串数据 |
| 单专家参与/切换 | 子调用使用对应实例执行目录与 Workspace 共享记忆；直接切换由实例担任下一 Attempt 主执行者，历史快照不变 |
| 多 Workspace | 同一 Expert 的实例相互隔离，不能跨 ID 调用或读取 memory |
| 配置版本 | Expert 更新不影响旧实例；显式同步只影响后续 RunComposition/Attempt，历史 ExecutionSnapshot 不变 |
| 记忆写入 | 只有 MemoryCommit 能写长期记忆，来源、审查、撤销、删除和备份可追踪，checkpoint 不自动入库 |
| 删除 | 上表所有保留项逐项存在，活动/未知副作用不会被静默删除 |
| 并发 | 同 Conversation 单活跃 Run，同实例线程锁，重复 attach/sync/delete 幂等 |
| 契约 | OpenAPI/TS 重生成一致；前端与 API 同批切换，`/profiles` 与旧字段无残留 |
| 安全 | Workspace 上限不可提升，私有路径、secret 和其他 scope 内容不进入 SSE/日志 |

> F10 最终 P1 加固验收（2026-12-10，Linux）：新增 13 项后端回归覆盖完整 Snapshot prompt/hash 冻结与 hash 不符失败、默认 Run API 仅返回 hash、HITL 忽略 live Expert、空 prompt 失败关闭、Workspace/WorkspaceExpert/Expert 三 scope 的当前 A2UI snippet 回填、删来源后 Expert 直属 Run 与 working_root、workspace_expert 活动 Run 409、attach/detach/组合更新与准入串行化竞态、Expert 永久删除与 Workspace 来源解耦、单 head。后端全量 493、contracts 28、CLI 86、前端 145 与 Playwright 42 passed/1 skipped 通过；0018 空库/真实生产只读副本升级 0028、备份恢复 integrity ok、外键 0。后端全量与 Playwright 串行执行；并行时一次 `expert_runtime_init_failed` 未在串行矩阵复现，保留为环境并发风险。
>
> F08 最终验收（2026-12-10，Linux）：后端全量 480 项、公共契约 28 项、CLI 86 项、前端 144 项 Vitest 与 Playwright 全量 42 passed / 1 skipped 通过；11 条 H2 Playwright 使用 auto fixture 统一断言无 `/profiles` 与 console/page error，覆盖普通 Workspace、Expert 直属多会话真实 checkpoint、参与/主执行者切换与组合冻结、多 Workspace 各自执行及 Snapshot/memory/checkpoint 隔离、归档后 Run/Attempt/Snapshot 回读、MemoryCommit API/DB owner 隔离、活动 Run 409、config_overrides/显式 sync、实例永久删除清理、390px 与 `#/settings/memory` 深链刷新。0018 空库与真实生产库副本升级到 0027，单 head、旧 0022/0024 补表、备份与临时恢复 0 外键违规通过。真实外部 Provider、Windows/macOS 与团队编排未在本轮验证。

## 8. 明确不做

- 不自动同步 WorkspaceExpert 到 Expert 最新版本。
- 不创建 WorkspaceExpert 私有长期记忆，不把 checkpoint 自动提升为 Workspace 记忆，不允许 runtime 绕过 MemoryCommit 直接写 Host 长期记忆。
- 不允许跨 Workspace 移动 Conversation 或共享记忆。
- 不在 H2 实现专家互调、自主团队、团队模板或市场。
- 不为每个专家建立 Conversation DB，不扫描目录生成侧栏。
- 不在未验证 Octop subagent 继承语义前打开自动 subagent 加载。
- 不保留 `/profiles`、`agent_profiles` 或 `agents/<profile-id>` 作为长期运行路径或兼容别名。